"""Tests for splitting a learner turn into a review step and an advance step."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

import tutor_agent
from tutor.graph import builder
from tutor.models import Expression, Review, StateEvaluatorOutput, Translation
from tutor.nodes import facilitator, language, state_evaluator
from tutor.nodes.orchestration import direct_message

STORY_STATES = {
    "1": {"event": "A man hands you a letter.", "user_action": "Open the letter"},
    "2": {"event": "The letter names a woman.", "user_action": "Find the woman"},
}
HINTS = [
    Expression(finnish="avata", english="to open"),
    Expression(finnish="kirje", english="letter"),
    Expression(finnish="mies", english="man"),
]
REVIEW = Review(
    result="correct",
    translation_en="I open the letter.",
    feedback="Great!",
    error_details=None,
)


def _mock_llm(response) -> MagicMock:
    llm = MagicMock()
    llm.invoke.side_effect = response if callable(response) else lambda _: response
    return llm


@pytest.fixture
def agent(monkeypatch):
    """Run the AgentCore entrypoint on an in-memory graph with stubbed models."""
    narrations = iter(["Do you open the letter?", "Do you find the woman?"])
    translations = iter(["Avaatko kirjeen?", "Etsitkö naisen?"])

    gemini = {
        Review: _mock_llm(REVIEW),
        Translation: _mock_llm(
            lambda _: Translation(translation=next(translations), hints=HINTS)
        ),
    }
    monkeypatch.setattr(language, "_structured_llm", lambda schema: gemini[schema])
    monkeypatch.setattr(
        facilitator,
        "_facilitator_llm",
        lambda: _mock_llm(lambda _: AIMessage(content=next(narrations))),
    )
    evaluator = _mock_llm(StateEvaluatorOutput(user_decision_match=True))
    monkeypatch.setattr(state_evaluator, "_llm", lambda: evaluator)
    monkeypatch.setattr(tutor_agent, "graph", builder.compile(checkpointer=InMemorySaver()))

    context = SimpleNamespace(session_id="test-session")
    return lambda payload: tutor_agent.invoke(payload, context)


def _initialize(agent) -> dict:
    return agent(
        {
            "kind": "initialize",
            "story_states": STORY_STATES,
            "scenario": "A quiet train station at night.",
            "ending": "",
        }
    )


def test_continue_returns_only_the_review(agent):
    _initialize(agent)

    response = agent({"kind": "continue", "message": "Avaan kirjeen."})

    assert response == {"response_review": REVIEW.model_dump(mode="json")}


def test_advance_continues_the_story_after_the_review(agent):
    _initialize(agent)
    agent({"kind": "continue", "message": "Avaan kirjeen."})

    response = agent({"kind": "advance"})

    assert response["message"] == "Etsitkö naisen?"
    assert response["message_en"] == "Do you find the woman?"
    assert response["current_story_state"] == 2
    assert response["response_review"] == REVIEW.model_dump(mode="json")


def test_continue_before_advancing_is_a_conflict(agent):
    _initialize(agent)
    agent({"kind": "continue", "message": "Avaan kirjeen."})

    response = agent({"kind": "continue", "message": "Avaan sen."})

    assert response["conflict"] == "advance_pending"


def test_advance_without_a_reviewed_message_is_a_conflict(agent):
    _initialize(agent)

    assert agent({"kind": "advance"})["conflict"] == "nothing_to_advance"


def test_advance_twice_is_a_conflict(agent):
    _initialize(agent)
    agent({"kind": "continue", "message": "Avaan kirjeen."})
    agent({"kind": "advance"})

    assert agent({"kind": "advance"})["conflict"] == "nothing_to_advance"


@pytest.mark.parametrize(
    ("state", "route"),
    [
        ({"messages": []}, "facilitator"),
        ({"messages": [HumanMessage(content="Hei")]}, "reviewer"),
        (
            {"messages": [HumanMessage(content="Hei")], "pending_advance": True},
            "state_evaluator",
        ),
    ],
)
def test_direct_message_routes_each_turn_step(state, route):
    assert direct_message(state) == route
