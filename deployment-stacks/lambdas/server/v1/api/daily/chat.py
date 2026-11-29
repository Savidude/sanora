"""
API endpoints for the daily messaging sessions with the Tutor Agent.
"""

from fastapi import APIRouter, Depends, HTTPException, Query

from config.auth import get_cognito_sub
from exceptions import (
    AgentInvocationError,
    ConversationHistoryError,
    SessionNotFoundError,
    SessionRegistryError,
    StoryNotFoundError,
)
from v1.models.agent_comms import (
    ContinueDailyRequest,
    DailyHistoryResponse,
    DailyTutorResponse,
    InitializeDailyRequest,
)
from v1.service.agent_communication import (
    AgentCommunicationService,
    agent_communication_service,
)

chat_router = APIRouter(prefix="/daily/chat", tags=["daily"])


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
) -> DailyTutorResponse:
    """Continue an active daily Tutor session owned by the caller."""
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
    except AgentInvocationError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    return DailyTutorResponse.model_validate(
        {
            **result.tutor_response,
            "session_id": result.session_id,
        }
    )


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
