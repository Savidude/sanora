"""Contracts for the Tutor agent response."""

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class TutorHint(BaseModel):
    """A vocabulary hint included with a Tutor response."""

    finnish: str
    english: str


class TutorResponseResult(StrEnum):
    """Classification of the learner's Finnish response."""

    CORRECT = "correct"
    MINOR = "minor"
    INCORRECT = "incorrect"


class TutorCorrection(BaseModel):
    """A complete corrected sentence and its English translation."""

    finnish: str = Field(min_length=1)
    english: str = Field(min_length=1)

    @field_validator("finnish", "english")
    @classmethod
    def validate_text(cls, value: str) -> str:
        """Reject blank correction text."""
        value = value.strip()
        if not value:
            raise ValueError("correction text must not be blank")
        return value


class TutorErrorDetails(BaseModel):
    """Details explaining a minor or incorrect learner response."""

    user_mistake: str = Field(min_length=1)
    corrections: list[TutorCorrection] = Field(min_length=1)
    explanation: str = Field(min_length=1)

    @field_validator("user_mistake", "explanation")
    @classmethod
    def validate_text(cls, value: str) -> str:
        """Reject blank error-detail text."""
        value = value.strip()
        if not value:
            raise ValueError("error detail text must not be blank")
        return value


class TutorResponseReview(BaseModel):
    """Review of the learner's latest Finnish response."""

    result: TutorResponseResult
    translation_en: str | None = None
    feedback: str = Field(min_length=1)
    error_details: TutorErrorDetails | None = None


class TutorReviewResponse(BaseModel):
    """Review of a learner message, returned before the story continues.

    A learner turn has two steps: `continue` reviews the message and returns this
    response; `advance` then continues the story and returns a `TutorResponse`.
    """

    response_review: TutorResponseReview


class TutorTurnConflict(BaseModel):
    """Returned instead of a response when a request does not fit the turn step.

    - `advance_pending`: a reviewed message must be advanced before a new one.
    - `nothing_to_advance`: there is no reviewed message waiting to be advanced.
    - `advance_in_progress`: another request is already advancing the story.
    """

    conflict: Literal["advance_pending", "nothing_to_advance", "advance_in_progress"]
    detail: str


class TutorResponse(BaseModel):
    """Response returned by the Tutor AgentCore runtime."""

    message: str
    message_en: Any
    hints: list[TutorHint]
    current_story_state: int
    total_story_states: int
    story_complete: bool
    response_review: TutorResponseReview | None = None
