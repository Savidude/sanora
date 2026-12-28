"""Communication models for request-response based communication with agentic systems."""

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema
from sanora_contracts import TutorResponse, TutorResponseReview, TutorReviewResponse

from v1.models.xp import XpAward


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


class ClarifyDailyRequest(BaseModel):
    """Required data for asking about the feedback on one reviewed message."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    message_id: str = Field(min_length=1)
    question: str = Field(min_length=1, max_length=2000)


class ReadAloudDailyRequest(BaseModel):
    """A scene the learner has read aloud to its end."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    message_id: str = Field(min_length=1)
    # The words recognised, without those skipped. Limited to the scene's length.
    words_read: int = Field(ge=0)


class DailyClarificationResponse(BaseModel):
    """The Tutor's answer to a question about its feedback."""

    session_id: str
    answer: str


class DailyReviewResponse(TutorReviewResponse):
    """Review of the learner's message, returned before the story continues."""

    session_id: str
    message_id: str | None = None


class PublicTutorResponse(TutorResponse):
    """Tutor response as the client sees it, without the server-only fields."""

    # `Any`, because the API docs would still list the `MessageScore` type.
    message_score: SkipJsonSchema[Any] = Field(default=None, exclude=True)


class DailyTutorResponse(PublicTutorResponse):
    """Tutor response annotated with the public daily-session identifier."""

    session_id: str
    response_review: TutorResponseReview | None = None
    # Identifies the message for `/audio`; None if it could not be stored.
    message_id: str | None = None
    # For the learner message this responds to; None if there was none, or if
    # awarding XP failed.
    xp: XpAward | None = None
    # Set on the last message: until when the story can be listened to. None
    # while the story goes on, or if it cannot be listened to.
    replay_until: datetime | None = None


class DailyNarrationResponse(BaseModel):
    """Where the audio of one message stands.

    `ready` comes with a temporary link to the MP3, `pending` means it is
    still being made (ask again shortly), and `unavailable` means it could
    not be made.
    """

    session_id: str
    message_id: str
    status: Literal["ready", "pending", "unavailable"]
    audio_url: str | None = None
    expires_at: datetime | None = None


class UserHistoryMessage(BaseModel):
    """A message the learner sent to the Tutor."""

    role: Literal["user"]
    created_at: datetime
    message_id: str | None = None
    message: str


class TutorHistoryMessage(BaseModel):
    """A response the Tutor returned to the learner."""

    role: Literal["tutor"]
    created_at: datetime
    # Missing on messages stored before narration existed.
    message_id: str | None = None
    tutor_response: PublicTutorResponse
    # What the learner message before this one earned. Missing on the opening
    # message and on messages stored before XP existed.
    xp_earned: int | None = None
    # What reading this message aloud has earned; None if it has earned nothing.
    reading_xp: int | None = None


HistoryMessage = Annotated[
    UserHistoryMessage | TutorHistoryMessage,
    Field(discriminator="role"),
]


class DailyHistoryResponse(BaseModel):
    """The ordered conversation history of a daily Tutor session."""

    session_id: str
    messages: list[HistoryMessage]
    # Until when the story can be listened to. None if it is not complete, was
    # started too long ago, or has a message that cannot be read aloud.
    replay_until: datetime | None = None
