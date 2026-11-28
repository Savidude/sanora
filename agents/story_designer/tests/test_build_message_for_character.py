"""Unit tests for build_messages_for_character function in characters.py."""

import pytest

from characters import build_messages_for_character
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

NARRATOR_NAME = "Narrator"
PROTAGONIST_NAME = "Protagonist"
NARRATOR_SYSTEM_PROMPT = "Test Narrator system prompt."
PROTAGONIST_SYSTEM_PROMPT = "Test Protagonist system prompt."


@pytest.fixture
def opening_scene_only() -> list[str]:
    """Fixture for story lines with only the opening scene and no previous messages
    from the Narrator."""
    return ["Test opening scene."]


def test_build_messages_for_character_with_opening_scene_only(opening_scene_only):
    """Test that the system prompt and the opening scene are added as system messages when
    there are no previous messages."""
    messages = build_messages_for_character(
        story_lines=opening_scene_only,
        speaker_name=NARRATOR_NAME,
        other_name=PROTAGONIST_NAME,
        system_prompt=NARRATOR_SYSTEM_PROMPT,
    )

    assert len(messages) == 2
    assert isinstance(messages[0], SystemMessage)
    assert messages[0].content == NARRATOR_SYSTEM_PROMPT
    assert isinstance(messages[1], SystemMessage)
    assert messages[1].content == opening_scene_only[0]


@pytest.fixture
def one_narrator_message() -> list[str]:
    """Fixture for story lines with the opening scene and one previous message
    from the Narrator."""
    return [
        "Test opening scene.",
        f"{NARRATOR_NAME}: The protagonist walks into a room.",
    ]


def test_build_messages_for_character_with_one_narrator_message(one_narrator_message):
    """Test that, for the Protagonist's turn, the Narrator's message is a human message."""
    messages = build_messages_for_character(
        story_lines=one_narrator_message,
        speaker_name=PROTAGONIST_NAME,
        other_name=NARRATOR_NAME,
        system_prompt=PROTAGONIST_SYSTEM_PROMPT,
    )

    assert len(messages) == 3
    assert isinstance(messages[0], SystemMessage)
    assert messages[0].content == PROTAGONIST_SYSTEM_PROMPT
    assert isinstance(messages[1], SystemMessage)
    assert messages[1].content == one_narrator_message[0]
    assert isinstance(messages[2], HumanMessage)
    assert (
        messages[2].content
        == one_narrator_message[1][len(f"{NARRATOR_NAME}:") :].strip()
    )


@pytest.fixture
def one_protagonist_message() -> list[str]:
    """Fixture for story lines with the opening scene, one previous message from the
    Narrator, and one previous message from the Protagonist."""
    return [
        "Test opening scene.",
        f"{NARRATOR_NAME}: The protagonist walks into a room.",
        f"{PROTAGONIST_NAME}: Wow. What a lovely room. I sure hope I don't get stabbed.",
    ]


def test_build_messages_for_character_with_one_protagonist_message(
    one_protagonist_message,
):
    """Test that, for the Narrator's turn, its own previous message is an AI message and
    the Protagonist's message is a human message."""
    messages = build_messages_for_character(
        story_lines=one_protagonist_message,
        speaker_name=NARRATOR_NAME,
        other_name=PROTAGONIST_NAME,
        system_prompt=NARRATOR_SYSTEM_PROMPT,
    )

    assert len(messages) == 4
    assert isinstance(messages[0], SystemMessage)
    assert messages[0].content == NARRATOR_SYSTEM_PROMPT
    assert isinstance(messages[1], SystemMessage)
    assert messages[1].content == one_protagonist_message[0]
    assert isinstance(messages[2], AIMessage)
    assert (
        messages[2].content
        == one_protagonist_message[1][len(f"{NARRATOR_NAME}:") :].strip()
    )
    assert isinstance(messages[3], HumanMessage)
    assert (
        messages[3].content
        == one_protagonist_message[2][len(f"{PROTAGONIST_NAME}:") :].strip()
    )


def test_turn_note_is_appended_as_last_human_message(one_protagonist_message):
    """Test that a turn note is added after the latest line as a human message, and that the
    system prompt is left unchanged."""
    messages = build_messages_for_character(
        story_lines=one_protagonist_message,
        speaker_name=NARRATOR_NAME,
        other_name=PROTAGONIST_NAME,
        system_prompt=NARRATOR_SYSTEM_PROMPT,
        turn_note="The story ends in 2 turns.",
    )

    assert len(messages) == 5
    assert messages[0].content == NARRATOR_SYSTEM_PROMPT
    assert isinstance(messages[-1], HumanMessage)
    assert messages[-1].content == "[Story direction: The story ends in 2 turns.]"
    assert not any(
        "Story direction" in m.content
        for m in messages
        if isinstance(m, SystemMessage)
    )


def test_no_turn_note_by_default(one_protagonist_message):
    """Test that no story direction is added when no turn note is given."""
    messages = build_messages_for_character(
        story_lines=one_protagonist_message,
        speaker_name=NARRATOR_NAME,
        other_name=PROTAGONIST_NAME,
        system_prompt=NARRATOR_SYSTEM_PROMPT,
    )

    assert not any("Story direction" in m.content for m in messages)
