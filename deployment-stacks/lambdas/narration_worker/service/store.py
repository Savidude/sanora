"""The worker's reads and writes: the session's voices, the audio and its status.

The items live in the narration table, and every write pushes their expiry a
week ahead. The layout is shared with the messaging Lambda; see
`sanora_contracts.narration`.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from sanora_contracts import (
    NARRATION_CAST_SK,
    narration_expires_at,
    narration_status_sk,
    session_partition_key,
)

from exceptions import NarrationStoreError
from models.narration import CastMember

AUDIO_CONTENT_TYPE = "audio/mpeg"


class NarrationStore:
    """DynamoDB and S3 access for making narration."""

    def __init__(self, table: Any, s3_client: Any, bucket: str):
        self.table = table
        self.s3 = s3_client
        self.bucket = bucket

    # --- Status -------------------------------------------------------------

    def mark_ready(
        self,
        *,
        user_sub: str,
        session_id: str,
        message_id: str,
        s3_key: str,
        seconds: float,
        now: datetime,
    ) -> None:
        self._update_status(
            user_sub,
            session_id,
            message_id,
            "SET #status = :ready, updated_at = :now, expires_at = :expires, "
            "s3_key = :key, seconds = :seconds REMOVE #error",
            {
                ":ready": "ready",
                ":now": now.isoformat(),
                ":expires": narration_expires_at(now),
                ":key": s3_key,
                ":seconds": Decimal(str(round(seconds, 1))),
            },
        )

    def mark_failed(
        self,
        *,
        user_sub: str,
        session_id: str,
        message_id: str,
        error: str,
        now: datetime,
    ) -> None:
        self._update_status(
            user_sub,
            session_id,
            message_id,
            "SET #status = :failed, updated_at = :now, expires_at = :expires, "
            "#error = :error",
            {
                ":failed": "failed",
                ":now": now.isoformat(),
                ":expires": narration_expires_at(now),
                ":error": error[:500],
            },
        )

    def _update_status(
        self,
        user_sub: str,
        session_id: str,
        message_id: str,
        expression: str,
        values: dict[str, Any],
    ) -> None:
        try:
            self.table.update_item(
                Key={
                    "PK": session_partition_key(user_sub, session_id),
                    "SK": narration_status_sk(message_id),
                },
                UpdateExpression=expression,
                ExpressionAttributeNames={"#status": "status", "#error": "error"},
                ExpressionAttributeValues=values,
            )
        except (ClientError, BotoCoreError) as error:
            raise NarrationStoreError(
                "Failed to update the narration status"
            ) from error

    # --- The session's voices -----------------------------------------------

    def _cast_key(self, user_sub: str, session_id: str) -> dict[str, str]:
        return {
            "PK": session_partition_key(user_sub, session_id),
            "SK": NARRATION_CAST_SK,
        }

    def get_cast(self, *, user_sub: str, session_id: str) -> dict[str, CastMember]:
        try:
            item = self.table.get_item(
                Key=self._cast_key(user_sub, session_id), ConsistentRead=True
            ).get("Item")
        except (ClientError, BotoCoreError) as error:
            raise NarrationStoreError("Failed to read the session's voices") from error
        cast = (item or {}).get("cast") or {}
        return {
            name: CastMember(
                name=name,
                voice=member["voice"],
                gender=member.get("gender", "unknown"),
                age=member.get("age", "adult"),
            )
            for name, member in cast.items()
        }

    def add_cast_members(
        self,
        *,
        user_sub: str,
        session_id: str,
        members: list[CastMember],
        now: datetime,
    ) -> dict[str, CastMember]:
        """Add voices for new characters and return the whole cast.

        A character who was given a voice in the meantime (by the narration of
        another message) keeps that voice. The cast expires a week after a
        character was last added.
        """
        if members:
            key = self._cast_key(user_sub, session_id)
            names = {"#cast": "cast"} | {
                f"#n{i}": m.name for i, m in enumerate(members)
            }
            values = {
                f":m{i}": {"voice": m.voice, "gender": m.gender, "age": m.age}
                for i, m in enumerate(members)
            }
            assignments = ", ".join(
                f"#cast.#n{i} = if_not_exists(#cast.#n{i}, :m{i})"
                for i in range(len(members))
            )
            try:
                # A nested attribute can only be set once the map exists.
                self.table.update_item(
                    Key=key,
                    UpdateExpression=(
                        "SET #cast = if_not_exists(#cast, :empty), expires_at = :expires"
                    ),
                    ExpressionAttributeNames={"#cast": "cast"},
                    ExpressionAttributeValues={
                        ":empty": {},
                        ":expires": narration_expires_at(now),
                    },
                )
                self.table.update_item(
                    Key=key,
                    UpdateExpression=f"SET {assignments}",
                    ExpressionAttributeNames=names,
                    ExpressionAttributeValues=values,
                )
            except (ClientError, BotoCoreError) as error:
                raise NarrationStoreError(
                    "Failed to save the session's voices"
                ) from error
        return self.get_cast(user_sub=user_sub, session_id=session_id)

    # --- Audio --------------------------------------------------------------

    def put_audio(self, s3_key: str, mp3: bytes) -> None:
        try:
            self.s3.put_object(
                Bucket=self.bucket,
                Key=s3_key,
                Body=mp3,
                ContentType=AUDIO_CONTENT_TYPE,
                CacheControl="private, max-age=86400",
            )
        except (ClientError, BotoCoreError) as error:
            raise NarrationStoreError("Failed to store the narration audio") from error
