"""Shared Pydantic contracts for Sanora services."""

from .glosses import strip_glosses
from .narration import (
    NARRATION_CAST_SK,
    NARRATION_RETENTION,
    NARRATION_STATUS_SK_PREFIX,
    NarrationRequest,
    NarrationStatusValue,
    narration_audio_key,
    narration_expires_at,
    narration_status_sk,
    session_partition_key,
)
from .story_designer import (
    GrammarConceptProgress,
    StoryDesignerResponse,
    StoryTurnSummary,
)
from .tutor import (
    TutorAnnotation,
    TutorCorrection,
    TutorErrorDetails,
    TutorHint,
    TutorResponse,
    TutorResponseResult,
    TutorResponseReview,
    TutorReviewResponse,
    TutorTurnConflict,
)

__all__ = [
    "NARRATION_CAST_SK",
    "NARRATION_RETENTION",
    "NARRATION_STATUS_SK_PREFIX",
    "NarrationRequest",
    "NarrationStatusValue",
    "GrammarConceptProgress",
    "StoryDesignerResponse",
    "StoryTurnSummary",
    "TutorAnnotation",
    "TutorCorrection",
    "TutorErrorDetails",
    "TutorHint",
    "TutorResponse",
    "TutorResponseResult",
    "TutorResponseReview",
    "TutorReviewResponse",
    "TutorTurnConflict",
    "narration_audio_key",
    "narration_expires_at",
    "narration_status_sk",
    "session_partition_key",
    "strip_glosses",
]
