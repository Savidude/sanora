"""Data passed between the steps of scene narration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

# The speaker of everything outside quoted speech. The learner ("you") is never
# voiced: second-person narration belongs to the Narrator.
NARRATOR = "Narrator"

Gender = Literal["female", "male", "unknown"]
Age = Literal["child", "young", "adult", "old"]


class Character(BaseModel):
    """Someone who speaks in a scene, as the performance script describes them."""

    name: str
    gender: Gender
    age: Age


class ScriptLine(BaseModel):
    """A stretch of the scene read by one speaker in one mood."""

    speaker: str
    text: str
    mood: str


class Script(BaseModel):
    """A scene split into lines, with the characters who speak in it."""

    characters: list[Character]
    lines: list[ScriptLine]


@dataclass(frozen=True)
class CastMember:
    """A character's voice, kept for the whole session."""

    name: str
    voice: str
    gender: str
    age: str


@dataclass(frozen=True)
class Audio:
    """Synthesized speech as a WAV file."""

    wav: bytes
    seconds: float
