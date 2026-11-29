"""Communication models for request-response based communication with agentic systems."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from sanora_contracts import TutorResponse, TutorResponseReview, TutorReviewResponse


class InitializeDailyRequest(BaseModel):
    """Required data for initializing a daily story"""

    model_config = ConfigDict(extra="forbid")

    date: date


class ContinueDailyRequest(BaseModel):
    """Required data for continuing an authenticated daily session."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    message: str = Field(min_length=1)


class AdvanceDailyRequest(BaseModel):
    """Required data for advancing the story after a reviewed message."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)


class DailyReviewResponse(TutorReviewResponse):
    """Review of the learner's message, returned before the story continues."""

    session_id: str


class DailyTutorResponse(TutorResponse):
    """Tutor response annotated with the public daily-session identifier."""

    session_id: str
    response_review: TutorResponseReview | None = None


class UserHistoryMessage(BaseModel):
    """A message the learner sent to the Tutor."""

    role: Literal["user"]
    created_at: datetime
    message: str


class TutorHistoryMessage(BaseModel):
    """A response the Tutor returned to the learner."""

    role: Literal["tutor"]
    created_at: datetime
    tutor_response: TutorResponse


HistoryMessage = Annotated[
    UserHistoryMessage | TutorHistoryMessage,
    Field(discriminator="role"),
]


class DailyHistoryResponse(BaseModel):
    """The ordered conversation history of a daily Tutor session."""

    session_id: str
    messages: list[HistoryMessage]
