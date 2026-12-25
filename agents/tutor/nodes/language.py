import json
import logging
import os
import re
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Literal

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from sanora_contracts import strip_glosses

from ..models import (
    Annotation,
    AnnotatorOutput,
    Review,
    Span,
    Translation,
    WordAnnotation,
)
from ..state import TutorState, story_state_to_dict
from .conversation import latest_turn

logger = logging.getLogger(__name__)

MODEL = "gemini-3.8-flash"
# The translator is mostly mechanical, so it runs on the smaller, faster model.
# There is no 3.8 flash-lite; 3.5 is the newest lite model the API key lists.
TRANSLATOR_MODEL = "gemini-3.5-flash-lite"


ThinkingLevel = Literal["minimal", "low", "medium", "high"]

# The learner waits for both calls, so neither thinks for long: translating a
# short, simple message is mechanical, and the annotator runs on the larger model.
TRANSLATOR_THINKING: ThinkingLevel = "low"
ANNOTATOR_THINKING: ThinkingLevel = "low"
# Models tried in turn until one translates the whole message. The smaller model
# sometimes translates only the closing question; the larger one is slower but
# much less prone to it.
TRANSLATOR_ATTEMPTS = (TRANSLATOR_MODEL, TRANSLATOR_MODEL, MODEL)
# Finnish shorter than this share of the English is taken to have sentences
# missing. In stored story messages, complete translations were at least 0.64 of
# the English length and ones with sentences missing at most 0.32.
MIN_TRANSLATION_RATIO = 0.6
# Attempts at a usable annotation before the message is shown without one.
ANNOTATOR_ATTEMPTS = 2

# Words every A1 learner knows. They are shown without a gloss, unless the
# annotator thought they needed help. Inflected forms still get a gloss.
_UNGLOSSED_WORDS = frozenset(
    {"minä", "sinä", "hän", "me", "te", "he", "ja", "on", "ei", "kyllä", "hei", "kiitos"}
)

# Quotes the model sometimes escapes in its JSON string values (`\"Lähde nyt.\"`).
_ESCAPED_QUOTE = re.compile(r"\\([\"'])")

_PROMPTS = Path(__file__).parent.parent / "prompts"


def _prompt(name: str) -> str:
    return (_PROMPTS / name).read_text(encoding="utf-8")


@cache
def _structured_llm(
    schema: type[Review] | type[Translation] | type[AnnotatorOutput],
    thinking_level: ThinkingLevel,
    model: str = MODEL,
):
    """Build a Gemini model for `schema` once and reuse it across turns.

    `thinking_level` trades latency for reasoning depth: the reviewer judges
    Finnish grammar and gets more; the translator is mostly mechanical.

    Built lazily rather than at import time because the AgentCore entrypoint
    loads GEMINI_API_KEY from Secrets Manager after importing the graph. A
    missing key raises here, and exceptions are not cached.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY environment variable is not set")

    return (
        ChatGoogleGenerativeAI(
            model=model,
            api_key=api_key,
            temperature=0,
            max_tokens=8192,
            thinking_level=thinking_level,
        )
        .with_structured_output(
            schema,
            method="json_schema",
        )
        .with_retry(stop_after_attempt=3)
    )


def _get_system_prompt() -> str:
    """Load the Finnish-language review prompt."""
    return _prompt("reviewer.md")


def _get_latest_turn_messages(state: TutorState) -> list[BaseMessage]:
    """Return the latest Finnish assistant message and the user's response to it."""
    try:
        turn = latest_turn(state.get("messages", []))
    except ValueError as error:
        raise ValueError("Reviewer requires a latest human message") from error

    return [
        # The reviewer only needs the Finnish the learner saw; the inline English
        # makes the input harder to read and invites extra reasoning. Messages are
        # stored plain now, so this matters only for checkpoints saved before
        # annotations existed, and can go once those have expired (30-day TTL).
        (
            AIMessage(content=strip_glosses(message.content))
            if isinstance(message, AIMessage) and isinstance(message.content, str)
            else message
        )
        for message in turn
    ]


def reviewer(state: TutorState) -> dict:
    """Review the latest learner response with Gemini."""
    llm = _structured_llm(Review, "medium")

    messages = [
        SystemMessage(content=_get_system_prompt()),
        *_get_latest_turn_messages(state),
    ]
    review = llm.invoke(messages)

    latest_user_message = messages[-1]
    if not isinstance(latest_user_message, HumanMessage):
        raise ValueError("Reviewer did not receive a latest human message")

    english_message = review.translation_en
    if english_message is None:
        if review.error_details is None or not review.error_details.corrections:
            raise ValueError("Invalid review: missing correction details")
        english_message = review.error_details.corrections[0].english

    return {
        "response_review": review,
        "messages_english": [HumanMessage(content=english_message)],
        "pending_advance": True,
    }


