"""Tests for splitting a learner turn into a review step and an advance step."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde import jsonplus
from sanora_contracts import MessageScore

import tutor_agent
from tutor.graph import builder, checkpoint_serde
from tutor.models import (
    Annotation,
    AnnotatorOutput,
    ErrorDetails,
    Expression,
    FallbackNudgeOutput,
    NudgeCheckOutput,
    NameLocalizerOutput,
    NameMapping,
    RelatednessOutput,
    Review,
    SeverityOutput,
    Span,
    StateEvaluatorOutput,
    Translation,
    WordAnnotation,
)
from tutor import names
from tutor.nodes import facilitator, language, severity, state_evaluator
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
    message_en="I open the letter.",
    corrected_message="Avaan kirjeen.",
    translation_en="I open the letter.",
    feedback="Great!",
    error_details=None,
)

# `message_en` is for the story only; the API returns the rest of the review.
API_REVIEW = REVIEW.model_dump(mode="json", exclude={"message_en"})


def _mock_llm(response) -> MagicMock:
    llm = MagicMock()
    llm.invoke.side_effect = response if callable(response) else lambda _: response
    return llm


class TranslationFailed(Exception):
    """Stands in for a model call that fails, such as a truncated response."""


def _annotate(messages) -> AnnotatorOutput:
    """Gloss the first word of the Finnish message the annotator is given."""
    first_word = json.loads(messages[-1].content)["finnish"].split()[0].strip("?")
    return AnnotatorOutput(
        annotations=[WordAnnotation(phrase=first_word, english="first word", kind="gloss")],
        hints=HINTS,
    )


@pytest.fixture
def translation_failures():
    """Number of upcoming translator calls that should fail."""
    return [0]


@pytest.fixture
def review_failures():
    """Number of upcoming reviewer calls that should fail."""
    return [0]


@pytest.fixture
def evaluator():
    return _mock_llm(StateEvaluatorOutput(user_decision_match=True))


@pytest.fixture
def agent(monkeypatch, translation_failures, review_failures, evaluator):
    """Run the AgentCore entrypoint on an in-memory graph with stubbed models."""
    narrations = iter(["Do you open the letter?", "Do you find the woman?"])
    translations = iter(["Avaatko kirjeen?", "Etsitkö naisen?"])

    def translate(_):
        if translation_failures[0]:
            translation_failures[0] -= 1
            raise TranslationFailed("Failed to parse Translation")
        return Translation(translation=next(translations))

    def review(_):
        if review_failures[0]:
            review_failures[0] -= 1
            raise TranslationFailed("Failed to parse Review")
        return REVIEW

    gemini = {
        Review: _mock_llm(review),
        Translation: _mock_llm(translate),
        AnnotatorOutput: _mock_llm(_annotate),
    }
    monkeypatch.setattr(language, "_structured_llm", lambda schema, level, model=None: gemini[schema])
    monkeypatch.setattr(
        facilitator,
        "_facilitator_llm",
        lambda: _mock_llm(lambda _: AIMessage(content=next(narrations))),
    )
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


def test_initialize_renames_the_story_people(agent, monkeypatch):
    localizer = MagicMock()
    localizer.invoke.return_value = NameLocalizerOutput(
        names=[NameMapping(original="Mia", also_english_word=False, localized="Aino")]
    )
    monkeypatch.setattr(names, "_llm", lambda: localizer)

    agent(
        {
            "kind": "initialize",
            "story_states": {
                "1": {"event": "Mia hands you a letter.", "user_action": "Thank Mia"},
                "2": {"event": "The letter names a woman.", "user_action": "Find her"},
            },
            "scenario": "Mia waits at a quiet train station.",
            "ending": "Mia smiles.",
            "characters": ["Mia"],
        }
    )

    values = tutor_agent.graph.get_state({"configurable": {"thread_id": "test-session"}}).values
    assert values["scenario"] == "Aino waits at a quiet train station."
    assert values["ending"] == "Aino smiles."
    assert values["story_states"][1] == {
        "event": "Aino hands you a letter.",
        "user_action": "Thank Aino",
    }
    assert values["name_map"] == {"Mia": "Aino"}


def test_continue_returns_only_the_review(agent):
    _initialize(agent)

    response = agent({"kind": "continue", "message": "Avaan kirjeen."})

    assert response == {"response_review": API_REVIEW}


def test_advance_continues_the_story_after_the_review(agent):
    _initialize(agent)
    agent({"kind": "continue", "message": "Avaan kirjeen."})

    response = agent({"kind": "advance"})

    assert response["message"] == "Etsitkö naisen?"
    assert response["message_en"] == "Do you find the woman?"
    assert response["annotations"] == [
        {"start": 0, "end": 7, "english": "first word", "kind": "gloss"}
    ]
    assert response["hints"] == [hint.model_dump(mode="json") for hint in HINTS]
    assert response["current_story_state"] == 2
    assert response["response_review"] == API_REVIEW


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


def _fail_first_advance(agent, translation_failures) -> None:
    _initialize(agent)
    agent({"kind": "continue", "message": "Avaan kirjeen."})
    translation_failures[0] = 1
    with pytest.raises(TranslationFailed):
        agent({"kind": "advance"})


def test_failed_advance_can_be_retried(agent, translation_failures):
    _fail_first_advance(agent, translation_failures)

    response = agent({"kind": "advance"})

    assert response["message"] == "Etsitkö naisen?"
    assert response["current_story_state"] == 2


def test_retried_advance_resumes_without_re_evaluating(
    agent, translation_failures, evaluator
):
    _fail_first_advance(agent, translation_failures)
    evaluated_before_retry = evaluator.invoke.call_count

    agent({"kind": "advance"})

    assert evaluator.invoke.call_count == evaluated_before_retry


def test_continue_after_failed_advance_is_a_conflict(agent, translation_failures):
    _fail_first_advance(agent, translation_failures)

    response = agent({"kind": "continue", "message": "Etsin naisen."})

    assert response["conflict"] == "advance_pending"


def test_advance_after_a_resumed_advance_is_a_conflict(agent, translation_failures):
    _fail_first_advance(agent, translation_failures)
    agent({"kind": "advance"})

    assert agent({"kind": "advance"})["conflict"] == "nothing_to_advance"


def test_advance_while_another_advance_runs_is_a_conflict(agent):
    _initialize(agent)
    agent({"kind": "continue", "message": "Avaan kirjeen."})

    session_lock = tutor_agent._session_lock("test-session")
    session_lock.acquire()
    try:
        response = agent({"kind": "advance"})
    finally:
        session_lock.release()

    assert response["conflict"] == "advance_in_progress"
    assert agent({"kind": "advance"})["current_story_state"] == 2


def test_advance_resumes_a_run_saved_without_pending_flag(agent, translation_failures):
    """Sessions saved by earlier versions cleared the flag before the story message."""
    _fail_first_advance(agent, translation_failures)
    config = {"configurable": {"thread_id": "test-session"}}
    graph = tutor_agent.graph
    checkpoint = graph.checkpointer.get_tuple(config)
    checkpoint.checkpoint["channel_values"]["pending_advance"] = False
    graph.checkpointer.put(
        checkpoint.config,
        checkpoint.checkpoint,
        checkpoint.metadata,
        checkpoint.checkpoint["channel_versions"],
    )
    snapshot = graph.get_state(config)
    assert snapshot.values["pending_advance"] is False and snapshot.next

    assert agent({"kind": "continue", "message": "Hei"})["conflict"] == "advance_pending"
    assert agent({"kind": "advance"})["message"] == "Etsitkö naisen?"


def test_advance_does_not_resume_a_failed_review(agent, review_failures):
    _initialize(agent)
    review_failures[0] = 1
    with pytest.raises(TranslationFailed):
        agent({"kind": "continue", "message": "Avaan kirjeen."})

    assert agent({"kind": "advance"})["conflict"] == "nothing_to_advance"
    assert agent({"kind": "continue", "message": "Avaan kirjeen."}) == {
        "response_review": API_REVIEW
    }


def test_state_evaluator_keeps_turn_pending_until_story_message():
    state = {
        "messages_english": [
            AIMessage(content="A man hands you a letter. Do you open it?"),
            HumanMessage(content="I open the letter."),
        ],
        "scenario": "A quiet train station at night.",
        "story_states": {1: STORY_STATES["1"], 2: STORY_STATES["2"]},
        "current_story_state": 1,
        "ending": "",
        "pending_advance": True,
    }
    for matched in (True, False):
        llm = _mock_llm(StateEvaluatorOutput(user_decision_match=matched))
        with patch.object(state_evaluator, "_llm", lambda: llm):
            command = state_evaluator.state_evaluator(state)
        assert "pending_advance" not in command.update


def test_state_evaluator_clears_turn_when_story_ends_without_message():
    state = {
        "messages_english": [
            AIMessage(content="The letter names a woman. Do you find her?"),
            HumanMessage(content="I find the woman."),
        ],
        "scenario": "A quiet train station at night.",
        "story_states": {1: STORY_STATES["1"], 2: STORY_STATES["2"]},
        "current_story_state": 2,
        "ending": "",
        "pending_advance": True,
    }
    llm = _mock_llm(StateEvaluatorOutput(user_decision_match=True))
    with patch.object(state_evaluator, "_llm", lambda: llm):
        command = state_evaluator.state_evaluator(state)

    assert command.update["pending_advance"] is False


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


def test_rejected_nudge_is_rewritten_before_the_learner_sees_it(
    agent, evaluator, monkeypatch
):
    """A rejected draft stays out of the conversation, and a failed check resumes."""
    writer = _mock_llm(None)
    writer.invoke.side_effect = [
        FallbackNudgeOutput(narration="It burns.", question="Open it?"),
        FallbackNudgeOutput(narration="He coughs.", question="Open it?"),
    ]
    checker = _mock_llm(None)
    checker.invoke.side_effect = [
        NudgeCheckOutput(problem="Do not burn the letter.", is_valid=False),
        TranslationFailed("Check failed"),
        NudgeCheckOutput(problem="", is_valid=True),
    ]
    monkeypatch.setattr(facilitator, "_nudge_llm", lambda: writer)
    monkeypatch.setattr(facilitator, "_nudge_checker_llm", lambda: checker)
    evaluator.invoke.side_effect = lambda _: StateEvaluatorOutput(
        user_decision_match=False
    )

    _initialize(agent)
    agent({"kind": "continue", "message": "Menen kotiin."})
    with pytest.raises(TranslationFailed):
        agent({"kind": "advance"})
    response = agent({"kind": "advance"})

    assert response["message_en"] == "He coughs. Open it?"
    assert response["current_story_state"] == 1
    assert writer.invoke.call_count == 2  # the resumed run checked the saved draft
    values = tutor_agent.graph.get_state(
        {"configurable": {"thread_id": "test-session"}}
    ).values
    assert not any("burns" in m.content for m in values["messages_english"])
    assert values["nudge_draft"] is None
    assert values["fallback_context"] is None
    assert values["fallback_attempts"] == 1


def test_checkpoints_restore_every_tutor_type(agent, evaluator, monkeypatch):
    """Every tutor type a session saves must be allowlisted to load back intact."""
    blocked = []
    original_emit = jsonplus.emit_serde_event

    def record(event):
        if event["kind"] in ("msgpack_blocked", "msgpack_unregistered_allowed"):
            blocked.append((event["module"], event["name"]))
        original_emit(event)

    monkeypatch.setattr(jsonplus, "emit_serde_event", record)
    monkeypatch.setattr(
        tutor_agent, "graph", builder.compile(checkpointer=InMemorySaver(serde=checkpoint_serde()))
    )
    minor_review = Review(
        message_en="I open the letter.",
        corrected_message="Avaan kirjeen.",
        translation_en=None,
        feedback="Almost!",
        error_details=ErrorDetails(
            user_mistake="Avaan kirje.",
            corrections=[Expression(finnish="Avaan kirjeen.", english="I open the letter.")],
            explanation="The object needs the -n ending.",
        ),
    )
    gemini = {
        Review: _mock_llm(minor_review),
        Translation: _mock_llm(Translation(translation="Avaatko kirjeen?")),
        AnnotatorOutput: _mock_llm(_annotate),
    }
    monkeypatch.setattr(language, "_structured_llm", lambda schema, level, model=None: gemini[schema])
    nudge_failures = [1]

    def write_nudge(_):
        if nudge_failures[0]:
            nudge_failures[0] -= 1
            raise TranslationFailed("Nudge failed")
        return FallbackNudgeOutput(
            narration="You think about it, but the letter is still in your hand.",
            question="Do you open the letter?",
        )

    nudge = _mock_llm(write_nudge)
    monkeypatch.setattr(facilitator, "_nudge_llm", lambda: nudge)
    checker = _mock_llm(NudgeCheckOutput(problem="", is_valid=True))
    monkeypatch.setattr(facilitator, "_nudge_checker_llm", lambda: checker)
    decisions = iter([False, True])
    evaluator.invoke.side_effect = lambda _: StateEvaluatorOutput(
        user_decision_match=next(decisions)
    )

    scorer = _mock_llm(SeverityOutput(reason="Clear.", severity=2))
    monkeypatch.setattr(severity, "_severity_llm", lambda: scorer)
    relatedness = _mock_llm(RelatednessOutput(reason="Fits.", is_related=True))
    monkeypatch.setattr(severity, "_relatedness_llm", lambda: relatedness)

    _initialize(agent)
    agent({"kind": "continue", "message": "En tiedä."})
    # Mismatch: the nudge fails after the gate saved its FallbackContext, so the
    # retry resumes from a checkpoint that holds one.
    with pytest.raises(TranslationFailed):
        agent({"kind": "advance"})
    agent({"kind": "advance"})
    agent({"kind": "continue", "message": "Avaan kirje."})
    advanced = agent({"kind": "advance"})  # match: the story moves on

    values = tutor_agent.graph.get_state({"configurable": {"thread_id": "test-session"}}).values
    assert blocked == []
    assert isinstance(values["response_review"], Review)
    assert isinstance(values["response_review"].error_details, ErrorDetails)
    assert isinstance(values["translation"], Translation)
    assert isinstance(values["annotation"], Annotation)
    assert all(isinstance(span, Span) for span in values["annotation"].spans)
    assert all(isinstance(hint, Expression) for hint in values["annotation"].hints)
    assert values["current_story_state"] == 2
    assert values["message_score"] == MessageScore(severity=2, is_related=True)
    assert advanced["message_score"] == {"severity": 2, "is_related": True}
