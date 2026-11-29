"""Helpers for selecting messages from a tutor conversation track."""

from collections.abc import Sequence

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage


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
