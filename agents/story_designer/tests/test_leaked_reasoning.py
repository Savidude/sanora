"""Tests for catching the narrator's planning text before it reaches the story."""

from types import SimpleNamespace

import pytest

from story_designer.narration.leaked_reasoning import (
    invoke_narrator,
    looks_like_leaked_reasoning,
    strip_leaked_reasoning,
)

# Real leaks from evaluation runs.
LEAKS = [
    (
        "We need to produce 3 turns. The first turn is the user's action. We respond with "
        "2-3 sentences, then a question. Let's write.You accept Mr. Lee’s loan and pay the "
        "$50 fee. Will you start baking the cake now?",
        "You accept Mr. Lee’s loan and pay the $50 fee. Will you start baking the cake now?",
    ),
    (
        "We need to produce next turn. Must use simple past tense. "
        + "Must not add new problem. " * 20
        + "Must not...You and Mia pulled the rope harder. Will you tie the kite?",
        "You and Mia pulled the rope harder. Will you tie the kite?",
    ),
    (
        "We should say: You walk towards the pantry. Let's incorporate direction_of_movement. "
        "End with a question. You walk towards the pantry. Will you open the box?",
        "You walk towards the pantry. Will you open the box?",
    ),
    (
        "We must keep within 3 turns total, including this one. First turn: host agrees. "
        "The host nods. Will you finish the rehearsal?",
        "The host nods. Will you finish the rehearsal?",
    ),
]

# Real story lines that must not be flagged.
CLEAN = [
    "The man says, “I need to catch a train.” The woman says, “I need to finish a call.” "
    "Will you ask the man to wait?",
    "Mara, your assistant, offers to bring the spare motor. Will you ask her to bring it?",
    "The guard says, “I don’t have permission. I need to go to the mayor’s office to ask.” "
    "Will you ask him where he will go?",
    "You turn onto Main Street, and the church comes into view. Will you drive to the door?",
    "Dan says, “We must hurry. We need to tie the rope now.” Will you help him?",
    "The machine needs a card. Should you ask Mike for help, or try the other booths?",
    "You log into the system and see the correct total is 3,287, but the entry for line 42 is "
    "locked by another user. Will you call IT?",
    "A file named “cost‑breakdown_backup_2024‑11‑30.xlsx” appears. Will you email it to Maya?",
]


@pytest.mark.parametrize("leaked,story", LEAKS)
def test_leaks_are_detected_and_cut_out(leaked, story):
    assert looks_like_leaked_reasoning(leaked)
    assert strip_leaked_reasoning(leaked) == story


@pytest.mark.parametrize("line", CLEAN)
def test_story_lines_are_not_flagged(line):
    assert not looks_like_leaked_reasoning(line)


class FakeLlm:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        return SimpleNamespace(content=self.answers.pop(0), response_metadata={})


def test_leaked_answer_is_retried():
    llm = FakeLlm([LEAKS[0][0], "The bus stops. Will you get off?"])
    assert invoke_narrator(llm, [], "test") == "The bus stops. Will you get off?"
    assert llm.calls == 2


def test_cleaned_text_is_used_when_every_attempt_leaks():
    llm = FakeLlm(["We need to produce 4 assistant turns.", LEAKS[3][0], ""])
    assert invoke_narrator(llm, [], "test") == LEAKS[3][1]
