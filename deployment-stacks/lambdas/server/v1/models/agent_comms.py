"""Communication models for request-response based communication with agentic systems."""

from datetime import date

from pydantic import BaseModel, ConfigDict, Field
from sanora_contracts import TutorResponse, TutorResponseReview


class InitializeDailyRequest(BaseModel):
    """Required data for initializing a daily story"""

    model_config = ConfigDict(extra="forbid")

    date: date


class ContinueDailyRequest(BaseModel):
    """Required data for continuing an authenticated daily session."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    message: str = Field(min_length=1)


class DailyTutorResponse(TutorResponse):
    """Tutor response annotated with the public daily-session identifier."""

    session_id: str
    response_review: TutorResponseReview | None = None
