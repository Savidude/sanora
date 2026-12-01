"""Tests that model clients are built once and reused across turns."""

from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from tutor.models import Review, StateEvaluatorOutput, Translation
from tutor.nodes import language, state_evaluator as state_evaluator_module

STORY_STATES = {
    1: {"event": "A man hands you a letter.", "user_action": "Open the letter"},
    2: {"event": "The letter names a woman.", "user_action": "Find the woman"},
}


def _state() -> dict:
    return {
        "messages": [AIMessage(content="..."), HumanMessage(content="...")],
        "messages_english": [AIMessage(content="..."), HumanMessage(content="...")],
        "scenario": "A quiet train station at night.",
        "story_states": STORY_STATES,
        "current_story_state": 1,
        "story_complete": False,
        "ending": "",
    }


def test_state_evaluator_builds_bedrock_client_once_across_turns():
    llm = MagicMock()
    llm.with_structured_output.return_value = llm
    llm.with_retry.return_value = llm
    llm.invoke.return_value = StateEvaluatorOutput(user_decision_match=False)

    with patch.object(
        state_evaluator_module, "ChatBedrockConverse", return_value=llm
    ) as client_class:
        state_evaluator_module.state_evaluator(_state())
        state_evaluator_module.state_evaluator(_state())

    assert client_class.call_count == 1
    assert llm.invoke.call_count == 2


def test_gemini_client_is_built_once_per_schema(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    with patch.object(language, "ChatGoogleGenerativeAI") as client_class:
        reviewer_llm = language._structured_llm(Review, "medium")
        assert language._structured_llm(Review, "medium") is reviewer_llm
        language._structured_llm(Translation, "low")

    assert client_class.call_count == 2
    levels = [call.kwargs["thinking_level"] for call in client_class.call_args_list]
    assert levels == ["medium", "low"]


def test_missing_gemini_key_is_not_cached(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        language._structured_llm(Review, "medium")

    # Once the key is loaded (as the AgentCore entrypoint does after import),
    # the next call succeeds instead of replaying the cached failure.
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    with patch.object(language, "ChatGoogleGenerativeAI"):
        assert language._structured_llm(Review, "medium") is not None


def test_reviewer_input_has_glosses_stripped():
    state = {
        "messages": [
            AIMessage(
                content="Laatikon[[of the box]] sisällä[[inside]], sinä[[you]] "
                "löydät[[find]] kirjekuoren[[envelope]] (envelope). "
                "Luetko[[Do you read]] kirjeen[[letter]]?"
            ),
            HumanMessage(content="Luen kirjeen."),
        ]
    }

    ai_message, human_message = language._get_latest_turn_messages(state)

    assert ai_message.content == (
        "Laatikon sisällä, sinä löydät kirjekuoren. Luetko kirjeen?"
    )
    assert human_message.content == "Luen kirjeen."
