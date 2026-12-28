"""The messaging Lambda's side of narration: claiming messages and linking audio.

Narration items live in the narration table, in a partition per session, so
the partition key alone limits every read and write to the caller's own
session. Every write pushes an item's expiry a week ahead. The layout is shared
with the narration worker, which marks messages ready or failed; see
`sanora_contracts.narration`.

The messages themselves are read from the conversation history table.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import BotoCoreError, ClientError
from sanora_contracts import (
    NarrationStatusValue,
    narration_expires_at,
    narration_status_sk,
    session_partition_key,
)

from exceptions import NarrationStoreError
from v1.service.conversation_history import (
    MESSAGE_SK_PREFIX,
    history_partition_key,
)


@dataclass(frozen=True)
class NarrationStatus:
    """Where one message's audio stands."""

    status: NarrationStatusValue
    attempts: int
    updated_at: datetime
    s3_key: str | None = None
    # Epoch seconds. Items written before expiry existed have none.
    expires_at: int | None = None

    def expired(self, now: datetime) -> bool:
        """Whether DynamoDB should already have deleted the item.

        TTL deletion can be days late, and the audio may be gone by then.
        """
        return self.expires_at is not None and self.expires_at <= now.timestamp()


def _iso(moment: datetime) -> str:
    return moment.isoformat()


class NarrationStore:
    """DynamoDB and S3 access for tracking narration and linking its audio."""

    def __init__(
        self, *, history_table: Any, narration_table: Any, s3_client: Any, bucket: str
    ):
        self.history_table = history_table
        self.table = narration_table
        self.s3 = s3_client
        self.bucket = bucket

    # --- The message --------------------------------------------------------

    def find_message(
        self, *, user_sub: str, session_id: str, message_id: str
    ) -> dict[str, Any] | None:
        """Return the caller's Tutor or learner message with this ID, or None."""
        query: dict[str, Any] = {
            "KeyConditionExpression": (
                Key("PK").eq(history_partition_key(user_sub, session_id))
                & Key("SK").begins_with(MESSAGE_SK_PREFIX)
            ),
            "FilterExpression": Attr("message_id").eq(message_id),
        }
        try:
            while True:
                response = self.history_table.query(**query)
                if response.get("Items"):
                    return response["Items"][0]
                last_key = response.get("LastEvaluatedKey")
                if not last_key:
                    return None
                query["ExclusiveStartKey"] = last_key
        except (ClientError, BotoCoreError) as error:
            raise NarrationStoreError("Failed to read the message") from error

    def story_started_at(self, *, user_sub: str, session_id: str) -> datetime | None:
        """When the session's opening message was written, or None if there is none."""
        try:
            items = self.history_table.query(
                KeyConditionExpression=(
                    Key("PK").eq(history_partition_key(user_sub, session_id))
                    & Key("SK").begins_with(MESSAGE_SK_PREFIX)
                ),
                ScanIndexForward=True,
                Limit=1,
            ).get("Items", [])
        except (ClientError, BotoCoreError) as error:
            raise NarrationStoreError("Failed to read the story's start") from error
        return datetime.fromisoformat(items[0]["created_at"]) if items else None

    # --- Status -------------------------------------------------------------

    def _status_key(
        self, user_sub: str, session_id: str, message_id: str
    ) -> dict[str, str]:
        return {
            "PK": session_partition_key(user_sub, session_id),
            "SK": narration_status_sk(message_id),
        }

    def get_status(
        self, *, user_sub: str, session_id: str, message_id: str
    ) -> NarrationStatus | None:
        try:
            item = self.table.get_item(
                Key=self._status_key(user_sub, session_id, message_id),
                ConsistentRead=True,
            ).get("Item")
        except (ClientError, BotoCoreError) as error:
            raise NarrationStoreError("Failed to read the narration status") from error
        if item is None:
            return None
        return NarrationStatus(
            status=item["status"],
            attempts=int(item.get("attempts", 0)),
            updated_at=datetime.fromisoformat(item["updated_at"]),
            s3_key=item.get("s3_key"),
            expires_at=int(item["expires_at"]) if "expires_at" in item else None,
        )

    def mark_pending(
        self,
        *,
        user_sub: str,
        session_id: str,
        message_id: str,
        now: datetime,
        stale_before: datetime,
    ) -> bool:
        """Claim the message for a new attempt and return whether it was claimed.

        A message is not claimed when its audio is ready, or when another
        attempt is already pending and was started after `stale_before`. That
        keeps two requests from starting the same work twice.
        """
        try:
            self.table.update_item(
                Key=self._status_key(user_sub, session_id, message_id),
                UpdateExpression=(
                    "SET #status = :pending, updated_at = :now, expires_at = :expires, "
                    "attempts = if_not_exists(attempts, :zero) + :one "
                    "REMOVE #error"
                ),
                ConditionExpression=(
                    "attribute_not_exists(#status) OR "
                    "(#status <> :ready AND (#status <> :pending OR updated_at < :stale))"
                ),
                ExpressionAttributeNames={"#status": "status", "#error": "error"},
                ExpressionAttributeValues={
                    ":pending": "pending",
                    ":ready": "ready",
                    ":now": _iso(now),
                    ":expires": narration_expires_at(now),
                    ":stale": _iso(stale_before),
                    ":zero": 0,
                    ":one": 1,
                },
            )
        except ClientError as error:
            if (
                error.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                return False
            raise NarrationStoreError(
                "Failed to update the narration status"
            ) from error
        except BotoCoreError as error:
            raise NarrationStoreError(
                "Failed to update the narration status"
            ) from error
        return True

    def mark_failed(
        self,
        *,
        user_sub: str,
        session_id: str,
        message_id: str,
        error: str,
        now: datetime,
    ) -> None:
        """Record that the worker could not be started, so the next check retries."""
        try:
            self.table.update_item(
                Key=self._status_key(user_sub, session_id, message_id),
                UpdateExpression=(
                    "SET #status = :failed, updated_at = :now, expires_at = :expires, "
                    "#error = :error"
                ),
                ExpressionAttributeNames={"#status": "status", "#error": "error"},
                ExpressionAttributeValues={
                    ":failed": "failed",
                    ":now": _iso(now),
                    ":expires": narration_expires_at(now),
                    ":error": error[:500],
                },
            )
        except (ClientError, BotoCoreError) as store_error:
            raise NarrationStoreError(
                "Failed to update the narration status"
            ) from store_error

    def forget_expired(
        self, *, user_sub: str, session_id: str, message_id: str, now: datetime
    ) -> None:
        """Delete the status item if it has expired, so the message starts over.

        Does nothing if another request renewed it in the meantime.
        """
        try:
            self.table.delete_item(
                Key=self._status_key(user_sub, session_id, message_id),
                ConditionExpression="expires_at <= :now",
                ExpressionAttributeValues={":now": int(now.timestamp())},
            )
        except ClientError as error:
            if (
                error.response.get("Error", {}).get("Code")
                != "ConditionalCheckFailedException"
            ):
                raise NarrationStoreError(
                    "Failed to delete the expired narration status"
                ) from error
        except BotoCoreError as error:
            raise NarrationStoreError(
                "Failed to delete the expired narration status"
            ) from error

    # --- Audio --------------------------------------------------------------

    def presigned_url(self, s3_key: str, expires_in: int) -> str:
        try:
            return self.s3.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": s3_key},
                ExpiresIn=expires_in,
            )
        except (ClientError, BotoCoreError) as error:
            raise NarrationStoreError("Failed to link the narration audio") from error
