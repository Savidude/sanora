"""Tests for translating story messages and annotating the Finnish."""

import json
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import ValidationError

import tutor_agent
from tutor.models import (
    Annotation,
    AnnotatorOutput,
    Expression,
    Span,
    Translation,
    WordAnnotation,
)
from tutor.nodes import language
from tutor.nodes.language import AnnotationMismatch, annotator, resolve_spans, translator

HINTS = [
    Expression(finnish="avata", english="to open"),
    Expression(finnish="kirje", english="letter"),
    Expression(finnish="mies", english="man"),
]
STORY_STATES = {
    1: {"event": "A man hands you a letter.", "user_action": "Open the letter"},
    2: {"event": "The letter names a woman.", "user_action": "Find the woman"},
}


def _words(*words, kind="gloss") -> list[WordAnnotation]:
    return [WordAnnotation(phrase=word, english=f"<{word}>", kind=kind) for word in words]


def _covered(text: str, spans: list[Span]) -> list[str]:
    return [text[span.start : span.end] for span in spans]


# --- resolve_spans -------------------------------------------------------------


def test_places_each_word_in_order():
    text = "Mies ojentaa sinulle kirjeen."

    spans = resolve_spans(text, _words("Mies", "ojentaa", "sinulle", "kirjeen"))

    assert _covered(text, spans) == ["Mies", "ojentaa", "sinulle", "kirjeen"]
    assert spans[1] == Span(start=5, end=12, english="<ojentaa>", kind="gloss")


def test_a_repeated_word_resolves_to_its_next_occurrence():
    text = "Kissa näkee kissan, ja kissa juoksee."

    spans = resolve_spans(text, _words("kissa", "kissa"))

    assert [(span.start, span.end) for span in spans] == [(0, 5), (23, 28)]


def test_matches_whole_words_only():
    text = "Kirjeen kirje on tässä."

    (span,) = resolve_spans(text, _words("kirje"))

    assert (span.start, span.end) == (8, 13)


def test_covers_a_fixed_phrase_as_one_span():
    text = "Kiitos paljon, Mikko."

    spans = resolve_spans(text, _words("Kiitos paljon"))

    assert _covered(text, spans) == ["Kiitos paljon"]


def test_covers_words_translated_together_next_to_single_words():
    text = "Minulla on avain, mutta en tiedä, missä ovi on."

    spans = resolve_spans(text, _words("Minulla on", "avain", "en tiedä", "missä", "ovi"))

    assert _covered(text, spans) == ["Minulla on", "avain", "en tiedä", "missä", "ovi"]


def test_a_phrase_matches_whatever_spacing_the_message_has():
    text = "Sinun  täytyy\nlähteä."

    (span,) = resolve_spans(text, _words("Sinun täytyy"))

    assert text[span.start : span.end] == "Sinun  täytyy"


def test_keeps_phrases_that_contain_basic_words():
    text = "Talossa ei ole ketään."

    assert _covered(text, resolve_spans(text, _words("ei ole"))) == ["ei ole"]


def test_a_phrase_must_be_whole_words():
    with pytest.raises(AnnotationMismatch):
        resolve_spans("Minulla onkin avain.", _words("Minulla on"))


def test_ignores_case_but_covers_the_text_as_written():
    text = "Avaatko kirjeen?"

    spans = resolve_spans(text, _words("avaatko"))

    assert _covered(text, spans) == ["Avaatko"]


def test_drops_basic_words_unless_they_are_help():
    text = "Hän on kotona ja sinä olet täällä."

    assert _covered(text, resolve_spans(text, _words("Hän", "on", "kotona", "ja"))) == [
        "kotona"
    ]
    assert _covered(text, resolve_spans(text, _words("sinä", kind="help"))) == ["sinä"]


def test_keeps_inflected_forms_of_basic_words():
    text = "Hän antaa sinulle kirjeen."

    assert _covered(text, resolve_spans(text, _words("sinulle"))) == ["sinulle"]


def test_keeps_the_kind_of_each_word():
    text = "Avaatko vahasinetin?"
    words = _words("Avaatko") + _words("vahasinetin", kind="help")

    assert [span.kind for span in resolve_spans(text, words)] == ["gloss", "help"]


def test_rejects_a_word_that_is_neither_gloss_nor_help():
    with pytest.raises(ValidationError):
        WordAnnotation(phrase="kirjeen", english="the letter", kind="both")


