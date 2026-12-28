"""Making one message's audio.

For a Tutor message: strip the glosses, write a performance script, give each
new character a voice, and synthesize the whole scene in one request. A
learner's reply is one line in a voice of its own, so it needs no script or
cast. Then encode the audio as MP3, store it and mark the message ready.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sanora_contracts import NarrationRequest, narration_audio_key, strip_glosses

from models.narration import NARRATOR, Character, Script, ScriptLine
from service.encoding import wav_to_mp3
from service.script import make_script
from service.store import NarrationStore
from service.synthesizer import Synthesizer
from service.voices import LEARNER_VOICE, assign_voices, voices_for

logger = logging.getLogger(__name__)

LEARNER = "Learner"
LEARNER_MOOD = "calm and friendly"


def utc_now() -> datetime:
    return datetime.now(UTC)


class Narrator:
    """Reads messages aloud and stores the audio."""

    def __init__(
        self,
        *,
        store: NarrationStore,
        text_client: Callable[[], Any],
        synthesizer: Callable[[], Synthesizer],
        clock: Callable[[], datetime] = utc_now,
    ):
        self.store = store
        self.text_client = text_client
        self.synthesizer = synthesizer
        self.clock = clock

    def narrate(self, request: NarrationRequest) -> None:
        """Make and store the message's audio.

        Records a failure before raising, so the client sees it and the
        messaging Lambda can try again.
        """
        started = time.monotonic()
        try:
            self._narrate(request, started)
        except Exception as error:
            logger.exception("Narration failed for message %s", request.message_id)
            self.store.mark_failed(
                user_sub=request.user_sub,
                session_id=request.session_id,
                message_id=request.message_id,
                error=f"{type(error).__name__}: {error}",
                now=self.clock(),
            )
            raise

    def _narrate(self, request: NarrationRequest, started: float) -> None:
        ids = {"user_sub": request.user_sub, "session_id": request.session_id}
        if request.role == "learner":
            lines, voices, source = _reply_performance(request)
        else:
            lines, voices, source = self._scene_performance(request)

        audio = self.synthesizer().synthesize(lines, voices)
        mp3 = wav_to_mp3(audio.wav)
        key = narration_audio_key(request.user_sub, request.session_id, request.message_id)
        self.store.put_audio(key, mp3)
        self.store.mark_ready(
            **ids,
            message_id=request.message_id,
            s3_key=key,
            seconds=audio.seconds,
            now=self.clock(),
        )
        logger.info(
            "Narrated %s message %s: %d characters, %d lines, %d speakers, "
            "%.1fs of audio, %d KB, script %s, took %.1fs",
            request.role,
            request.message_id,
            sum(len(line.text) for line in lines),
            len(lines),
            len({line.speaker for line in lines}),
            audio.seconds,
            len(mp3) // 1024,
            source,
            time.monotonic() - started,
        )

    def _scene_performance(
        self, request: NarrationRequest
    ) -> tuple[list[ScriptLine], dict[str, str], str]:
        """The scene's lines, every speaker's voice, and where the script is from."""
        ids = {"user_sub": request.user_sub, "session_id": request.session_id}
        finnish = strip_glosses(request.message)
        if not finnish:
            raise ValueError("The Tutor message has no Finnish text")

        cast = self.store.get_cast(**ids)
        script, from_model = make_script(
            self.text_client(), finnish, request.message_en or "", list(cast.values())
        )
        new_members = assign_voices(_speaking_characters(script), cast)
        if new_members:
            cast = self.store.add_cast_members(
                **ids, members=new_members, now=self.clock()
            )
        source = "from the model" if from_model else "narrator only"
        return script.lines, voices_for(cast), source


def _reply_performance(
    request: NarrationRequest,
) -> tuple[list[ScriptLine], dict[str, str], str]:
    """The learner's reply as one line in the learner's voice."""
    text = request.message.strip()
    if not text:
        raise ValueError("The learner's message has no text")
    line = ScriptLine(speaker=LEARNER, text=text, mood=LEARNER_MOOD)
    return [line], {LEARNER: LEARNER_VOICE}, "not needed"


def _speaking_characters(script: Script) -> list[Character]:
    """The script's characters, plus any speaker it forgot to list."""
    characters = list(script.characters)
    listed = {character.name for character in characters}
    for line in script.lines:
        if line.speaker != NARRATOR and line.speaker not in listed:
            characters.append(
                Character(name=line.speaker, gender="unknown", age="adult")
            )
            listed.add(line.speaker)
    return characters
