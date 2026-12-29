"""Defines the characters that play in the story."""

import os
from enum import Enum
from pydantic import BaseModel

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage


class LlmModel(str, Enum):
    """Enum for supported LLM models that play the role of characters"""

    OPENAI_GPT_OSS_20B = "openai.gpt-oss-20b-1:0"
    OPENAI_GPT_OSS_120B = "openai.gpt-oss-120b-1:0"
    QWEN3_235B = "qwen.qwen3-235b-a22b-2507-v1:0"
    AMAZON_NOVA_MICRO = "eu.amazon.nova-micro-v1:0"
    # Called through the Anthropic API, not Bedrock.
    ANTHROPIC_CLAUDE_HAIKU_5_5 = "claude-haiku-5-5"


class Character(BaseModel):
    """A character in the story."""

    name: str
    # A Bedrock model ID. Usually one of LlmModel, but the narrator's can be overridden.
    model: str
    max_tokens: int = 64


def build_messages_for_character(
    story_lines: list[str],
    speaker_name: str,
    other_name: str,
    system_prompt: str,
    turn_note: str | None = None,
) -> list:
    """Build a history of messages for a character's turn based on the current story lines.
    Previous messages sent by the character are portrayed as AI messages, while messages from
    the other character are portrayed as human messages.

    That is, if the speaker is the Narrator, then its messages are AIMessage and the Protagonist's
    messages are HumanMessage, and vice versa if the speaker is the Protagonist.

    This ensures that the character's LLM receives the correct conversational context to generate
    its next turn, while also keeping the system prompt separate and consistent. This is
    essentially "ticking" each LLM into thinking that it is talking to a human.

    If a turn note is given (e.g. wind-down pacing), it is appended as the final HumanMessage,
    wrapped as a "[Story direction: ...]" note. Bedrock Converse hoists every SystemMessage into a
    single system block regardless of position, so a trailing SystemMessage would not stay next to
    the latest turn. A HumanMessage does.
    """

    messages = [SystemMessage(content=system_prompt)]

    # story_lines[0] is the opening scene — add as human context
    if story_lines:
        messages.append(SystemMessage(content=story_lines[0]))

    for line in story_lines[1:]:
        if line.startswith(f"{speaker_name}:"):
            content = line[len(f"{speaker_name}:") :].strip()
            messages.append(AIMessage(content=content))
        elif line.startswith(f"{other_name}:"):
            content = line[len(f"{other_name}:") :].strip()
            messages.append(HumanMessage(content=content))

    if turn_note:
        messages.append(HumanMessage(content=f"[Story direction: {turn_note}]"))
    return messages


PROTAGONIST = Character(
    name="Protagonist",
    # gpt-oss-120b: asked again after a passive reply ("I'll stay and watch"), Nova Micro gave
    # the same reply, where gpt-oss-120b chose something to do.
    model=LlmModel.OPENAI_GPT_OSS_120B,
    # Its reasoning counts toward this limit, so it is far above the length of a reply.
    max_tokens=2048,
)

NARRATOR = Character(
    name="Narrator",
    # gpt-oss-120b: compared with 20b on the same openings, it contradicted the story half as
    # often and wrote more vivid, coherent lines at the same length, for about the same time.
    # NARRATOR_MODEL_ID lets evaluations compare narrator models without a code change.
    model=os.environ.get("NARRATOR_MODEL_ID", LlmModel.OPENAI_GPT_OSS_120B.value),
    max_tokens=2048,
)
