"""Models for selecting stories from the daily story calendar."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


StoryProgressStatus = Literal["active", "complete", "inactive"]


class StoryGrammarConcept(BaseModel):
    """A grammar concept evaluated for a story."""

    model_config = ConfigDict(extra="forbid")

    grammar_concept_code: str
    identified: bool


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
    # The caller's session for this story, so the app can load its history and resume it.
    session_id: str | None = None
    grammar_concepts: list[StoryGrammarConcept] = Field(default_factory=list)
