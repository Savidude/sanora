"""Scores how serious the mistakes in the learner's message are."""

import json
import logging
import os
from functools import cache
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from ..models import SeverityOutput
from ..state import TutorState
from .conversation import latest_turn

logger = logging.getLogger(__name__)

MODEL = "gemini-3.8-flash"
# The turn ends once both this node and the annotator are done, so a slow call is
# given up on rather than retried. Gemini rejects a deadline under 10 seconds.
TIMEOUT_SECONDS = 10

_PROMPT = Path(__file__).parent.parent / "prompts" / "severity.md"


@cache
def _severity_llm():
    """Build the scoring model once and reuse it across turns.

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


def severity(state: TutorState) -> dict:
    """Score the reviewed message: 0 when it is correct, else 1 (slip) to 5 (lost).

    The score is None when there is no reviewed message, as on the story's first
    message, or when scoring fails: the story never waits on or fails over it.
    """
    review = state.get("response_review")
    if review is None:
        return {"severity": None}
    if review.is_correct:
        return {"severity": 0}

    try:
        story_message = latest_turn(state["messages_english"])[0]
        learner_message = latest_turn(state["messages"])[-1]
        output = _severity_llm().invoke(
            [
                SystemMessage(content=_PROMPT.read_text(encoding="utf-8")),
                HumanMessage(
                    content=json.dumps(
                        {
                            "story_message": (
                                story_message.content
                                if isinstance(story_message, AIMessage)
                                else None
                            ),
                            "learner_message": learner_message.content,
                            "review": review.model_dump(
                                mode="json", include={"error_details"}
                            ),
                        },
                        ensure_ascii=False,
                    )
                ),
            ]
        )
        return {"severity": output.severity}
    except Exception:
        logger.warning("Scoring the learner's mistake failed", exc_info=True)
        return {"severity": None}
