"""The speech synthesis interface. Nothing else knows which provider is used."""

from __future__ import annotations

from typing import Protocol

from models.narration import Audio, ScriptLine


class Synthesizer(Protocol):
    """Turns a performance script into speech."""

    def synthesize(self, lines: list[ScriptLine], voices: dict[str, str]) -> Audio:
        """Read `lines` aloud, each in its speaker's voice from `voices`, as one clip."""
        ...
