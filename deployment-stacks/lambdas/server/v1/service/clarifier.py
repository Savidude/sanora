"""Answers a learner's questions about the feedback the Tutor gave them."""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from functools import cache
from typing import Any

import boto3
from google import genai
from google.genai import types

from exceptions import ClarificationError

logger = logging.getLogger(__name__)

MODEL = "gemini-3.8-flash"
# Leaves headroom inside the 100 second Lambda and API Gateway timeouts.
REQUEST_TIMEOUT_MS = 80_000

SYSTEM_PROMPT = """\
You are a Finnish language tutor. A learner is practising Finnish through a \
short story. You asked them a question, they answered in Finnish, and you gave \
them the review below. They now have a follow-up question about that feedback.

Answer the learner's question using the exchange and review as context.
- Answer in English, and show Finnish examples where they help.
- Explain the grammar or vocabulary behind the point they ask about, not just \
the rule's name.
- Stay consistent with the review. If the learner's question shows the review \
was wrong or incomplete, say so plainly rather than defending it.
- Be concise. Do not repeat the whole review back to them.
- If the question is unrelated to this exchange or to Finnish, say you can only \
help with the feedback and with Finnish.

<question_asked_to_the_learner>
{question}
</question_asked_to_the_learner>

<learners_finnish_response>
{response}
</learners_finnish_response>

<review_of_the_response>
{review}
</review_of_the_response>
"""


@dataclass(frozen=True)
class ClarificationContext:
    """The reviewed exchange a learner is asking about."""

    tutor_question: str
    user_response: str
    review: dict[str, Any]


def build_system_prompt(context: ClarificationContext) -> str:
    """Render the system prompt for the exchange the learner is asking about."""
    values = {
        "question": context.tutor_question,
        "response": context.user_response,
        "review": json.dumps(context.review, ensure_ascii=False, indent=2),
    }
    # One pass, so a placeholder typed into the learner's text is never expanded.
    return re.sub(
        r"\{(question|response|review)\}",
        lambda match: values[match.group(1)],
        SYSTEM_PROMPT,
    )


def _read_api_key_secret(secret_id: str) -> str:
    """Read the Gemini API key, stored as plaintext or as a JSON object."""
    client = boto3.client("secretsmanager", region_name="eu-central-1")
    secret_string = client.get_secret_value(SecretId=secret_id).get("SecretString")
    if not secret_string:
        raise ClarificationError("The Gemini API key secret has no value")

    try:
        secret_value = json.loads(secret_string)
    except json.JSONDecodeError:
        return secret_string
    if not isinstance(secret_value, dict):
        raise ClarificationError(
            "The Gemini API key secret must be plaintext or a JSON object"
        )

    api_key = secret_value.get("GEMINI_API_KEY") or secret_value.get("api_key")
    if not api_key:
        raise ClarificationError(
            "The Gemini API key secret must contain GEMINI_API_KEY or api_key"
        )
    return api_key


@cache
def _gemini_client() -> genai.Client:
    """Build the Gemini client once per warm Lambda container.

    Local development can set GEMINI_API_KEY directly; in AWS the key is read
    from the Secrets Manager secret named by GEMINI_API_KEY_SECRET_NAME.
    Failures are not cached, so a transient error does not stick.
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        secret_id = os.getenv("GEMINI_API_KEY_SECRET_NAME")
        if not secret_id:
            raise ClarificationError("The Gemini API key is not configured")
        try:
            api_key = _read_api_key_secret(secret_id)
        except ClarificationError:
            raise
        except Exception as error:
            raise ClarificationError("Failed to read the Gemini API key") from error

    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_MS),
    )


def clarify(context: ClarificationContext, question: str) -> str:
    """Answer the learner's `question` about the reviewed exchange in `context`."""
    client = _gemini_client()
    try:
        response = client.models.generate_content(
            model=MODEL,
            contents=question,
            config=types.GenerateContentConfig(
                system_instruction=build_system_prompt(context),
                thinking_config=types.ThinkingConfig(
                    thinking_level=types.ThinkingLevel.HIGH
                ),
            ),
        )
    except Exception as error:
        logger.exception("Gemini clarification request failed")
        raise ClarificationError("Failed to get a clarification") from error

    # `text` is None when the model returned no text part (e.g. it was blocked).
    answer = (response.text or "").strip()
    if not answer:
        raise ClarificationError("The clarification came back empty")
    return answer