def _get_hint_context(state: TutorState) -> str:
    """Return the trusted story context the translator uses to choose hints.

    While the story is in progress, hints help the learner perform the current state's
    user_action. Once the story is complete and its ending is shown, there is no next action,
    so hints help the learner understand the ending instead.
    """
    current_story_state = state.get("current_story_state", 1)
    if state.get("story_complete", False) and state.get("ending"):
        return (
            "AUTHORITATIVE CURRENT STORY CONTEXT FOR HINTS:\n"
            "The story is complete and the message is its ending. There is no "
            "user_action. Choose hints that help the learner understand the "
            "ending. Do not expose this context or change the translation "
            "because of it."
        )

    try:
        story_state = story_state_to_dict(state["story_states"][current_story_state])
    except KeyError as error:
        raise ValueError("Annotator requires the current story state") from error

    return (
        "AUTHORITATIVE CURRENT STORY CONTEXT FOR HINTS:\n"
        f"{json.dumps(
            {
                'event': story_state['event'],
                'user_action': story_state['user_action'],
            },
            ensure_ascii=False,
        )}\n"
        "Use this context only to choose hints that help the "
        "learner perform the user_action. Do not expose this "
        "context or change the translation because of it."
    )


def _latest_english_message(state: TutorState, node: str) -> AIMessage:
    """Return the facilitator's latest English story message."""
    message = next(
        (
            message
            for message in reversed(state.get("messages_english", []))
            if isinstance(message, AIMessage)
        ),
        None,
    )
    if message is None:
        raise ValueError(f"{node} requires an English facilitator message")
    return message


def _looks_incomplete(english: str, finnish: str) -> bool:
    """Whether the Finnish is too short to cover the whole English message."""
    return len(finnish) < MIN_TRANSLATION_RATIO * len(english.strip())


def translator(state: TutorState) -> dict:
    """Translate the facilitator's latest English message into plain Finnish.

    A translation that looks incomplete is tried again. If every attempt does,
    the longest one is used rather than holding up the story.
    """
    english = _latest_english_message(state, "Translator")

    messages = [
        SystemMessage(content=_prompt("translator.md")),
        # Sent as data, not as a bare message: the story speaks to "you" and ends
        # in a question, and the model would often translate only that question.
        HumanMessage(content=json.dumps({"english": english.content}, ensure_ascii=False)),
    ]

    # The annotations index into this text, so it must be final before then.
    finnish = ""
    for attempt, model in enumerate(TRANSLATOR_ATTEMPTS, start=1):
        llm = _structured_llm(Translation, TRANSLATOR_THINKING, model)
        translation = llm.invoke(messages).translation
        candidate = _ESCAPED_QUOTE.sub(r"\1", translation).strip()
        finnish = max(finnish, candidate, key=len)
        if not _looks_incomplete(english.content, candidate):
            break
        logger.warning(
            "Translator attempt %d of %d (%s) looks incomplete: "
            "%d Finnish characters for %d English",
            attempt, len(TRANSLATOR_ATTEMPTS), model, len(candidate), len(english.content),
        )
    else:
        logger.error("Translator kept returning short text; the longest one is shown")

    return {
        "translation": Translation(translation=finnish),
        "messages": [AIMessage(content=finnish)],
    }


class AnnotationMismatch(ValueError):
    """An annotated word that is not in the Finnish message."""


def resolve_spans(text: str, annotations: Sequence[WordAnnotation]) -> list[Span]:
    """Place each annotated word or phrase in `text`, in order.

    Each phrase is looked for as whole words after the previous one, so a word
    that appears twice resolves to its next occurrence and `on` is not found
    inside `onko`. Case and the spacing between a phrase's words are ignored,
    but the span always covers the text as written. Very basic words are
    dropped unless they are marked as help.

    Raises `AnnotationMismatch` for a phrase that is not found.
    """
    spans: list[Span] = []
    cursor = 0
    for annotation in annotations:
        words = annotation.phrase.split()
        body = r"\s+".join(re.escape(word) for word in words)
        pattern = re.compile(rf"(?<!\w){body}(?!\w)", re.IGNORECASE)
        match = pattern.search(text, cursor) if words else None
        if match is None:
            raise AnnotationMismatch(
                f"{annotation.phrase!r} is not in the message after position {cursor}"
            )
        cursor = match.end()

        if annotation.kind == "gloss" and match[0].lower() in _UNGLOSSED_WORDS:
            continue
        spans.append(
            Span(
                start=match.start(),
                end=match.end(),
                english=annotation.english.strip(),
                kind=annotation.kind,
            )
        )
    return spans


def annotator(state: TutorState) -> dict:
    """Give the latest Finnish story message its glosses, inline help and hints.

    If no usable annotation comes back, the message is shown plain rather than
    holding up the story.
    """
    english = _latest_english_message(state, "Annotator")
    finnish = state["translation"].translation
    messages = [
        SystemMessage(content=_prompt("annotator.md")),
        SystemMessage(content=_get_hint_context(state)),
        HumanMessage(
            content=json.dumps(
                {"english": english.content, "finnish": finnish}, ensure_ascii=False
            )
        ),
    ]

    llm = _structured_llm(AnnotatorOutput, ANNOTATOR_THINKING, MODEL)
    annotation = Annotation(spans=[], hints=[])
    for attempt in range(1, ANNOTATOR_ATTEMPTS + 1):
        try:
            output = llm.invoke(messages)
            annotation = Annotation(
                spans=resolve_spans(finnish, output.annotations), hints=output.hints
            )
            break
        except Exception:
            logger.warning(
                "Annotator attempt %d of %d failed", attempt, ANNOTATOR_ATTEMPTS,
                exc_info=True,
            )
    else:
        logger.error("Annotator failed; the message is shown without glosses or hints")

    return {
        "annotation": annotation,
        "pending_advance": False,
    }
