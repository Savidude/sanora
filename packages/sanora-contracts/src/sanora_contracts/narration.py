"""What the messaging API and the narration worker share about narration.

The messaging Lambda starts the `narration-worker` Lambda with a
`NarrationRequest` for each new Tutor message, and for each learner reply
when the learner listens to the finished story. Both keep narration items in
the narration table, in a partition per session
(`session_partition_key(...)`), so the partition key alone ties every item to
its learner:

- `NARRATION#<message_id>`: the status of one message's audio, with
  `status` (`pending`, `ready` or `failed`), `attempts`, `updated_at`
  (ISO 8601), and `s3_key` and `seconds` once ready, or `error` once failed.
  The messaging Lambda claims a message (`pending`, one more attempt); the
  worker marks it `ready` or `failed`.
- `NARRATION_CAST`: a `cast` map of every character who has spoken so far to
  their `voice`, `gender` and `age`. Only the worker reads and writes it.

Every write sets `expires_at` (`narration_expires_at(now)`), and DynamoDB
deletes the item `NARRATION_RETENTION` after its last write. DynamoDB can be a
few days late, so readers treat an item past `expires_at` as gone.

The audio is stored as MP3 at `narration_audio_key(...)` in the narration
audio bucket. The bucket keeps it a day longer than the items, so a link handed
out just before an item expires still works.
"""

from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

NarrationStatusValue = Literal["pending", "ready", "failed"]
NarrationRole = Literal["tutor", "learner"]

NARRATION_STATUS_SK_PREFIX = "NARRATION#"
NARRATION_CAST_SK = "NARRATION_CAST"
NARRATION_RETENTION = timedelta(days=7)


class NarrationRequest(BaseModel):
    """The message the narration worker is asked to read aloud."""

    model_config = ConfigDict(extra="forbid")

    user_sub: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    message_id: str = Field(min_length=1)
    # A learner's message is read as it is, by one voice of its own.
    role: NarrationRole = "tutor"
    # The learner's corrected message, or the Tutor's Finnish message as stored in the history: plain Finnish, or
    # for messages stored before annotations existed, with glosses inline.
    message: str = Field(min_length=1)
    # The English original, which helps tell who speaks and in what mood.
    message_en: str | None = None


def session_partition_key(user_sub: str, session_id: str) -> str:
    """The conversation history partition holding one learner's session."""
    return f"USER#{user_sub}#SESSION#{session_id}"


def narration_status_sk(message_id: str) -> str:
    return f"{NARRATION_STATUS_SK_PREFIX}{message_id}"


def narration_expires_at(now: datetime) -> int:
    """The `expires_at` of an item written at `now`, in epoch seconds as TTL needs."""
    return int((now + NARRATION_RETENTION).timestamp())


def narration_audio_key(user_sub: str, session_id: str, message_id: str) -> str:
    """Where one message's MP3 is stored in the narration audio bucket."""
    return f"narration/{user_sub}/{session_id}/{message_id}.mp3"
