"""Contracts for the Tutor agent response."""

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class TutorHint(BaseModel):
    """A vocabulary hint included with a Tutor response."""

    finnish: str
    english: str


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
    """Details explaining the mistakes in a learner response."""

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
    """Review of the learner's latest Finnish response.

    `error_details` is None when the response is correct. `corrected_message` is
    the whole response in correct Finnish, while `error_details` only corrects
    the sentences with mistakes. Reviews stored before it existed lack it.
    """

    translation_en: str | None = None
    feedback: str = Field(min_length=1)
    error_details: TutorErrorDetails | None = None
    corrected_message: str | None = None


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


class TutorAnnotation(BaseModel):
    """The English for one Finnish word or short phrase of a Tutor message.

    `start` and `end` index into `TutorResponse.message` (`end` is exclusive).
    `english` is the word's meaning in this message. `kind` says how it is
    shown: a `gloss` when the learner taps the word, `help` (for words that
    are hard for a beginner) under the word straight away.
    """

    start: int = Field(ge=0)
    end: int
    english: str = Field(min_length=1)
    kind: Literal["gloss", "help"]

    @model_validator(mode="after")
    def validate_range(self):
        """Require a non-empty range."""
        if self.end <= self.start:
            raise ValueError("annotation end must be after its start")
        return self


class MessageScore(BaseModel):
    """What the learner's points for one reviewed message are based on.

    Attributes:
        severity: How serious the mistakes in the message are, from 0 (correct),
            then 1 (a slip) to 5 (meaning lost). ``None`` if scoring failed.
        is_related: Whether the message responds to the story. ``None`` if judging
            it failed.
    """

    severity: int | None = Field(ge=0, le=5)
    is_related: bool | None


class TutorResponse(BaseModel):
    """Response returned by the Tutor AgentCore runtime.

    `message_score` is for the learner message this responds to, and is None when
    there is no such message. It is for the server only.
    """

    message: str
    message_en: Any
    hints: list[TutorHint]
    current_story_state: int
    total_story_states: int
    story_complete: bool
    response_review: TutorResponseReview | None = None
    annotations: list[TutorAnnotation] | None = None
    message_score: MessageScore | None = None

    @model_validator(mode="after")
    def validate_annotations(self):
        """Require annotations to be ordered, separate and inside the message."""
        previous_end = 0
        for annotation in self.annotations or []:
            if annotation.start < previous_end:
                raise ValueError("annotations must be ordered and must not overlap")
            if annotation.end > len(self.message):
                raise ValueError("annotation ends past the end of the message")
            previous_end = annotation.end
        return self