@pytest.mark.parametrize(
    "words",
    [
        ["kirjettä"],  # Not in the message.
        ["kirjeen", "Avaatko"],  # Out of order.
        ["kirjeen", "kirjeen"],  # Only there once.
        ["Avaatko sen"],  # Not next to each other.
        ["   "],  # Blank.
    ],
)
def test_raises_for_a_word_it_cannot_place(words):
    with pytest.raises(AnnotationMismatch):
        resolve_spans("Avaatko kirjeen?", _words(*words))


# --- translator ----------------------------------------------------------------

COMPLETE = "Mies ojentaa sinulle kirjeen. Avaatko sen?"


def _story_state(**overrides) -> dict:
    state = {
        "messages_english": [AIMessage(content="A man hands you a letter. Do you open it?")],
        "translation": Translation(translation="Mies ojentaa sinulle kirjeen. Avaatko sen?"),
        "story_states": STORY_STATES,
        "current_story_state": 1,
        "story_complete": False,
        "ending": "",
    }
    state.update(overrides)
    return state


def _patch_gemini(monkeypatch, schema, llm) -> None:
    monkeypatch.setattr(
        language,
        "_structured_llm",
        lambda requested, level, model=None: llm if requested is schema else None,
    )


def _llm(*results) -> MagicMock:
    llm = MagicMock()
    llm.invoke.side_effect = results
    return llm


def test_translator_stores_plain_finnish_with_quotes_unescaped(monkeypatch):
    llm = _llm(Translation(translation=' Hän sanoo: \\"Lähde nyt.\\" '))
    _patch_gemini(monkeypatch, Translation, llm)

    update = translator(
        _story_state(messages_english=[AIMessage(content='He says: "Leave now."')])
    )

    assert update["translation"] == Translation(translation='Hän sanoo: "Lähde nyt."')
    assert update["messages"] == [AIMessage(content='Hän sanoo: "Lähde nyt."')]
    # The turn is complete only once the message is annotated.
    assert "pending_advance" not in update


def test_translator_is_given_only_the_english_message_as_json(monkeypatch):
    llm = _llm(Translation(translation=COMPLETE))
    _patch_gemini(monkeypatch, Translation, llm)

    translator(_story_state())

    (messages,) = llm.invoke.call_args.args
    assert isinstance(messages[-1], HumanMessage)
    assert json.loads(messages[-1].content) == {
        "english": "A man hands you a letter. Do you open it?"
    }
    assert len(messages) == 2


def _patch_translators(monkeypatch, *translations) -> list[str]:
    """Return each translation in turn, and record the model asked for each."""
    models = []
    llm = _llm(*(Translation(translation=text) for text in translations))

    def build(schema, level, model=None):
        assert schema is Translation
        models.append(model)
        return llm

    monkeypatch.setattr(language, "_structured_llm", build)
    return models


def test_translator_accepts_a_complete_translation_first_time(monkeypatch):
    models = _patch_translators(monkeypatch, COMPLETE)

    assert translator(_story_state())["translation"].translation == COMPLETE
    assert models == [language.TRANSLATOR_MODEL]


def test_translator_retries_when_only_the_question_is_translated(monkeypatch):
    models = _patch_translators(monkeypatch, "Avaatko sen?", COMPLETE)

    update = translator(_story_state())

    assert update["translation"].translation == COMPLETE
    assert update["messages"] == [AIMessage(content=COMPLETE)]
    assert models == [language.TRANSLATOR_MODEL] * 2


def test_translator_falls_back_to_the_larger_model(monkeypatch):
    models = _patch_translators(monkeypatch, "Avaatko sen?", "...", COMPLETE)

    assert translator(_story_state())["translation"].translation == COMPLETE
    assert models == [language.TRANSLATOR_MODEL, language.TRANSLATOR_MODEL, language.MODEL]


def test_translator_uses_the_longest_translation_when_all_are_short(monkeypatch, caplog):
    _patch_translators(monkeypatch, "...", "Avaatko sen?", "Avaatko?")

    assert translator(_story_state())["translation"].translation == "Avaatko sen?"
    assert "the longest one is shown" in caplog.text


