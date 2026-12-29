"""Tests for wind-down behaviour of the narrator and protagonist, and for the epilogue."""

from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from story_designer.models.progress import GrammarConceptProgress, Progress
from story_designer.nodes import epilogue as epilogue_module
from story_designer.nodes import narrator as narrator_module
from story_designer.nodes import protagonist as protagonist_module
from story_designer.nodes.epilogue import narrator_epilogue
from story_designer.nodes.narrator import (
    _build_system_prompt_for_narrator,
    _build_turn_note_for_narrator,
    narrator_fan_out,
)
from story_designer.util import get_wind_down_turn_limit
from story_designer.nodes.protagonist import (
    _build_turn_note_for_protagonist,
    _get_system_prompt_for_protagonist,
)

STORY_LINES = [
    "--- A quiet train station at night. ---",
    "Narrator: A man hands you a letter and runs. Will you open it?",
    "Protagonist: I open the letter.",
]


def _state(wind_down: bool, **overrides) -> dict:
    state = {
        "story_lines": list(STORY_LINES),
        "progress": Progress(
            grammar_concept_progress=[
                GrammarConceptProgress(grammar_concept_code="to_be_verbs")
            ],
            word_category_progress=[],
        ),
        "turn_count": 10,
        "wind_down": wind_down,
    }
    if wind_down:
        state["wind_down_start_turn"] = 10
    state.update(overrides)
    return state


def _fake_llm(text: str) -> MagicMock:
    llm = MagicMock()
    llm.invoke.return_value = AIMessage(content=text)
    return llm


@pytest.fixture(autouse=True)
def _checks_find_nothing(monkeypatch):
    """Keep the epilogue and reply checks from calling a model; they are tested separately."""
    for module in (epilogue_module, protagonist_module):
        monkeypatch.setattr(module, "find_problems", lambda *_args, **_kwargs: [])


# ============================================================================
# Narrator prompt modes
# ============================================================================


def test_narrator_prompt_builds_story_outside_wind_down():
    """Outside wind-down, the narrator is asked for complications and its focus concept."""
    prompt = _build_system_prompt_for_narrator(
        _state(wind_down=False, _grammar_targets=["to_be_verbs"])
    )

    assert "BUILDING THE STORY" in prompt
    assert "Story direction for this turn" in prompt
    assert "to_be_verbs" in prompt
    assert "ENDING THE STORY" not in prompt
    assert "<MODE_INSTRUCTIONS>" not in prompt


def test_narrator_prompt_closes_story_during_wind_down():
    """During wind-down, story-building rules and grammar concepts are removed."""
    prompt = _build_system_prompt_for_narrator(_state(wind_down=True))

    assert "ENDING THE STORY" in prompt
    assert "BUILDING THE STORY" not in prompt
    assert "Story direction for this turn" not in prompt
    assert "grammar concepts" not in prompt
    assert "to_be_verbs" not in prompt
    assert "<MODE_INSTRUCTIONS>" not in prompt


def test_protagonist_prompt_modes():
    """The protagonist is asked for interesting choices, then to resolve the story."""
    story_prompt = _get_system_prompt_for_protagonist(_state(wind_down=False))
    wind_down_prompt = _get_system_prompt_for_protagonist(_state(wind_down=True))

    assert "interesting direction" in story_prompt
    assert "THE STORY IS ENDING" not in story_prompt
    assert "THE STORY IS ENDING" in wind_down_prompt
    assert "interesting direction" not in wind_down_prompt
    assert "<MODE_INSTRUCTIONS>" not in wind_down_prompt


# ============================================================================
# Turn notes
# ============================================================================


def test_no_turn_notes_outside_wind_down():
    state = _state(wind_down=False)
    assert _build_turn_note_for_narrator(state) is None
    assert _build_turn_note_for_protagonist(state) is None


