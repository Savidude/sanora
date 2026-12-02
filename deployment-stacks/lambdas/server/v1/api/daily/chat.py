"""
API endpoints for the daily messaging sessions with the Tutor Agent.
"""

from fastapi import APIRouter, Depends, HTTPException, Query

from config.auth import get_cognito_sub
from exceptions import (
    AgentInvocationError,
    ClarificationError,
    ConversationHistoryError,
    NothingToClarifyError,
    SessionNotFoundError,
    SessionRegistryError,
    StoryNotFoundError,
    TurnConflictError,
)
from v1.models.agent_comms import (
    AdvanceDailyRequest,
    ClarifyDailyRequest,
    ContinueDailyRequest,
    DailyClarificationResponse,
    DailyHistoryResponse,
    DailyReviewResponse,
    DailyTutorResponse,
    InitializeDailyRequest,
)
from v1.service.agent_communication import (
    AgentCommunicationService,
    agent_communication_service,
)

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
) -> DailyTutorResponse:
    """Create and initialize a daily Tutor session."""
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

    return DailyTutorResponse.model_validate(
        {
            **result.tutor_response,
            "session_id": result.session_id,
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
) -> DailyTutorResponse:
    """Continue the story after the learner's reviewed message.

    Returns 409 if there is no reviewed message waiting to be advanced.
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

    return DailyTutorResponse.model_validate(
        {
            **result.tutor_response,
            "session_id": result.session_id,
        }
    )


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
        {"session_id": session_id, "messages": messages}
    )
