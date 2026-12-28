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

# A checkpointed review from before `severity` replaced its `result` ("minor").
REVIEW_WITH_RESULT = (
    "c801150594ac7475746f722e6d6f64656c73a652657669657785a6726573756c74c7230093ac7475"
    "746f722e6d6f64656c73ae526573706f6e7365526573756c74a56d696e6f72ae7472616e736c6174"
    "696f6e5f656ec0a8666565646261636ba7416c6d6f737421ad6572726f725f64657461696c7383ac"
    "757365725f6d697374616b65ac417661616e206b69726a652eab636f7272656374696f6e739182a7"
    "66696e6e697368ae417661616e206b69726a65656e2ea7656e676c697368b249206f70656e207468"
    "65206c65747465722eab6578706c616e6174696f6ea94e65656473202d6e2eaa6d6573736167655f"
    "656eb249206f70656e20746865206c65747465722eb36d6f64656c5f76616c69646174655f6a736f"
    "6e"
)


def _fields(**overrides) -> dict:
    fields = {
        "message_en": MESSAGE_EN,
        "corrected_message": "Autan laulajaa ensin. Sitten autan Maisaa.",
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
    review = Review(**_fields(translation_en=MESSAGE_EN, error_details=None))

    update = _review(monkeypatch, review)

    assert update["messages_english"] == [HumanMessage(content=MESSAGE_EN)]


@pytest.mark.parametrize("field", ["message_en", "corrected_message"])
@pytest.mark.parametrize("value", [None, "", "   "])
def test_a_review_needs_the_whole_message_in_both_languages(field, value):
    with pytest.raises(ValidationError):
        Review(**_fields(**{field: value}))


def test_a_review_is_either_correct_or_has_error_details():
    with pytest.raises(ValidationError):
        Review(**_fields(translation_en=MESSAGE_EN))
    with pytest.raises(ValidationError):
        Review(**_fields(error_details=None))


def test_reviews_saved_with_a_result_still_load():
    loaded = checkpoint_serde().loads_typed(("msgpack", bytes.fromhex(REVIEW_WITH_RESULT)))

    assert isinstance(loaded, Review)
    assert loaded.message_en == "I open the letter."
    # Not validated, as it lacks `corrected_message`, but the scorer and the API
    # only need these.
    assert not loaded.is_correct
    dumped = loaded.model_dump(mode="json")
    assert dumped["error_details"]["user_mistake"] == "Avaan kirje."
    assert "result" not in dumped


@pytest.mark.parametrize("field", ["message_en", "corrected_message"])
def test_reviews_saved_before_a_field_existed_still_load(field):
    old = _fields()
    del old[field]
    serde = checkpoint_serde()

    loaded = serde.loads_typed(serde.dumps_typed(Review.model_construct(**old)))

    assert isinstance(loaded, Review)
    assert loaded.model_dump(mode="json")["error_details"]["user_mistake"] == (
        "Sitten autan Maissaa."
    )
