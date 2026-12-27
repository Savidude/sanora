"""Dataclasses for keeping track of the tutor state agent."""

import json
from pathlib import Path
from typing import Annotated

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages
from sanora_contracts import MessageScore
from typing_extensions import TypedDict

from .models import (
    Annotation,
    FallbackContext,
    NudgeDraft,
    Review,
    State,
    Translation,
)

_STORY_STATES_PATH = Path(__file__).with_name("story_states.json")


StoryStateValue = State | dict[str, str]


def story_state_to_dict(story_state: StoryStateValue) -> dict[str, str]:
    """Return a story state as a normalized dictionary."""
    if isinstance(story_state, State):
        data = story_state.model_dump()
    else:
        data = dict(story_state)

    # Support story-state files created before the field was renamed.
    if "user_action" not in data and "protagonist_decision" in data:
        data["user_action"] = data["protagonist_decision"]

    return data


def load_story_states() -> dict[int, dict[str, str]]:
    """Return the turn summaries from story_states.json as story_states."""
    with _STORY_STATES_PATH.open(encoding="utf-8") as story_states_file:
        data = json.load(story_states_file)
    return {int(turn): state for turn, state in data["story_states"].items()}


def _assign_once(
    existing: dict[int | str, StoryStateValue] | None,
    update: dict[int | str, StoryStateValue] | None,
) -> dict[int, StoryStateValue]:
    """Keep the first story_states assignment and normalize JSON keys."""
    story_states = existing or update or {}
    return {int(turn): state for turn, state in story_states.items()}


class TutorState(TypedDict):
    """State of the tutor agent.

    Passed between the nodes of the tutor graph. Fields annotated with a reducer
    (``messages``, ``messages_english``, ``story_states``) are merged by that
    reducer rather than overwritten outright.

    Attributes:
        messages: The conversation in the target language. Appended to with
            ``add_messages``.
        messages_english: The English counterpart of ``messages``. Appended to
            with ``add_messages``.
        response_review: The reviewer's assessment of the latest learner message.
        message_score: How serious the mistakes in the latest reviewed message are,
            and whether it responds to the story. ``None`` until the message is
            scored. Not returned by the API.
        translation: The translation produced for the latest message.
        annotation: The annotation produced for the latest message.
        scenario: The scenario the story is set in.
        ending: The narrator's closing text for the story. Shown once the final
            story state is completed.
        story_states: Turn summaries keyed by story-state number. Assigned once per
            session; later assignments are ignored (see ``_assign_once``).
        name_map: Maps an English name word to the name that replaced it in this
            session's story (see ``names.py``).
        current_story_state: The number of the story state the learner is in.
            Starts at 1.
        story_complete: ``True`` once the final story state has been completed.
        fallback_context: Context for the fallback path, or ``None`` when unused.
        fallback_attempts: How many fallback attempts have been made.
        nudge_draft: The draft nudge. Set only between writing a nudge and the check
            accepting it; ``None`` otherwise.
        pending_advance: ``True`` between the two steps of a learner turn. The
            reviewer has reviewed the latest message, but the story has not yet
            advanced in response to it.
    """

    messages: Annotated[list[BaseMessage], add_messages]
    messages_english: Annotated[list[BaseMessage], add_messages]
    response_review: Review
    message_score: MessageScore | None
    translation: Translation
    annotation: Annotation
    scenario: str
    ending: str
    story_states: Annotated[dict[int, StoryStateValue], _assign_once]
    name_map: dict[str, str]
    current_story_state: int = 1
    story_complete: bool = False
    fallback_context: FallbackContext | None
    fallback_attempts: int
    nudge_draft: NudgeDraft | None
    pending_advance: bool
