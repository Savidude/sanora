from fastapi import APIRouter, Depends, HTTPException

from config.auth import get_cognito_sub
from exceptions import StorySelectionError
from v1.models.story_selection import StorySelection
from v1.service.story_selection import (
    StorySelectionService,
    story_selection_service,
)

selection_router = APIRouter(prefix="/daily/select", tags=["daily"])


@selection_router.get("/calendar/{month}")
async def select_daily_story(
    month: str,
    user_sub: str = Depends(get_cognito_sub),
    service: StorySelectionService = Depends(story_selection_service),
) -> list[StorySelection]:
    """Return the stories in a month and the caller's progress for each."""
    try:
        stories = service.get_stories_for_month(
            month=month,
            user_sub=user_sub,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except StorySelectionError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error

    return stories
