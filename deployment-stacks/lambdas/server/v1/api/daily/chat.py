"""
API endpoints for the daily messaging sessions with the Tutor Agent.
"""

from fastapi import APIRouter, Depends, HTTPException, Query

from config.auth import get_cognito_sub
from exceptions import (
    AgentInvocationError,
    ClarificationError,
    ConversationHistoryError,
    NarrationNotFoundError,
    NarrationStoreError,
    NothingToClarifyError,
    SceneNotFoundError,
    SessionNotFoundError,
    SessionRegistryError,
    StoryNotFoundError,
    TurnConflictError,
    XpStoreError,
)
from v1.models.agent_comms import (
    AdvanceDailyRequest,
    ClarifyDailyRequest,
    ContinueDailyRequest,
    DailyClarificationResponse,
    DailyHistoryResponse,
    DailyNarrationResponse,
    DailyReviewResponse,
    DailyTutorResponse,
    InitializeDailyRequest,
    ReadAloudDailyRequest,
)
from v1.models.xp import ReadingAward
from v1.service.agent_communication import (
    AgentCommunicationService,
    DailySessionResult,
    agent_communication_service,
)
from v1.service.conversation_history import utc_now
from v1.service.narration.service import NarrationService, narration_service
from v1.service.read_aloud import ReadAloudService, read_aloud_service
from v1.service.story_audio import replay_until

chat_router = APIRouter(prefix="/daily/chat", tags=["daily"])


def _turn_conflict(error: TurnConflictError) -> HTTPException:
    """Return a 409 whose `conflict` code tells the client how to recover."""
    return HTTPException(
        status_code=409,
        detail={"conflict": error.conflict, "message": error.detail},
    )


@chat_router.post("/initialize")
async def initialize_daily(
    request: InitializeDailyRequest,
    user_sub: str = Depends(get_cognito_sub),
    service: AgentCommunicationService = Depends(agent_communication_service),
    narration: NarrationService = Depends(narration_service),
) -> DailyTutorResponse:
    """Create and initialize a daily Tutor session.

    Starts making the opening scene's audio in the background.
    """
    try:
        result = service.initialize_daily(
            story_date=request.date,
            user_sub=user_sub,
        )
    except StoryNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except SessionRegistryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except AgentInvocationError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    return _tutor_response(result, user_sub, narration)


def _tutor_response(
    result: DailySessionResult, user_sub: str, narration: NarrationService
) -> DailyTutorResponse:
    """Start the new scene's narration and return the Tutor's response."""
    narration.prefetch(
        user_sub=user_sub,
        session_id=result.session_id,
        message_id=result.message_id,
        tutor_response=result.tutor_response,
    )
    return DailyTutorResponse.model_validate(
        {
            **result.tutor_response,
            "session_id": result.session_id,
            "message_id": result.message_id,
            "xp": result.xp,
            "replay_until": result.replay_until,
        }
    )


@chat_router.post("/continue")
async def continue_daily(
    request: ContinueDailyRequest,
    user_sub: str = Depends(get_cognito_sub),
    service: AgentCommunicationService = Depends(agent_communication_service),
) -> DailyReviewResponse:
    """Review the learner's message in a daily Tutor session owned by the caller.

    Returns only the review. Call `/advance` next to continue the story.
    Returns 409 if the previous message has not been advanced yet.
    """
    try:
        result = service.continue_daily(
            user_sub=user_sub,
            session_id=request.session_id,
            message=request.message,
        )
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except SessionRegistryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except TurnConflictError as error:
        raise _turn_conflict(error) from error
    except AgentInvocationError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    return DailyReviewResponse.model_validate(
        {
            **result.review_response,
            "session_id": result.session_id,
            "message_id": result.message_id,
        }
    )