def test_turn_notes_count_down_during_wind_down():
    """With wind-down starting at turn 10 (turn_count=9), each later turn has one fewer left."""
    limit = get_wind_down_turn_limit()
    # Turn 10 is the first wind-down turn, so the whole limit is still left.
    state = _state(wind_down=True, wind_down_start_turn=10, turn_count=9)

    assert f"{limit} turns" in _build_turn_note_for_narrator(state)
    assert f"{limit} turns" in _build_turn_note_for_protagonist(state)


def test_turn_notes_flag_final_turn():
    """On the last wind-down turn, both characters are told it is the final turn."""
    final_turn = 10 + get_wind_down_turn_limit() - 1
    state = _state(wind_down=True, wind_down_start_turn=10, turn_count=final_turn - 1)

    assert "final turn" in _build_turn_note_for_narrator(state)
    assert "final action" in _build_turn_note_for_protagonist(state)


def test_narrator_receives_turn_note_as_last_human_message():
    """The wind-down note reaches the narrator's LLM after the latest line."""
    llm = _fake_llm("She smiles. Will you hand her the letter?")
    with patch.object(narrator_module, "ChatBedrockConverse", return_value=llm):
        narrator_module.narrator_variation(_state(wind_down=True))

    messages = llm.invoke.call_args.args[0]
    assert isinstance(messages[-1], HumanMessage)
    assert messages[-1].content.startswith("[Story direction:")
    assert not any(
        "[Story direction:" in m.content
        for m in messages
        if isinstance(m, SystemMessage)
    )


def test_protagonist_receives_turn_note_during_wind_down():
    llm = _fake_llm("I give her the letter.")
    state = _state(
        wind_down=True,
        story_lines=STORY_LINES[:2],
    )
    with patch.object(protagonist_module, "ChatBedrockConverse", return_value=llm):
        protagonist_module.protagonist_turn(state)

    messages = llm.invoke.call_args.args[0]
    assert isinstance(messages[-1], HumanMessage)
    assert messages[-1].content.startswith("[Story direction:")


# ============================================================================
# Narrator fan-out
# ============================================================================


def test_narrator_fans_out_three_candidates_outside_wind_down():
    sends = narrator_fan_out(_state(wind_down=False))
    assert len(sends) == 3


def test_narrator_fans_out_three_candidates_without_grammar_during_wind_down():
    """The ending needs several drafts too, so that one that contradicts the story can lose."""
    sends = narrator_fan_out(_state(wind_down=True))
    assert len(sends) == 3
    assert all("_grammar_targets" not in send.arg for send in sends)


# ============================================================================
# Epilogue
# ============================================================================


def test_epilogue_gives_narrator_the_last_word():
    """The epilogue is appended as the final narrator line and stored as the ending."""
    ending = "The letter proves your father was innocent. You finally go home."
    llm = _fake_llm(ending)
    with patch.object(epilogue_module, "ChatBedrockConverse", return_value=llm):
        result = narrator_epilogue(_state(wind_down=True))

    assert result["ending"] == ending
    assert result["story_lines"][-1] == f"Narrator: {ending}"
    assert result["story_lines"][:-1] == STORY_LINES

    messages = llm.invoke.call_args.args[0]
    assert "Write the ending of the story" in messages[0].content
    assert isinstance(messages[-1], HumanMessage)
    assert messages[-1].content.startswith("[Story direction:")


def test_epilogue_does_not_touch_grammar_progress():
    """The epilogue's grammar is not counted toward progress."""
    llm = _fake_llm("You walk home, safe at last.")
    with patch.object(epilogue_module, "ChatBedrockConverse", return_value=llm):
        result = narrator_epilogue(_state(wind_down=True))

    assert "progress" not in result
    assert "pending_analyses" not in result


def test_epilogue_falls_back_to_no_ending_when_narrator_is_empty():
    """If the narrator never produces text, the story wraps up without an ending."""
    llm = _fake_llm("")
    with patch.object(epilogue_module, "ChatBedrockConverse", return_value=llm):
        result = narrator_epilogue(_state(wind_down=True))

    assert result == {"ending": ""}
    assert llm.invoke.call_count == 3