@pytest.mark.parametrize(
    ("english", "finnish", "incomplete"),
    [
        # Stored on 2026-12-22: only the closing question was translated.
        (
            "You are thinking about whether Mika can reach the lanterns from where he "
            "is. Mika is still up on the roof with you, and the lanterns are now down "
            "in the back room below. Do you ask Mika if he will light the lanterns?",
            "Sytytätkö sinä lyhdyt?",
            True,
        ),
        # Complete, though Finnish needs fewer characters.
        ("Do you find the woman?", "Etsitkö naisen?", False),
        (
            "You want to start climbing right away. The rope in your hands is still wet "
            "and slippery from the rain. Would you wait for the rain to stop first?",
            "Haluat aloittaa kiipeilyn heti. Köysi käsissäsi on vielä märkä ja liukas "
            "sateesta. Odottaisitko, että sade lakkaa ensin?",
            False,
        ),
    ],
)
def test_recognises_incomplete_translations(english, finnish, incomplete):
    assert language._looks_incomplete(english, finnish) is incomplete


# --- annotator -----------------------------------------------------------------

FINNISH = "Mies ojentaa sinulle kirjeen. Avaatko sen?"


def test_annotator_returns_spans_and_hints(monkeypatch):
    llm = _llm(AnnotatorOutput(annotations=_words("ojentaa", "kirjeen"), hints=HINTS))
    _patch_gemini(monkeypatch, AnnotatorOutput, llm)

    update = annotator(_story_state())

    assert _covered(FINNISH, update["annotation"].spans) == ["ojentaa", "kirjeen"]
    assert update["annotation"].hints == HINTS
    assert update["pending_advance"] is False


def test_annotator_is_given_both_texts_and_the_story_context(monkeypatch):
    llm = _llm(AnnotatorOutput(annotations=[], hints=HINTS))
    _patch_gemini(monkeypatch, AnnotatorOutput, llm)

    annotator(_story_state())

    (messages,) = llm.invoke.call_args.args
    assert "Open the letter" in messages[1].content
    assert '"finnish": "Mies ojentaa sinulle kirjeen. Avaatko sen?"' in messages[2].content
    assert '"english": "A man hands you a letter. Do you open it?"' in messages[2].content


def test_annotator_retries_a_word_it_cannot_place(monkeypatch):
    llm = _llm(
        AnnotatorOutput(annotations=_words("kirjettä"), hints=HINTS),
        AnnotatorOutput(annotations=_words("kirjeen"), hints=HINTS),
    )
    _patch_gemini(monkeypatch, AnnotatorOutput, llm)

    update = annotator(_story_state())

    assert _covered(FINNISH, update["annotation"].spans) == ["kirjeen"]
    assert llm.invoke.call_count == 2


def test_annotator_shows_the_message_plain_when_it_keeps_failing(monkeypatch):
    llm = _llm(RuntimeError("model failed"), RuntimeError("model failed again"))
    _patch_gemini(monkeypatch, AnnotatorOutput, llm)

    update = annotator(_story_state())

    assert update["annotation"] == Annotation(spans=[], hints=[])
    assert update["pending_advance"] is False
    assert llm.invoke.call_count == language.ANNOTATOR_ATTEMPTS


# --- the Tutor response --------------------------------------------------------


def _graph_values(**overrides) -> dict:
    values = {
        "translation": Translation(translation="Avaatko kirjeen?"),
        "messages_english": [AIMessage(content="Do you open the letter?")],
        "story_states": STORY_STATES,
        "current_story_state": 1,
        "story_complete": False,
    }
    values.update(overrides)
    return values


def test_response_carries_the_annotations_and_hints():
    annotation = Annotation(
        spans=[Span(start=8, end=15, english="the letter", kind="help")], hints=HINTS
    )

    response = tutor_agent._tutor_response(_graph_values(annotation=annotation))

    assert response["message"] == "Avaatko kirjeen?"
    assert response["annotations"] == [
        {"start": 8, "end": 15, "english": "the letter", "kind": "help"}
    ]
    assert response["hints"] == [hint.model_dump(mode="json") for hint in HINTS]


def test_response_for_a_message_written_before_annotations_is_legacy():
    legacy = "Avaatko[[do you open]] kirjeen[[the letter]]?"

    response = tutor_agent._tutor_response(
        _graph_values(translation=Translation(translation=legacy))
    )

    assert response["message"] == legacy
    assert response["annotations"] is None
    assert response["hints"] == []
