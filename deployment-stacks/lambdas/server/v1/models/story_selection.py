"""Models for selecting stories from the daily story calendar."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


StoryProgressStatus = Literal["active", "complete", "inactive"]


class StorySelection(BaseModel):
    """A story and the authenticated user's progress for that story."""

    model_config = ConfigDict(extra="forbid")

    id: str
    created_at: str
    scenario: str
    title: str
    total_story_states: int
    story_object_path: str
    status: StoryProgressStatus
    current_story_state: int | None = None
