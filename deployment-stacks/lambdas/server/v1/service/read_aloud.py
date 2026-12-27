"""XP for reading the Tutor's scenes aloud.

The learner's browser recognises the speech, so the server cannot hear whether a
scene was really read. It does make sure that a reading never earns more than the
scene is worth: it counts the words in its own copy of the scene, limits the
claimed number to that, and refuses readings faster than anyone can read.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from exceptions import (
    ConversationHistoryError,
    SceneNotFoundError,
    SessionNotFoundError,
)
from v1.models.xp import ReadingAward
from v1.service.conversation_history import ConversationHistory, utc_now
from v1.service.session_registry import SessionRegistry
from v1.service.xp.rules import is_too_fast, reading_xp, scene_words
from v1.service.xp.store import XpStore

logger = logging.getLogger(__name__)


class ReadAloudService:
    """Checks a reading against the stored scene and awards its XP."""

    def __init__(
        self,
        *,
        sessions: SessionRegistry,
        history: ConversationHistory,
        xp_store: XpStore,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.sessions = sessions
        self.history = history
        self.xp_store = xp_store
        self.clock = clock

    def record(
        self, *, user_sub: str, session_id: str, message_id: str, words_read: int
    ) -> ReadingAward:
        """Award XP for a scene read to its end.

        Raises SessionNotFoundError or SceneNotFoundError if the scene is not
        one of the caller's.
        """
        session = self.sessions.get_session(user_sub=user_sub, session_id=session_id)
        story_id = session.get("story_id")
        if not story_id:
            raise SessionNotFoundError("The session has no story to award XP for")
        message = self.history.tutor_message(
            user_sub=user_sub, session_id=session_id, message_id=message_id
        )
        if message is None:
            raise SceneNotFoundError("The scene was not found in this session")

        earned_before = int(message.get("reading_xp", 0))
        earned = self._award(user_sub, story_id, message, words_read)
        return ReadingAward(
            earned=earned,
            total=self.xp_store.total(user_sub),
            scene_xp=earned_before + earned,
        )

    def _award(
        self, user_sub: str, story_id: str, message: dict[str, Any], words_read: int
    ) -> int:
        scene = scene_words(message["tutor_response"])
        if words_read > len(scene):
            logger.warning(
                "Reading of %s claims %s words of %s",
                message["message_id"],
                words_read,
                len(scene),
            )
            words_read = len(scene)

        written_at = datetime.fromisoformat(message["created_at"])
        seconds = (self.clock() - written_at).total_seconds()
        if is_too_fast(words_read, seconds):
            logger.warning(
                "Reading of %s claims %s words in %.1f seconds",
                message["message_id"],
                words_read,
                seconds,
            )
            return 0

        earned = self.xp_store.award_reading(
            user_sub=user_sub,
            story_id=story_id,
            scene=" ".join(scene),
            xp=reading_xp(words_read),
        )
        if earned:
            try:
                self.history.add_reading_xp(message, earned)
            except ConversationHistoryError:
                # The learner has the XP; only the story's own sum will miss it.
                logger.exception("Failed to record reading XP in the history")
        return earned


def read_aloud_service() -> ReadAloudService:
    """Dependency injector for ``ReadAloudService``."""
    return ReadAloudService(
        sessions=SessionRegistry(), history=ConversationHistory(), xp_store=XpStore()
    )
