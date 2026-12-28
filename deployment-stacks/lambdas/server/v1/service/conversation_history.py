"""DynamoDB store for daily Tutor conversation histories."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from sanora_contracts import session_partition_key

from exceptions import ConversationHistoryError

USER_ROLE = "user"
TUTOR_ROLE = "tutor"
# Message items have sort keys starting with this. Other items in a session's
# partition (such as narration status) use other prefixes.
MESSAGE_SK_PREFIX = "MSG#"


def history_partition_key(user_sub: str, session_id: str) -> str:
    """Return the partition holding one learner's session.

    The narration worker writes to the same partition, so the format lives in
    `sanora_contracts`.
    """
    return session_partition_key(user_sub, session_id)


class ConversationHistory:
    """Persist and rebuild the messages exchanged in a daily Tutor session.

    Items are partitioned by owner and session so that a query can only ever
    return messages belonging to the caller. The sort key starts with an ISO-8601
    UTC timestamp, so a query returns messages in conversation order.
    """

    def __init__(self, table: Any | None = None):
        if table is None:
            table_name = os.getenv("CONVERSATION_HISTORY_TABLE_NAME")
            if not table_name:
                raise ConversationHistoryError(
                    "CONVERSATION_HISTORY_TABLE_NAME is not configured"
                )
            table = boto3.resource(
                "dynamodb", region_name="eu-central-1"
            ).Table(table_name)

        self.table = table

    @staticmethod
    def _partition_key(user_sub: str, session_id: str) -> str:
        return history_partition_key(user_sub, session_id)

    def _item(
        self,
        *,
        user_sub: str,
        session_id: str,
        role: str,
        created_at: datetime,
        content: dict[str, Any],
    ) -> dict[str, Any]:
        created_at_text = created_at.isoformat()
        return {
            "PK": self._partition_key(user_sub, session_id),
            "SK": f"{MESSAGE_SK_PREFIX}{created_at_text}#{uuid.uuid4().hex}",
            "user_sub": user_sub,
            "session_id": session_id,
            "role": role,
            "created_at": created_at_text,
            **content,
        }

    def record_turn(
        self,
        *,
        user_sub: str,
        session_id: str,
        tutor_response: dict[str, Any],
        tutor_responded_at: datetime,
        user_message: str | None = None,
        user_sent_at: datetime | None = None,
        xp_earned: int | None = None,
    ) -> str:
        """Store one conversation turn and return the Tutor message's ID.

        The initialization turn has no user message, so only the Tutor
        response is stored for it. The ID is how the learner asks for the
        narration of that message. `xp_earned` is what the learner message
        this responds to earned.
        """
        message_id = uuid.uuid4().hex
        xp_content = {} if xp_earned is None else {"xp_earned": xp_earned}
        items = []
        if user_message is not None:
            items.append(
                self._item(
                    user_sub=user_sub,
                    session_id=session_id,
                    role=USER_ROLE,
                    created_at=user_sent_at or tutor_responded_at,
                    content={"message": user_message},
                )
            )
        items.append(
            self._item(
                user_sub=user_sub,
                session_id=session_id,
                role=TUTOR_ROLE,
                created_at=tutor_responded_at,
                # boto3 rejects floats, so round-trip through JSON as Decimals.
                content={
                    "message_id": message_id,
                    "tutor_response": json.loads(
                        json.dumps(tutor_response), parse_float=Decimal
                    ),
                    **xp_content,
                },
            )
        )

        try:
            with self.table.batch_writer() as batch:
                for item in items:
                    batch.put_item(Item=item)
        except ClientError as error:
            raise ConversationHistoryError(
                "Failed to record Tutor conversation history"
            ) from error
        return message_id

    def record_user_message(
        self,
        *,
        user_sub: str,
        session_id: str,
        user_message: str,
        user_sent_at: datetime,
        response_review: dict[str, Any] | None = None,
    ) -> str:
        """Store a learner message on its own and return its message ID.

        A learner turn has two steps, so the message is stored when it is
        reviewed and the Tutor response is stored when the story advances. The
        review is kept with the message so the learner can ask about it later,
        and the returned ID is how they refer to that review.
        """
        message_id = uuid.uuid4().hex
        content: dict[str, Any] = {"message_id": message_id, "message": user_message}
        if response_review is not None:
            # boto3 rejects floats, so round-trip through JSON as Decimals.
            content["response_review"] = json.loads(
                json.dumps(response_review), parse_float=Decimal
            )
        item = self._item(
            user_sub=user_sub,
            session_id=session_id,
            role=USER_ROLE,
            created_at=user_sent_at,
            content=content,
        )
        try:
            self.table.put_item(Item=item)
        except ClientError as error:
            raise ConversationHistoryError(
                "Failed to record Tutor conversation history"
            ) from error
        return message_id

    def latest_message(
        self, *, user_sub: str, session_id: str
    ) -> dict[str, Any] | None:
        """Return the newest message in the session, whoever sent it."""
        try:
            response = self.table.query(
                KeyConditionExpression=(
                    Key("PK").eq(self._partition_key(user_sub, session_id))
                    & Key("SK").begins_with(MESSAGE_SK_PREFIX)
                ),
                ScanIndexForward=False,
                Limit=1,
                ConsistentRead=True,
            )
        except ClientError as error:
            raise ConversationHistoryError(
                "Failed to read Tutor conversation history"
            ) from error
        items = response.get("Items", [])
        return items[0] if items else None

    def tutor_message(
        self, *, user_sub: str, session_id: str, message_id: str
    ) -> dict[str, Any] | None:
        """Return the Tutor message with this ID in the caller's session, or None."""
        for item in self.get_history(user_sub=user_sub, session_id=session_id):
            if item.get("role") == TUTOR_ROLE and item.get("message_id") == message_id:
                return item
        return None

    def add_reading_xp(self, message: dict[str, Any], xp: int) -> None:
        """Add to what reading a stored Tutor message aloud has earned."""
        try:
            self.table.update_item(
                Key={"PK": message["PK"], "SK": message["SK"]},
                UpdateExpression="ADD reading_xp :xp",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={":xp": xp},
            )
        except ClientError as error:
            raise ConversationHistoryError(
                "Failed to record the XP for reading aloud"
            ) from error

    def get_history(
        self,
        *,
        user_sub: str,
        session_id: str,
    ) -> list[dict[str, Any]]:
        """Return the caller's messages for ``session_id`` in conversation order."""
        query_kwargs: dict[str, Any] = {
            "KeyConditionExpression": (
                Key("PK").eq(self._partition_key(user_sub, session_id))
                & Key("SK").begins_with(MESSAGE_SK_PREFIX)
            ),
            "ScanIndexForward": True,
            # `/advance` reads the history straight after writing to it.
            "ConsistentRead": True,
        }
        items: list[dict[str, Any]] = []
        try:
            while True:
                response = self.table.query(**query_kwargs)
                items.extend(response.get("Items", []))
                last_key = response.get("LastEvaluatedKey")
                if not last_key:
                    break
                query_kwargs["ExclusiveStartKey"] = last_key
        except ClientError as error:
            raise ConversationHistoryError(
                "Failed to read Tutor conversation history"
            ) from error

        return items


def utc_now() -> datetime:
    """Return the current UTC time."""
    return datetime.now(timezone.utc)
