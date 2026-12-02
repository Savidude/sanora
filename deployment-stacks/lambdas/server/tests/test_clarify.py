"""Tests for the `/clarify` flow: context lookup, prompt and Gemini call."""

from types import SimpleNamespace

import pytest

from exceptions import ClarificationError, NothingToClarifyError
from v1.service import clarifier
from v1.service.agent_communication import AgentCommunicationService
from v1.service.clarifier import ClarificationContext, build_system_prompt, clarify

REVIEW = {"result": "minor", "feedback": "Use the partitive: kahvia."}


def _user(message_id, message, review=None):
    item = {"role": "user", "message_id": message_id, "message": message}
    if review is not None:
        item["response_review"] = review
    return item


def _tutor(message):
    return {"role": "tutor", "tutor_response": {"message": message}}


def _exchange(history, message_id):
    return AgentCommunicationService._reviewed_exchange(history, message_id)


def test_any_review_can_be_selected_by_message_id():
    history = [
        _tutor("Mitä haluat?"),
        _user("m1", "Haluan kahvi", REVIEW),
        _tutor("Selvä! Entä leipää?"),
        _user("m2", "Kyllä", {"result": "correct", "feedback": "Hyvä!"}),
        _tutor("Hienoa."),
    ]

    older = _exchange(history, "m1")
    newer = _exchange(history, "m2")

    assert (older.tutor_question, older.user_response) == ("Mitä haluat?", "Haluan kahvi")
    assert older.review == REVIEW
    assert (newer.tutor_question, newer.user_response) == ("Selvä! Entä leipää?", "Kyllä")


def test_review_is_found_before_the_story_is_advanced():
    history = [_tutor("Mitä haluat?"), _user("m1", "Haluan kahvi", REVIEW)]

    assert _exchange(history, "m1").tutor_question == "Mitä haluat?"


@pytest.mark.parametrize("message_id", ["unknown", "m1"])
def test_unknown_or_unreviewed_message_has_nothing_to_clarify(message_id):
    history = [_tutor("Mitä haluat?"), _user("m1", "Haluan kahvi")]

    with pytest.raises(NothingToClarifyError):
        _exchange(history, message_id)


def test_prompt_contains_the_exchange_and_never_expands_typed_placeholders():
    context = ClarificationContext(
        tutor_question="Mitä haluat?",
        user_response="{review} kahvi",
        review=REVIEW,
    )

    prompt = build_system_prompt(context)

    assert "Mitä haluat?" in prompt
    assert "Use the partitive: kahvia." in prompt
    assert "{review} kahvi" in prompt


def test_clarify_sends_the_question_as_the_message_with_high_thinking(monkeypatch):
    calls = {}

    class FakeModels:
        def generate_content(self, **kwargs):
            calls.update(kwargs)
            return SimpleNamespace(text="  Because it is a partial object.  ")

    monkeypatch.setattr(
        clarifier, "_gemini_client", lambda: SimpleNamespace(models=FakeModels())
    )
    context = ClarificationContext("Mitä haluat?", "Haluan kahvi", REVIEW)

    answer = clarify(context, "Why kahvia?")

    assert answer == "Because it is a partial object."
    assert calls["model"] == "gemini-3.8-flash"
    assert calls["contents"] == "Why kahvia?"
    config = calls["config"]
    assert "Haluan kahvi" in config.system_instruction
    assert config.thinking_config.thinking_level.value == "HIGH"


def test_empty_model_answer_is_an_error(monkeypatch):
    fake = SimpleNamespace(
        models=SimpleNamespace(generate_content=lambda **_: SimpleNamespace(text=None))
    )
    monkeypatch.setattr(clarifier, "_gemini_client", lambda: fake)

    with pytest.raises(ClarificationError):
        clarify(ClarificationContext("q", "a", REVIEW), "Why?")
