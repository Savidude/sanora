"""Listening to a finished story from start to end.

The learner can play a completed story, scenes and replies in order, for a
week from starting it. Their replies are read corrected, in a voice of their
own.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sanora_contracts import NARRATION_RETENTION

from v1.service.conversation_history import TUTOR_ROLE


def reply_text(message: str, review: dict[str, Any] | None) -> str | None:
    """The learner's whole message in correct Finnish, or None if it is unknown.

    Reviews stored before `corrected_message` existed only have the corrected
    sentences, not the whole message.
    """
    if not review:
        return None
    if not review.get("error_details"):
        return message.strip() or None
    return (review.get("corrected_message") or "").strip() or None


def listening_ends_at(started_at: datetime) -> datetime:
    """When a story started at `started_at` can no longer be listened to."""
    return started_at + NARRATION_RETENTION


def replay_until(messages: list[dict[str, Any]], now: datetime) -> datetime | None:
    """Until when the story can be listened to, or None if it cannot be.

    `messages` is the session's whole stored history, in order. The story must
    be complete, and every message must have audio that can be asked for.
    """
    if not messages:
        return None
    last = messages[-1]
    if last.get("role") != TUTOR_ROLE or not last["tutor_response"].get(
        "story_complete"
    ):
        return None
    if not all(_can_be_heard(message) for message in messages):
        return None
    ends_at = listening_ends_at(datetime.fromisoformat(messages[0]["created_at"]))
    return ends_at if now < ends_at else None


def _can_be_heard(message: dict[str, Any]) -> bool:
    if not message.get("message_id"):
        return False
    if message.get("role") == TUTOR_ROLE:
        return True
    return reply_text(message["message"], message.get("response_review")) is not None
