"""DynamoDB store for the XP learners have earned."""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from functools import cached_property
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from exceptions import XpStoreError
from v1.service.xp.rules import normalize_message, word_count

TOTAL_SK = "TOTAL"
AWARD_SK_PREFIX = "AWARD#"
MESSAGE_SK_PREFIX = "MESSAGE#"
READING_SK_PREFIX = "READING#"
# The story waits for the award, so a slow table is given up on quickly.
_CLIENT_CONFIG = Config(
    connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 2}
)
_CONDITION_FAILED = "ConditionalCheckFailed"
# How often to work a reading out again when another request got in between.
_READING_ATTEMPTS = 3
_OVERTAKEN = {_CONDITION_FAILED, "TransactionConflict"}


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _cancellation_codes(error: ClientError) -> list[str | None]:
    """Return why a transaction was cancelled: one code per item, in order."""
    return [
        reason.get("Code") for reason in error.response.get("CancellationReasons", [])
    ]


class XpStore:
    """Persist XP awards and each learner's total.

    Items are partitioned by learner:

    - ``TOTAL``: the learner's total XP.
    - ``AWARD#<message id>``: what one sent message earned, so it is paid once.
    - ``MESSAGE#<story id>#<hash>``: a message text that has earned XP in a story,
      so sending it again there, or in a replay, earns nothing.
    - ``READING#<story id>#<hash>``: the most XP that reading a scene aloud has
      earned, so that reading it again earns only the improvement.
    """

    def __init__(self, table: Any | None = None):
        if table is not None:
            self.table = table

    @cached_property
    def table(self) -> Any:
        """Connect on first use, so that missing XP settings never break a story."""
        table_name = os.getenv("LEARNER_XP_TABLE_NAME")
        if not table_name:
            raise XpStoreError("LEARNER_XP_TABLE_NAME is not configured")
        return boto3.resource(
            "dynamodb", region_name="eu-central-1", config=_CLIENT_CONFIG
        ).Table(table_name)

    @staticmethod
    def _key(user_sub: str, sort_key: str) -> dict[str, str]:
        return {"PK": f"USER#{user_sub}", "SK": sort_key}

    def award(
        self,
        *,
        user_sub: str,
        story_id: str,
        message_id: str,
        message: str,
        severity: int,
        xp: int,
    ) -> int:
        """Save the XP for one message and return how much it earned.

        The award, the message text and the total are saved together or not at all.
        Returns 0 if the same text has already earned XP in this story, and the
        original amount if this very message was already paid.
        """
        if xp <= 0:
            return 0

        award_key = self._key(user_sub, f"{AWARD_SK_PREFIX}{message_id}")
        text_hash = _text_hash(normalize_message(message))
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            self.table.meta.client.transact_write_items(
                TransactItems=[
                    self._put_if_absent(
                        {
                            **award_key,
                            "message_id": message_id,
                            "story_id": story_id,
                            "xp": xp,
                            "word_count": word_count(message),
                            "severity": severity,
                            "created_at": created_at,
                        }
                    ),
                    self._put_if_absent(
                        {
                            **self._key(
                                user_sub, f"{MESSAGE_SK_PREFIX}{story_id}#{text_hash}"
                            ),
                            "message_id": message_id,
                            "created_at": created_at,
                        }
                    ),
                    self._add_to_total(user_sub, xp),
                ]
            )
        except ClientError as error:
            # One reason per item above, in the same order.
            reasons = _cancellation_codes(error)
            if reasons[:1] == [_CONDITION_FAILED]:
                return self._read_xp(award_key)
            if reasons[1:2] == [_CONDITION_FAILED]:
                return 0
            raise XpStoreError("Failed to save the learner's XP") from error
        except BotoCoreError as error:
            raise XpStoreError("Failed to save the learner's XP") from error
        return xp

    def award_reading(
        self, *, user_sub: str, story_id: str, scene: str, xp: int
    ) -> int:
        """Save the XP for reading a scene aloud and return how much it added.

        `scene` is the scene's text and `xp` what this reading is worth. Only
        what it is worth above the best earlier reading of the same text in the
        same story is added, so a scene never earns more than one perfect reading.
        """
        key = self._key(user_sub, f"{READING_SK_PREFIX}{story_id}#{_text_hash(scene)}")
        for _ in range(_READING_ATTEMPTS):
            paid = self._read_xp(key)
            earned = xp - paid
            if earned <= 0:
                return 0
            try:
                self.table.meta.client.transact_write_items(
                    TransactItems=[
                        self._raise_reading(key, paid=paid, xp=xp),
                        self._add_to_total(user_sub, earned),
                    ]
                )
                return earned
            except ClientError as error:
                # Another request paid for this scene, or changed the total, in
                # between: work out again what is left to pay.
                if not _OVERTAKEN.intersection(_cancellation_codes(error)):
                    raise XpStoreError("Failed to save the learner's XP") from error
            except BotoCoreError as error:
                raise XpStoreError("Failed to save the learner's XP") from error
        raise XpStoreError("Failed to save the learner's XP: too many requests at once")

    def total(self, user_sub: str) -> int:
        """Return the learner's total XP, 0 if they have not earned any."""
        return self._read_xp(self._key(user_sub, TOTAL_SK))

    def _raise_reading(
        self, key: dict[str, str], *, paid: int, xp: int
    ) -> dict[str, Any]:
        """Set what a scene has earned, only if it is still `paid`."""
        values: dict[str, Any] = {
            ":xp": xp,
            ":now": datetime.now(timezone.utc).isoformat(),
        }
        condition = "attribute_not_exists(PK)"
        if paid:
            condition = "xp = :paid"
            values[":paid"] = paid
        return {
            "Update": {
                "TableName": self.table.name,
                "Key": key,
                "UpdateExpression": "SET xp = :xp, updated_at = :now",
                "ConditionExpression": condition,
                "ExpressionAttributeValues": values,
            }
        }

    def _add_to_total(self, user_sub: str, xp: int) -> dict[str, Any]:
        return {
            "Update": {
                "TableName": self.table.name,
                "Key": self._key(user_sub, TOTAL_SK),
                "UpdateExpression": "ADD xp :xp",
                "ExpressionAttributeValues": {":xp": xp},
            }
        }

    def _put_if_absent(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "Put": {
                "TableName": self.table.name,
                "Item": item,
                "ConditionExpression": "attribute_not_exists(PK)",
            }
        }

    def _read_xp(self, key: dict[str, str]) -> int:
        try:
            response = self.table.get_item(Key=key, ConsistentRead=True)
        except (BotoCoreError, ClientError) as error:
            raise XpStoreError("Failed to read the learner's XP") from error
        return int(response.get("Item", {}).get("xp", 0))


def xp_store() -> XpStore:
    """Dependency injector for ``XpStore``."""
    return XpStore()
