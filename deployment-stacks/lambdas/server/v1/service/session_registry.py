"""DynamoDB registry for authenticated Tutor sessions."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

import boto3
from botocore.exceptions import ClientError

from exceptions import (
    SessionAlreadyExistsError,
    SessionNotFoundError,
    SessionRegistryError,
)

SESSION_TTL = timedelta(days=90)
PENDING_STATUS = "pending"
ACTIVE_STATUS = "active"
FAILED_STATUS = "failed"
COMPLETE_STATUS = "complete"


class SessionRegistry:
    """Persist public-session ownership and AgentCore runtime identifiers."""

    def __init__(self, table: Any | None = None):
        if table is None:
            table_name = os.getenv("TUTOR_SESSION_TABLE_NAME")
            if not table_name:
                raise SessionRegistryError(
                    "TUTOR_SESSION_TABLE_NAME is not configured"
                )
            table = boto3.resource(
                "dynamodb", region_name="eu-central-1"
            ).Table(table_name)

        self.table = table

    @staticmethod
    def _key(user_sub: str, session_id: str) -> dict[str, str]:
        return {
            "PK": f"USER#{user_sub}",
            "SK": f"SESSION#{session_id}",
        }

    def create_session(
        self,
        *,
        user_sub: str,
        session_id: str,
        runtime_session_id: str,
        story_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a pending session owned by ``user_sub``."""
        now = datetime.now(timezone.utc)
        item: dict[str, Any] = {
            **self._key(user_sub, session_id),
            "user_sub": user_sub,
            "session_id": session_id,
            "runtime_session_id": runtime_session_id,
            "status": PENDING_STATUS,
            "created_at": now.isoformat(),
            "last_seen_at": now.isoformat(),
            "expires_at": int((now + SESSION_TTL).timestamp()),
        }
        if story_id is not None:
            item["story_id"] = story_id

        try:
            self.table.put_item(
                Item=item,
                ConditionExpression=(
                    "attribute_not_exists(PK) AND attribute_not_exists(SK)"
                ),
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise SessionAlreadyExistsError(
                    "The requested session already exists"
                ) from error
            raise SessionRegistryError("Failed to create Tutor session") from error

        return item

    def activate_session(self, *, user_sub: str, session_id: str) -> None:
        """Mark a successfully initialized session as active."""
        try:
            self.table.update_item(
                Key=self._key(user_sub, session_id),
                UpdateExpression=(
                    "SET #status = :active, last_seen_at = :last_seen "
                    "REMOVE failure_reason"
                ),
                ConditionExpression="#status = :pending",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":active": ACTIVE_STATUS,
                    ":pending": PENDING_STATUS,
                    ":last_seen": datetime.now(timezone.utc).isoformat(),
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise SessionNotFoundError(
                    "The Tutor session is no longer pending"
                ) from error
            raise SessionRegistryError(
                "Failed to activate Tutor session"
            ) from error

    def fail_session(
        self,
        *,
        user_sub: str,
        session_id: str,
        reason: str,
    ) -> None:
        """Mark a failed initialization so it cannot be continued."""
        try:
            self.table.update_item(
                Key=self._key(user_sub, session_id),
                UpdateExpression=(
                    "SET #status = :failed, failure_reason = :reason, "
                    "last_seen_at = :last_seen"
                ),
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":failed": FAILED_STATUS,
                    ":reason": reason[:500],
                    ":last_seen": datetime.now(timezone.utc).isoformat(),
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return
            raise SessionRegistryError("Failed to update Tutor session") from error

    def get_active_session(
        self,
        *,
        user_sub: str,
        session_id: str,
    ) -> dict[str, Any]:
        """Return an active, non-expired session owned by ``user_sub``."""
        item = self.get_session(user_sub=user_sub, session_id=session_id)
        if item.get("status") != ACTIVE_STATUS:
            raise SessionNotFoundError("Tutor session was not found")
        return item

    def get_session(self, *, user_sub: str, session_id: str) -> dict[str, Any]:
        """Return a session owned by ``user_sub`` that is active or completed."""
        try:
            response = self.table.get_item(
                Key=self._key(user_sub, session_id),
                ConsistentRead=True,
            )
        except ClientError as error:
            raise SessionRegistryError("Failed to read Tutor session") from error

        item = response.get("Item")
        now = int(datetime.now(timezone.utc).timestamp())
        if (
            not item
            or item.get("user_sub") != user_sub
            or item.get("status") not in (ACTIVE_STATUS, COMPLETE_STATUS)
            # Completed sessions are kept for good, so they have no expiry.
            or (
                item["status"] == ACTIVE_STATUS
                and int(item.get("expires_at", 0)) <= now
            )
        ):
            raise SessionNotFoundError("Tutor session was not found")

        return item

    def touch_session(
        self,
        *,
        user_sub: str,
        session_id: str,
        current_story_state: int,
        story_complete: bool,
    ) -> None:
        """Update activity, story state, and completion status.

        Completing the session removes `expires_at`, so it is kept for good.
        """
        now = int(datetime.now(timezone.utc).timestamp())
        update_expression = (
            "SET #status = :status, last_seen_at = :last_seen, "
            "current_story_state = :current_story_state"
        )
        if story_complete:
            update_expression += " REMOVE expires_at"
        try:
            self.table.update_item(
                Key=self._key(user_sub, session_id),
                UpdateExpression=update_expression,
                ConditionExpression=(
                    "#status = :active AND expires_at > :now"
                ),
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":active": ACTIVE_STATUS,
                    ":status": (
                        COMPLETE_STATUS if story_complete else ACTIVE_STATUS
                    ),
                    ":now": now,
                    ":last_seen": datetime.now(timezone.utc).isoformat(),
                    ":current_story_state": current_story_state,
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise SessionNotFoundError("Tutor session was not found") from error
            raise SessionRegistryError("Failed to update Tutor session") from error
