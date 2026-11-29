"""Tests for presenting the story's ending once the final story state is completed."""

from unittest.mock import MagicMock, patch

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END

from tutor.models import StateEvaluatorOutput
from tutor.nodes import state_evaluator as state_evaluator_module
from tutor.nodes.language import _get_hint_context
from tutor.nodes.orchestration import story_ending

ENDING = "You give her the letter. She smiles, and you are finally free."
STORY_STATES = {
    1: {"event": "A man hands you a letter.", "user_action": "Open the letter"},
    2: {"event": "The letter names a woman.", "user_action": "Find the woman"},
}


def _state(**overrides) -> dict:
    state = {
        "messages": [AIMessage(content="..."), HumanMessage(content="...")],
        "messages_english": [AIMessage(content="..."), HumanMessage(content="...")],
        "scenario": "A quiet train station at night.",
        "story_states": STORY_STATES,
        "current_story_state": 2,
        "story_complete": False,
        "ending": ENDING,
    }
    state.update(overrides)
    return state


def _evaluate(state: dict, matched: bool):
    llm = MagicMock()
    llm.with_structured_output.return_value = llm
    llm.with_retry.return_value = llm
    llm.invoke.return_value = StateEvaluatorOutput(user_decision_match=matched)
    with patch.object(state_evaluator_module, "ChatBedrockConverse", return_value=llm):
        return state_evaluator_module.state_evaluator(state)


def test_completing_final_state_routes_to_story_ending():
    command = _evaluate(_state(), matched=True)

    assert command.goto == "story_ending"
    assert command.update["story_complete"] is True


def test_completing_final_state_without_ending_ends_as_before():
    """Stories designed before endings existed keep the previous behaviour."""
    command = _evaluate(_state(ending=""), matched=True)

    assert command.goto == END
    assert command.update["story_complete"] is True


def test_completing_intermediate_state_continues_with_facilitator():
    command = _evaluate(_state(current_story_state=1), matched=True)

    assert command.goto == "facilitator"


def test_story_ending_presents_ending_as_english_message():
    result = story_ending(_state(story_complete=True))

    assert result["messages_english"] == [AIMessage(content=ENDING)]


def test_hint_context_uses_ending_once_story_is_complete():
    context = _get_hint_context(_state(story_complete=True, current_story_state=3))

    assert "The story is complete" in context
    assert "user_action" in context  # tells the translator there is none


def test_hint_context_uses_current_state_while_story_in_progress():
    context = _get_hint_context(_state(current_story_state=2))

    assert "Find the woman" in context
