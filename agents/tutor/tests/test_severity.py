"""Tests for scoring how serious the learner's mistakes are."""

import json
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import ValidationError
from sanora_contracts import MessageScore

from tutor.graph import graph
from tutor.models import ErrorDetails, Expression, RelatednessOutput, Review, SeverityOutput
from tutor.nodes import severity as severity_node
from tutor.nodes.severity import severity

CORRECT = Review(
    message_en="I open the letter.",
    corrected_message="Avaan kirjeen.",
    translation_en="I open the letter.",
    feedback="Great!",
    error_details=None,
)
MISTAKE = Review(
    message_en="I wait. I open the letter.",
    corrected_message="Odotan. Avaan kirjeen.",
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


def _score(severity: int | None, is_related: bool | None) -> dict:
    return {"message_score": MessageScore(severity=severity, is_related=is_related)}


@pytest.fixture
def llms(monkeypatch):
    """The model behind each question, by its output schema."""
    llms = {SeverityOutput: MagicMock(), RelatednessOutput: MagicMock()}
    llms[SeverityOutput].invoke.return_value = SeverityOutput(reason="", severity=2)
    llms[RelatednessOutput].invoke.return_value = RelatednessOutput(
        reason="", is_related=True
    )
    monkeypatch.setattr(severity_node, "_severity_llm", lambda: llms[SeverityOutput])
    monkeypatch.setattr(
        severity_node, "_relatedness_llm", lambda: llms[RelatednessOutput]
    )
    return llms


def _sent(llm) -> dict:
    (messages,), _ = llm.invoke.call_args
    return json.loads(messages[-1].content)


def test_nothing_is_judged_without_a_reviewed_message(llms):
    assert severity(_state(None)) == {"message_score": None}
    for llm in llms.values():
        llm.invoke.assert_not_called()


def test_a_correct_message_scores_zero_without_asking_for_a_severity(llms):
    assert severity(_state(CORRECT)) == _score(0, True)
    llms[SeverityOutput].invoke.assert_not_called()


@pytest.mark.parametrize(("review", "score"), [(CORRECT, 0), (MISTAKE, 2)])
def test_an_unrelated_message_keeps_its_severity(llms, review, score):
    llms[RelatednessOutput].invoke.return_value = RelatednessOutput(
        reason="", is_related=False
    )
    assert severity(_state(review)) == _score(score, False)


def test_a_mistake_is_judged_against_the_question_it_answered(llms):
    assert severity(_state(MISTAKE)) == _score(2, True)

    exchange = {
        "story_message": "Do you open the letter?",
        "learner_message": "Odotan. Avaan kirje.",
    }
    assert _sent(llms[RelatednessOutput]) == {
        **exchange,
        "learner_message_english": "I wait. I open the letter.",
    }
    # `message_en` repeats the corrections, so it is left out.
    assert _sent(llms[SeverityOutput]) == {
        **exchange,
        "review": {"error_details": MISTAKE.error_details.model_dump(mode="json")},
    }


@pytest.mark.parametrize(
    ("failing", "score"),
    [(SeverityOutput, (None, True)), (RelatednessOutput, (2, None))],
)
def test_one_failed_call_does_not_stop_the_story_or_the_other_call(
    llms, failing, score
):
    llms[failing].invoke.side_effect = TimeoutError

    assert severity(_state(MISTAKE)) == _score(*score)


@pytest.mark.parametrize("score", [0, 6])
def test_mistakes_score_one_to_five(score):
    with pytest.raises(ValidationError):
        SeverityOutput(reason="", severity=score)


def test_scoring_runs_beside_the_last_step():
    """Nothing may follow it, or the story would wait for the score."""
    edges = {(edge.source, edge.target) for edge in graph.get_graph().edges}

    assert {source for source, target in edges if target == "severity"} == {"translator"}
    assert {target for source, target in edges if source == "severity"} == {"__end__"}
