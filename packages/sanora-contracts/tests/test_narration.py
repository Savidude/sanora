from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from sanora_contracts import (
    NarrationRequest,
    narration_audio_key,
    narration_expires_at,
    narration_status_sk,
    session_partition_key,
)


def test_keys_place_narration_in_the_session_partition() -> None:
    assert session_partition_key("u1", "s1") == "USER#u1#SESSION#s1"
    assert narration_status_sk("m1") == "NARRATION#m1"
    assert narration_audio_key("u1", "s1", "m1") == "narration/u1/s1/m1.mp3"


def test_request_needs_the_message_and_rejects_unknown_fields() -> None:
    request = NarrationRequest.model_validate(
        {"user_sub": "u1", "session_id": "s1", "message_id": "m1", "message": "Hei[[hi]]!"}
    )

    assert request.message_en is None
    assert request.role == "tutor"
    with pytest.raises(ValidationError):
        NarrationRequest.model_validate({"user_sub": "u1", "session_id": "s1", "message_id": "m1"})
    with pytest.raises(ValidationError):
        NarrationRequest.model_validate(
            {"user_sub": "u1", "session_id": "s1", "message_id": "m1", "message": "x", "extra": 1}
        )


def test_items_expire_a_week_after_they_are_written() -> None:
    written = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)

    assert narration_expires_at(written) == int(
        datetime(2026, 12, 22, 12, 0, tzinfo=UTC).timestamp()
    )
