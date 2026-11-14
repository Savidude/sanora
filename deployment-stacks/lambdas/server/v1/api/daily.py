from fastapi import APIRouter, Depends
from sanora_contracts import TutorResponse

from v1.models.agent_comms import InitializeDailyRequest
from v1.service.agent_communication import (
    AgentCommunicationService,
    agent_communication_service,
)

daily_router = APIRouter(prefix="/daily", tags=["daily"])


@daily_router.post("/initialize")
async def initialize_daily(
    request: InitializeDailyRequest,
    service: AgentCommunicationService = Depends(agent_communication_service),
) -> TutorResponse | None:
    """Initialize a daily report"""
    story = service.get_daily_story(request)
    if story is None:
        return

    story_data = service.get_story_data(story)

    return TutorResponse.model_validate(
        service.invoke_tutor_agent(story_data, request.session_id)
    )
