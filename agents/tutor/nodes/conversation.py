"""Helpers for selecting messages from a tutor conversation track."""

from collections.abc import Sequence

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from ..state import TutorState, story_state_to_dict


def latest_turn(conversation: Sequence[BaseMessage]) -> list[BaseMessage]:
    """Return the latest assistant message and the user's response to it.

    The assistant message is omitted when the user's message has none before it.
    """
    latest_user_index = next(
        (
            index
            for index in range(len(conversation) - 1, -1, -1)
            if isinstance(conversation[index], HumanMessage)
        ),
        None,
    )
    if latest_user_index is None:
        raise ValueError("The conversation has no human message")

    latest_assistant_message = next(
        (
            message
            for message in reversed(conversation[:latest_user_index])
            if isinstance(message, AIMessage)
        ),
        None,
    )

    messages: list[BaseMessage] = []
    if latest_assistant_message is not None:
        messages.append(latest_assistant_message)
    messages.append(conversation[latest_user_index])
    return messages


def latest_user_message(state: TutorState) -> HumanMessage | None:
    """Return only the latest user message from the conversation."""
    return next(
        (
            message
            for message in reversed(state.get("messages_english", []))
            if isinstance(message, HumanMessage)
        ),
        None,
    )


def story_history(
    state: TutorState, current_story_state: int
) -> list[dict[str, str]]:
    """Return trusted events and decisions from the story's previous states."""
    history = []
    for story_state_number in sorted(state["story_states"]):
        if story_state_number >= current_story_state:
            continue

        previous_story_state = story_state_to_dict(
            state["story_states"][story_state_number]
        )
        history.append(
            {
                "state": str(story_state_number),
                "event": previous_story_state["event"],
                "user_action": previous_story_state["user_action"],
            }
        )
    return history
