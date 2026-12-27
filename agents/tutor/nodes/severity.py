"""Judges the learner's message: does it fit the story, and how serious are its mistakes."""

import json
import logging
import os
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

from botocore.config import Config
from langchain_aws import ChatBedrockConverse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables.config import ContextThreadPoolExecutor
from langchain_google_genai import ChatGoogleGenerativeAI
from sanora_contracts import MessageScore

from ..models import (
    LlmModel,
    RelatednessOutput,
    Review,
    SeverityOutput,
    TutorModel,
)
from ..state import TutorState
from .conversation import latest_turn

logger = logging.getLogger(__name__)

MODEL = "gemini-3.8-flash"
RELATEDNESS_MODEL = TutorModel(model=LlmModel.OPENAI_GPT_OSS_120B, max_tokens=2048)
# The turn ends once both this node and the annotator are done, so a slow call is
# given up on rather than retried. Gemini rejects a deadline under 10 seconds.
TIMEOUT_SECONDS = 10

_PROMPTS = Path(__file__).parent.parent / "prompts"


@cache
def _severity_llm():
    """Build the severity model once and reuse it across turns.

    Built lazily because the AgentCore entrypoint loads GEMINI_API_KEY after
    importing the graph. A missing key raises here, and is not cached.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY environment variable is not set")

    return ChatGoogleGenerativeAI(
        model=MODEL,
        api_key=api_key,
        temperature=0,
        max_tokens=2048,
        thinking_level="low",
        timeout=TIMEOUT_SECONDS,
        max_retries=1,
    ).with_structured_output(SeverityOutput, method="json_schema")


@cache
def _relatedness_llm():
    """Build the relatedness model once and reuse it across turns."""
    return ChatBedrockConverse(
        model_id=RELATEDNESS_MODEL.model,
        max_tokens=RELATEDNESS_MODEL.max_tokens,
        temperature=0,
        additional_model_request_fields={"reasoning_effort": "low"},
        config=Config(
            read_timeout=TIMEOUT_SECONDS, retries={"total_max_attempts": 1}
        ),
    ).with_structured_output(RelatednessOutput, method="json_schema")


def severity(state: TutorState) -> dict:
    """Score the reviewed message, for the points the learner earns.

    `severity` is 0 when the message is correct, without asking a model, else 1
    (slip) to 5 (lost). `is_related` is whether the message responds to the story.
    There is no score when there is no reviewed message, as on the story's first
    message. A value that could not be judged is None: the story never waits on or
    fails over this node.
    """
    review = state.get("response_review")
    if review is None:
        return {"message_score": None}

    # Two calls, because judging both in one prompt made the severity too lenient.
    # The context-aware executor keeps both calls in the turn's trace.
    with ContextThreadPoolExecutor(max_workers=2) as executor:
        related = executor.submit(_is_related, state)
        mistakes = executor.submit(_mistake_severity, state, review)
        return {
            "message_score": MessageScore(
                severity=mistakes.result(), is_related=related.result()
            )
        }


def _mistake_severity(state: TutorState, review: Review) -> int | None:
    """Return 0 for a correct message, else the model's score, or None if it failed."""
    if review.is_correct:
        return 0
    output = _ask(
        _severity_llm,
        "severity.md",
        {
            **_exchange(state),
            "review": review.model_dump(mode="json", include={"error_details"}),
        },
    )
    return output.severity if output is not None else None


def _is_related(state: TutorState) -> bool | None:
    """Return whether the message responds to the story, or None if judging failed."""
    output = _ask(
        _relatedness_llm,
        "relatedness.md",
        {
            **_exchange(state),
            # Without the reviewer's English, garbled replies are taken as unrelated.
            "learner_message_english": latest_turn(state["messages_english"])[-1].content,
        },
    )
    return output.is_related if output is not None else None


def _exchange(state: TutorState) -> dict:
    """Return the learner's message and the story message it answered."""
    story_message = latest_turn(state["messages_english"])[0]
    return {
        "story_message": (
            story_message.content if isinstance(story_message, AIMessage) else None
        ),
        "learner_message": latest_turn(state["messages"])[-1].content,
    }


def _ask(build_llm: Callable, prompt: str, data: dict) -> Any:
    """Ask a model one question about the message, or return None if that fails."""
    try:
        return build_llm().invoke(
            [
                SystemMessage(content=(_PROMPTS / prompt).read_text(encoding="utf-8")),
                HumanMessage(content=json.dumps(data, ensure_ascii=False)),
            ]
        )
    except Exception:
        logger.warning("Scoring the learner's message failed", exc_info=True)
        return None
