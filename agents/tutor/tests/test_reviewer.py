"""Tests for how a review passes the learner's message on to the story."""

from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import ValidationError

from tutor.graph import checkpoint_serde
from tutor.models import ErrorDetails, Expression, Review
from tutor.nodes import language
from tutor.nodes.language import reviewer

# From 2026-12-25: only the second sentence has a mistake.
MESSAGE = "Autan laulajaa ensin. Sitten autan Maissaa."
MESSAGE_EN = "I will help the singer first. Then I will help Maisa."


def _fields(**overrides) -> dict:
    fields = {
        "result": "minor",
        "message_en": MESSAGE_EN,
        "translation_en": None,
        "feedback": "Just check the spelling of the name.",
        "error_details": ErrorDetails(
            user_mistake="Sitten autan Maissaa.",
            corrections=[
                Expression(finnish="Sitten autan Maisaa.", english="Then I will help Maisa.")
            ],
            explanation="The name is Maisa with one s.",
        ),
    }
    fields.update(overrides)
    return fields


def _review(monkeypatch, review: Review) -> dict:
    llm = MagicMock()
    llm.invoke.return_value = review
    monkeypatch.setattr(language, "_structured_llm", lambda schema, level, model=None: llm)
    return reviewer(
        {"messages": [AIMessage(content="Autatko Maisaa?"), HumanMessage(content=MESSAGE)]}
    )


def test_story_gets_the_sentences_without_mistakes_too(monkeypatch):
    update = _review(monkeypatch, Review(**_fields()))

    assert update["messages_english"] == [HumanMessage(content=MESSAGE_EN)]
    # The learner is still only shown the sentence that needs correcting.
    (correction,) = update["response_review"].error_details.corrections
    assert correction.finnish == "Sitten autan Maisaa."


def test_story_gets_the_whole_message_when_it_is_correct(monkeypatch):
    review = Review(**_fields(result="correct", translation_en=MESSAGE_EN, error_details=None))

    update = _review(monkeypatch, review)

    assert update["messages_english"] == [HumanMessage(content=MESSAGE_EN)]


@pytest.mark.parametrize("message_en", [None, "", "   "])
def test_a_review_needs_the_message_in_english(message_en):
    with pytest.raises(ValidationError):
        Review(**_fields(message_en=message_en))


def test_reviews_saved_before_message_en_existed_still_load():
    old = _fields()
    del old["message_en"]
    serde = checkpoint_serde()

    loaded = serde.loads_typed(serde.dumps_typed(Review.model_construct(**old)))

    assert isinstance(loaded, Review)
    assert loaded.model_dump(mode="json")["error_details"]["user_mistake"] == (
        "Sitten autan Maissaa."
    )
