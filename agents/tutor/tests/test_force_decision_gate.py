"""Tests for the rule-based force-decision gate."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from tutor.nodes.force_decision_gate import (
    DEFAULT_NUDGES_BEFORE_FORCE,
    force_decision_gate,
)

ENDING = "You give her the letter. She smiles, and you are finally free."
STORY_STATES = {
    1: {"event": "A man hands you a letter.", "user_action": "Open the letter"},
    2: {"event": "The letter names a woman.", "user_action": "Find the woman"},
}


@pytest.fixture(autouse=True)
def _default_threshold(monkeypatch):
    monkeypatch.delenv("TUTOR_NUDGES_BEFORE_FORCE", raising=False)


def _state(**overrides) -> dict:
    state = {
        "messages": [AIMessage(content="..."), HumanMessage(content="...")],
        "messages_english": [],
        "scenario": "A quiet train station at night.",
        "story_states": STORY_STATES,
        "current_story_state": 1,
        "story_complete": False,
        "ending": ENDING,
        "fallback_attempts": 0,
    }
    state.update(overrides)
    return state


@pytest.mark.parametrize("attempts", range(DEFAULT_NUDGES_BEFORE_FORCE))
def test_nudges_until_threshold_is_reached(attempts):
    command = force_decision_gate(_state(fallback_attempts=attempts))

    assert command.goto == "fallback_facilitator"
    assert command.update["current_story_state"] == 1
    assert command.update["fallback_context"].mode == "nudge"
    assert command.update["fallback_attempts"] == attempts + 1


def test_forces_current_action_once_threshold_is_reached():
    command = force_decision_gate(
        _state(fallback_attempts=DEFAULT_NUDGES_BEFORE_FORCE)
    )

    assert command.goto == "fallback_facilitator"
    assert command.update["current_story_state"] == 2
    assert command.update["fallback_context"].mode == "forced"
    assert command.update["fallback_context"].forced_action == "Open the letter"
    assert command.update["fallback_attempts"] == 0


def test_threshold_is_configurable(monkeypatch):
    monkeypatch.setenv("TUTOR_NUDGES_BEFORE_FORCE", "1")

    command = force_decision_gate(_state(fallback_attempts=1))

    assert command.update["fallback_context"].mode == "forced"


def test_threshold_below_one_is_rejected(monkeypatch):
    monkeypatch.setenv("TUTOR_NUDGES_BEFORE_FORCE", "0")

    with pytest.raises(ValueError, match="at least 1"):
        force_decision_gate(_state())


def test_forcing_final_state_completes_story_with_ending():
    command = force_decision_gate(
        _state(current_story_state=2, fallback_attempts=DEFAULT_NUDGES_BEFORE_FORCE)
    )

    assert command.goto == "story_ending"
    assert command.update["current_story_state"] == 3
    assert command.update["story_complete"] is True
    assert command.update["fallback_context"] is None
    assert command.update["fallback_attempts"] == 0


def test_final_state_without_ending_keeps_nudging():
    """Stories designed before endings existed have nothing to show after the end."""
    command = force_decision_gate(
        _state(
            current_story_state=2,
            ending="",
            fallback_attempts=DEFAULT_NUDGES_BEFORE_FORCE,
        )
    )

    assert command.goto == "fallback_facilitator"
    assert command.update["current_story_state"] == 2
    assert command.update["fallback_context"].mode == "nudge"
