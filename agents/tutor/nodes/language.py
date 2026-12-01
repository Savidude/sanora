import json
import os
import re
from functools import cache
from pathlib import Path
from typing import Literal

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from ..models import Review, Translation
from ..state import TutorState, story_state_to_dict
from .conversation import latest_turn

MODEL = "gemini-3.8-flash"
# The translator is mostly mechanical, so it runs on the smaller, faster model.
# There is no 3.8 flash-lite; 3.5 is the newest lite model the API key lists.
TRANSLATOR_MODEL = "gemini-3.5-flash-lite"


ThinkingLevel = Literal["minimal", "low", "medium", "high"]


@cache
def _structured_llm(
    schema: type[Review] | type[Translation],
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
    prompt_path = Path(__file__).parent.parent / "prompts" / "reviewer.md"
    return prompt_path.read_text(encoding="utf-8")


_WORD_GLOSS = re.compile(r"\[\[.*?\]\]")
_PHRASE_GLOSS = re.compile(r"\s*\([^)]*\)")


def _strip_glosses(text: str) -> str:
    """Remove the English hints (`word[[gloss]]` and `(phrase)`) from a story message.

    The reviewer only needs the Finnish the learner saw; the inline English
    makes the input harder to read and invites extra reasoning.
    """
    return _PHRASE_GLOSS.sub("", _WORD_GLOSS.sub("", text))


def _get_latest_turn_messages(state: TutorState) -> list[BaseMessage]:
    """Return the latest Finnish assistant message and the user's response to it."""
    try:
        turn = latest_turn(state.get("messages", []))
    except ValueError as error:
        raise ValueError("Reviewer requires a latest human message") from error

    return [
        (
            AIMessage(content=_strip_glosses(message.content))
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
        raise ValueError("Translator requires the current story state") from error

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


def translator(state: TutorState) -> dict:
    """Translate the facilitator's latest English message into Finnish."""
    latest_english_message = next(
        (
            message
            for message in reversed(state.get("messages_english", []))
            if isinstance(message, AIMessage)
        ),
        None,
    )
    if latest_english_message is None:
        raise ValueError("Translator requires an English facilitator message")

    hint_context = _get_hint_context(state)

    prompt_path = Path(__file__).parent.parent / "prompts" / "translator.md"
    system_prompt = prompt_path.read_text(encoding="utf-8")
    llm = _structured_llm(Translation, "high", TRANSLATOR_MODEL)
    translation = llm.invoke(
        [
            SystemMessage(content=system_prompt),
            SystemMessage(content=hint_context),
            HumanMessage(content=latest_english_message.content),
        ]
    )

    print(translation.model_dump_json())
    return {
        "translation": translation,
        "messages": [AIMessage(content=translation.translation)],
        # The story message for the turn exists now, so the turn is complete.
        "pending_advance": False,
    }
