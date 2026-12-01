"""Tests for what the state evaluator sends to its model."""

from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from tutor.models import StateEvaluatorOutput
from tutor.nodes import state_evaluator as state_evaluator_module

STORY_STATES = {
    1: {"event": "A man hands you a letter.", "user_action": "Open the letter"},
    2: {"event": "The letter names a woman.", "user_action": "Find the woman"},
}
FINNISH_QUESTION = "Mies[[man]] antaa[[gives]] kirjeen[[a letter]]. Avaatko[[do you open]] sen[[it]]?"
FINNISH_REPLY = "Kyllä, avaan sen."
EARLIER_QUESTION = "You wait at a quiet station. Do you sit on the bench?"
EARLIER_REPLY = "I sit on the bench."
ENGLISH_QUESTION = "A man gives you a letter. Do you open it?"
ENGLISH_REPLY = "Yes, I open it."


def _state(**overrides) -> dict:
    state = {
        "messages": [AIMessage(content=FINNISH_QUESTION), HumanMessage(content=FINNISH_REPLY)],
        "messages_english": [
            AIMessage(content=EARLIER_QUESTION),
            HumanMessage(content=EARLIER_REPLY),
            AIMessage(content=ENGLISH_QUESTION),
            HumanMessage(content=ENGLISH_REPLY),
        ],
        "scenario": "A quiet train station at night.",
        "story_states": STORY_STATES,
        "current_story_state": 1,
        "story_complete": False,
        "ending": "",
    }
    state.update(overrides)
    return state


def _sent_messages(state: dict) -> list:
    llm = MagicMock()
    llm.with_structured_output.return_value = llm
    llm.with_retry.return_value = llm
    llm.invoke.return_value = StateEvaluatorOutput(user_decision_match=True)

    with patch.object(state_evaluator_module, "ChatBedrockConverse", return_value=llm):
        state_evaluator_module.state_evaluator(state)

    return llm.invoke.call_args.args[0]


def test_judges_only_the_latest_english_exchange():
    conversation = [
        message for message in _sent_messages(_state()) if not isinstance(message, SystemMessage)
    ]

    assert [message.content for message in conversation[1:]] == [
        ENGLISH_QUESTION,
        ENGLISH_REPLY,
    ]


def test_conversation_starts_with_a_user_message():
    """Bedrock Converse rejects a conversation that starts with the narrator."""
    conversation = [
        message for message in _sent_messages(_state()) if not isinstance(message, SystemMessage)
    ]

    assert isinstance(conversation[0], HumanMessage)
    assert [type(message) for message in conversation] == [
        HumanMessage,
        AIMessage,
        HumanMessage,
    ]


def test_sends_only_event_and_user_action_of_current_state():
    legacy_states = {
        1: {
            "event": "A man hands you a letter.",
            "protagonist_decision": "Arthur decides to open the letter.",
        },
        2: STORY_STATES[2],
    }

    system_text = "\n".join(
        message.content
        for message in _sent_messages(_state(story_states=legacy_states))
        if isinstance(message, SystemMessage)
    )

    assert "CURRENT STORY STATE" in system_text
    assert '"user_action": "Arthur decides to open the letter."' in system_text
    assert "protagonist_decision" not in system_text


def test_requires_an_english_user_message():
    with pytest.raises(ValueError, match="latest English user message"):
        _sent_messages(_state(messages_english=[AIMessage(content=ENGLISH_QUESTION)]))
