"""Tests for scoring how serious the learner's mistakes are."""

import json
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import ValidationError

from tutor.graph import graph
from tutor.models import ErrorDetails, Expression, Review, SeverityOutput
from tutor.nodes import severity as severity_node
from tutor.nodes.severity import severity

CORRECT = Review(
    message_en="I open the letter.",
    translation_en="I open the letter.",
    feedback="Great!",
    error_details=None,
)
MISTAKE = Review(
    message_en="I wait. I open the letter.",
    translation_en=None,
    feedback="Almost!",
    error_details=ErrorDetails(
        user_mistake="Avaan kirje.",
        corrections=[Expression(finnish="Avaan kirjeen.", english="I open the letter.")],
        explanation="The object needs the -n ending.",
    ),
)


def _state(review: Review | None) -> dict:
    """The state once the story has moved on, when the scorer runs."""
    return {
        "response_review": review,
        "messages": [
            AIMessage(content="Avaatko kirjeen?"),
            HumanMessage(content="Odotan. Avaan kirje."),
            AIMessage(content="Etsitkö naisen?"),
        ],
        "messages_english": [
            AIMessage(content="Do you open the letter?"),
            HumanMessage(content="I wait. I open the letter."),
            AIMessage(content="Do you find the woman?"),
        ],
    }


@pytest.fixture
def llm(monkeypatch):
    llm = MagicMock()
    llm.invoke.return_value = SeverityOutput(reason="Clear at once.", severity=2)
    monkeypatch.setattr(severity_node, "_severity_llm", lambda: llm)
    return llm


@pytest.mark.parametrize(("review", "score"), [(CORRECT, 0), (None, None)])
def test_no_model_call_without_a_mistake(llm, review, score):
    assert severity(_state(review)) == {"severity": score}
    llm.invoke.assert_not_called()


def test_a_mistake_is_scored_against_the_question_it_answered(llm):
    assert severity(_state(MISTAKE)) == {"severity": 2}

    (messages,), _ = llm.invoke.call_args
    sent = json.loads(messages[-1].content)
    assert sent["story_message"] == "Do you open the letter?"
    assert sent["learner_message"] == "Odotan. Avaan kirje."
    # `message_en` repeats the corrections, so it is left out.
    assert sent["review"] == {
        "error_details": MISTAKE.error_details.model_dump(mode="json")
    }


def test_the_story_goes_on_when_scoring_fails(llm):
    llm.invoke.side_effect = TimeoutError

    assert severity(_state(MISTAKE)) == {"severity": None}


@pytest.mark.parametrize("score", [0, 6])
def test_mistakes_score_one_to_five(score):
    with pytest.raises(ValidationError):
        SeverityOutput(reason="", severity=score)


def test_scoring_runs_beside_the_last_step():
    """Nothing may follow it, or the story would wait for the score."""
    edges = {(edge.source, edge.target) for edge in graph.get_graph().edges}

    assert {source for source, target in edges if target == "severity"} == {"translator"}
    assert {target for source, target in edges if source == "severity"} == {"__end__"}
