"""Contracts for the Tutor agent response."""

from typing import Any

from pydantic import BaseModel


class TutorHint(BaseModel):
    """A vocabulary hint included with a Tutor response."""

    finnish: str
    english: str


class TutorResponse(BaseModel):
    """Response returned by the Tutor AgentCore runtime."""

    message: str
    message_en: Any
    hints: list[TutorHint]
    current_story_state: int
