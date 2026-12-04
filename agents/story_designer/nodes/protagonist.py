"""This module defines the protagonist character and their turn logic in the 
story designer agent.
"""

from pathlib import Path
from common.logger import get_logger

from langchain_aws import ChatBedrockConverse
from ..characters import NARRATOR, PROTAGONIST, build_messages_for_character
from ..state import StoryState
from ..narration.story_facts import story_facts_for_prompt
from ..util import extract_text, get_turns_remaining

logger = get_logger(__name__)

PROMPTS_DIR = Path(__file__).parent.parent / "prompts"


def _get_system_prompt_for_protagonist(state: StoryState) -> str:
    """Return the system prompt for the protagonist.

    While building the story, the protagonist is asked to make interesting choices. During
    wind-down, it is instead asked to help resolve the story.
    """
    template = (PROMPTS_DIR / "protagonist_prompt.md").read_text(encoding="utf-8")
    mode_file = (
        "protagonist_wind_down_mode.md"
        if state.get("wind_down", False)
        else "protagonist_story_mode.md"
    )
    mode_instructions = (PROMPTS_DIR / mode_file).read_text(encoding="utf-8")
    return template.replace("<MODE_INSTRUCTIONS>", mode_instructions.strip()).replace(
        "<STORY_FACTS>", story_facts_for_prompt(state.get("story_facts"))
    )


def _build_turn_note_for_protagonist(state: StoryState) -> str | None:
    """Build the wind-down pacing note for the protagonist, if the story is winding down."""
    if not state.get("wind_down", False):
        return None

    turns_remaining = get_turns_remaining(state)
    if turns_remaining <= 1:
        return (
            "This is your final action in the story. Make a choice that brings the "
            "story to a close."
        )
    return (
        f"The story ends in {turns_remaining} turns, including this one. Make a "
        "choice that helps resolve the situation."
    )


def protagonist_turn(state: StoryState) -> dict:
    """Build the history of the story for the protagonist's turn, invoke the protagonist's LLM to
    generate a new story line, and return it as part of the updated story lines.
    """

    llm = ChatBedrockConverse(
        model_id=PROTAGONIST.model, max_tokens=PROTAGONIST.max_tokens
    )

    messages = build_messages_for_character(
        story_lines=state.get("story_lines", []),
        speaker_name=PROTAGONIST.name,
        other_name=NARRATOR.name,
        system_prompt=_get_system_prompt_for_protagonist(state),
        turn_note=_build_turn_note_for_protagonist(state),
    )

    raw_text = ""
    # Sometimes the LLM might return an empty response, so we retry a few times before giving up
    for _ in range(3):
        response = llm.invoke(messages)
        raw_text = extract_text(response.content)
        if raw_text.strip():
            break
        else:
            logger.warning(
                "Protagonist returned an empty response",
                extra={
                    "attempt": _ + 1,
                    "stop_reason": response.response_metadata.get("stopReason"),
                },
            )

    if not raw_text.strip():
        raise RuntimeError("Protagonist model returned empty text after 3 attempts")

    display_text = raw_text.strip()
    story_line = f"{PROTAGONIST.name}: {display_text}"
    new_story_lines = list(state.get("story_lines", [])) + [story_line]

    return {
        "story_lines": new_story_lines,
        "turn_count": state.get("turn_count", 0) + 1,
    }