@chat_router.post("/advance")
async def advance_daily(
    request: AdvanceDailyRequest,
    user_sub: str = Depends(get_cognito_sub),
    service: AgentCommunicationService = Depends(agent_communication_service),
    narration: NarrationService = Depends(narration_service),
) -> DailyTutorResponse:
    """Continue the story after the learner's reviewed message.

    Starts making the new scene's audio in the background. Returns 409 if
    there is no reviewed message waiting to be advanced.
    """
    try:
        result = service.advance_daily(
            user_sub=user_sub,
            session_id=request.session_id,
        )
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except SessionRegistryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except TurnConflictError as error:
        raise _turn_conflict(error) from error
    except AgentInvocationError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    return _tutor_response(result, user_sub, narration)


@chat_router.post("/clarify")
async def clarify_daily(
    request: ClarifyDailyRequest,
    user_sub: str = Depends(get_cognito_sub),
    service: AgentCommunicationService = Depends(agent_communication_service),
) -> DailyClarificationResponse:
    """Answer a question about the feedback on one reviewed learner message.

    `message_id` is the ID returned by `/continue` (and listed by `/history`).
    Returns 409 if that message has no stored review.
    """
    try:
        answer = service.clarify_daily(
            user_sub=user_sub,
            session_id=request.session_id,
            message_id=request.message_id,
            question=request.question,
        )
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except NothingToClarifyError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (SessionRegistryError, ConversationHistoryError) as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ClarificationError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    return DailyClarificationResponse(session_id=request.session_id, answer=answer)


@chat_router.post("/read-aloud")
async def read_aloud_daily(
    request: ReadAloudDailyRequest,
    user_sub: str = Depends(get_cognito_sub),
    service: ReadAloudService = Depends(read_aloud_service),
) -> ReadingAward:
    """Award XP for a scene the learner has read aloud to its end.

    `message_id` is the scene's ID, as for `/audio`. Reading the same scene again
    earns only what it adds to the best earlier reading. Works for completed
    stories too, and is safe to repeat.
    """
    try:
        return service.record(
            user_sub=user_sub,
            session_id=request.session_id,
            message_id=request.message_id,
            words_read=request.words_read,
        )
    except (SessionNotFoundError, SceneNotFoundError) as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except (SessionRegistryError, ConversationHistoryError, XpStoreError) as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@chat_router.get("/history")
async def get_daily_history(
    session_id: str = Query(min_length=1),
    user_sub: str = Depends(get_cognito_sub),
    service: AgentCommunicationService = Depends(agent_communication_service),
) -> DailyHistoryResponse:
    """Rebuild the conversation of a daily Tutor session owned by the caller."""
    try:
        messages = service.get_daily_history(
            user_sub=user_sub,
            session_id=session_id,
        )
    except SessionNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ConversationHistoryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error

    return DailyHistoryResponse.model_validate(
        {
            "session_id": session_id,
            "messages": messages,
            "replay_until": replay_until(messages, utc_now()),
        }
    )


@chat_router.get("/audio")
async def get_daily_audio(
    session_id: str = Query(min_length=1),
    message_id: str = Query(min_length=1),
    user_sub: str = Depends(get_cognito_sub),
    narration: NarrationService = Depends(narration_service),
) -> DailyNarrationResponse:
    """Return the audio of one message in a daily session owned by the caller.

    `message_id` is the ID returned by `/initialize`, `/continue` and `/advance`
    (and listed by `/history`). The audio is made in the background, so the
    answer may be `pending`: ask again in a couple of seconds. Works for completed
    stories too.

    A learner's message is read corrected. Its audio is made the first time it is
    asked for, and only within a week of starting the story; after that the answer
    is 404.
    """
    try:
        result = narration.status(
            user_sub=user_sub,
            session_id=session_id,
            message_id=message_id,
        )
    except NarrationNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except NarrationStoreError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error

    return DailyNarrationResponse(
        session_id=session_id,
        message_id=message_id,
        status=result.status,
        audio_url=result.audio_url,
        expires_at=result.expires_at,
    )
