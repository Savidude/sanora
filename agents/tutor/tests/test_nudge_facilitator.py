"""Tests for the nodes that write a nudge and check it against the story."""

import json
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from tutor.models import (
    FallbackContext,
    FallbackForcedOutput,
    FallbackNudgeOutput,
    NudgeCheckOutput,
    NudgeDraft,
)
from tutor.nodes import facilitator

STORY_STATES = {
    1: {"event": "A man hands you a letter.", "user_action": "Open the letter"},
    2: {"event": "The letter names a woman.", "user_action": "Find the woman"},
    3: {"event": "The woman has a key.", "user_action": "Take the key"},
}
ENDING = "You go home with the key."
DRAFT = NudgeDraft(
    narration="The station clock strikes nine.",
    question="Do you find the woman?",
    attempt=1,
)
VALID = NudgeCheckOutput(problem="", is_valid=True)
INVALID = NudgeCheckOutput(problem="The woman must stay.", is_valid=False)


@pytest.fixture
def writer(monkeypatch):
    llm = MagicMock()
    llm.invoke.return_value = FallbackNudgeOutput(
        narration=" The station clock strikes nine ",
        question="Do you find the woman",
    )
    monkeypatch.setattr(facilitator, "_nudge_llm", lambda: llm)
    return llm


@pytest.fixture
def checker(monkeypatch):
    llm = MagicMock()
    llm.invoke.return_value = VALID
    monkeypatch.setattr(facilitator, "_nudge_checker_llm", lambda: llm)
    return llm


def _state(**overrides) -> dict:
    return {
        "messages_english": [
            AIMessage(content="Do you find the woman?"),
            HumanMessage(content="I go home."),
        ],
        "scenario": "A quiet train station at night.",
        "story_states": STORY_STATES,
        "current_story_state": 2,
        "ending": ENDING,
        "fallback_context": FallbackContext(mode="nudge", forced_action=None),
        **overrides,
    }


def _prompt(llm) -> str:
    """Return all the text the model was last given."""
    return "\n".join(message.content for message in llm.invoke.call_args.args[0])


def test_writer_drafts_a_nudge_without_seeing_the_upcoming_story(writer):
    command = facilitator.fallback_facilitator(_state())

    assert command.goto == "nudge_checker"
    assert command.update == {"nudge_draft": DRAFT}
    assert "A man hands you a letter." in _prompt(writer)
    assert "The woman has a key." not in _prompt(writer)
    assert ENDING not in _prompt(writer)


def test_writer_is_told_why_its_last_draft_was_rejected(writer):
    rejected = DRAFT.model_copy(update={"problem": INVALID.problem})

    command = facilitator.fallback_facilitator(_state(nudge_draft=rejected))

    assert command.update["nudge_draft"].attempt == 2
    assert command.update["nudge_draft"].problem == ""
    assert rejected.text in _prompt(writer)
    assert INVALID.problem in _prompt(writer)


def test_writer_sees_only_the_latest_narrator_messages(writer):
    messages = []
    for turn in range(facilitator.RECENT_NARRATION_LIMIT + 2):
        messages.append(AIMessage(content=f"narration {turn}"))
        messages.append(HumanMessage(content=f"reply {turn}"))

    facilitator.fallback_facilitator(_state(messages_english=messages))

    context = json.loads(writer.invoke.call_args.args[0][1].content)
    assert context["recent_narration"] == [
        f"narration {turn}" for turn in range(2, facilitator.RECENT_NARRATION_LIMIT + 2)
    ]


def test_consecutive_nudges_open_differently(writer):
    messages = []
    openings = []
    for turn in range(len(facilitator.NUDGE_OPENINGS)):
        messages.append(HumanMessage(content="I go home."))
        facilitator.fallback_facilitator(_state(messages_english=messages))
        instruction = writer.invoke.call_args.args[0][-1].content
        openings += [o for o in facilitator.NUDGE_OPENINGS if o in instruction]
        messages.append(AIMessage(content=f"nudge {turn}"))

    assert sorted(openings) == sorted(facilitator.NUDGE_OPENINGS)


def test_forced_continuation_skips_the_check(monkeypatch):
    llm = MagicMock()
    llm.invoke.return_value = FallbackForcedOutput(
        acknowledgement="Home can wait", continuation="You see the woman, what do you do"
    )
    monkeypatch.setattr(facilitator, "_forced_llm", lambda: llm)
    forced = FallbackContext(mode="forced", forced_action="Find the woman")

    command = facilitator.fallback_facilitator(
        _state(current_story_state=3, fallback_context=forced)
    )

    assert command.goto == "translator"
    assert command.update["messages_english"][0].content == (
        "Home can wait. You see the woman, what do you do?"
    )


def test_checker_reads_the_upcoming_story_and_accepts(checker):
    command = facilitator.nudge_checker(_state(nudge_draft=DRAFT))

    context = json.loads(checker.invoke.call_args.args[0][1].content)
    assert context["later_events"] == [
        {"state": "3", "event": "The woman has a key.", "user_action": "Take the key"}
    ]
    assert context["ending"] == ENDING
    assert context["user_response"] == "I go home."
    assert context["message"] == DRAFT.text
    assert command.goto == "translator"
    assert command.update["messages_english"][0].content == DRAFT.text
    assert command.update["nudge_draft"] is None
    assert command.update["fallback_context"] is None


def test_checker_sends_a_rejected_draft_back_with_the_problem(checker):
    checker.invoke.return_value = INVALID

    command = facilitator.nudge_checker(_state(nudge_draft=DRAFT))

    assert command.goto == "fallback_facilitator"
    assert command.update == {
        "nudge_draft": DRAFT.model_copy(update={"problem": INVALID.problem})
    }


def test_checker_keeps_only_the_question_after_the_last_attempt(checker):
    checker.invoke.return_value = INVALID
    last = DRAFT.model_copy(update={"attempt": facilitator.MAX_NUDGE_ATTEMPTS})

    command = facilitator.nudge_checker(_state(nudge_draft=last))

    assert command.goto == "translator"
    assert command.update["messages_english"][0].content == DRAFT.question
