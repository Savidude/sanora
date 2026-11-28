"""Contains nodes required for the functioning of the narrator agent"""

from pathlib import Path
from common.logger import get_logger

from langchain_aws import ChatBedrockConverse
from langgraph.types import Send

from ..characters import NARRATOR, PROTAGONIST, build_messages_for_character
from ..state import StoryState
from .util import extract_text, generate_grammar_concept_lines, get_turns_remaining

logger = get_logger(__name__)

PROMPTS_DIR = Path(__file__).parent.parent / "prompts"

# Temperatures used to explore multiple candidates while building the story.
STORY_TEMPERATURES = [0.2, 0.5, 0.9]
# During wind-down a single candidate is generated, since candidates are no longer ranked
# on grammar coverage.
WIND_DOWN_TEMPERATURE = 0.5


def _build_system_prompt_for_narrator(state: StoryState) -> str:
    """Build the system prompt for the narrator.

    While building the story, the prompt pushes the story forward and lists the grammar
    concepts that have not been used yet. During wind-down, those instructions are replaced
    with instructions to close the story, and no grammar concepts are listed.
    """
    template = (PROMPTS_DIR / "narrator_prompt_template.md").read_text(encoding="utf-8")

    if state.get("wind_down", False):
        mode_instructions = (PROMPTS_DIR / "narrator_wind_down_mode.md").read_text(
            encoding="utf-8"
        )
    else:
        unidentified_grammar_concepts = state[
            "progress"
        ].get_unidentified_grammar_concepts()
        grammar_concept_lines = generate_grammar_concept_lines(
            unidentified_grammar_concepts
        )
        mode_instructions = (
            (PROMPTS_DIR / "narrator_story_mode.md")
            .read_text(encoding="utf-8")
            .replace("<GRAMMAR_CONCEPTS>", "\n".join(grammar_concept_lines))
        )

    return template.replace("<MODE_INSTRUCTIONS>", mode_instructions.strip())


def _build_turn_note_for_narrator(state: StoryState) -> str | None:
    """Build the wind-down pacing note for the narrator, if the story is winding down."""
    if not state.get("wind_down", False):
        return None

    turns_remaining = get_turns_remaining(state)
    if turns_remaining <= 1:
        return (
            "This is the final turn before the ending. Bring the main conflict to its "
            "last moment and ask the user for one final action that closes the story."
        )
    return (
        f"The story ends in {turns_remaining} turns, including this one. Do not add "
        "anything new. Move the story toward its resolution."
    )


def narrator_variation(state: StoryState) -> dict:
    """Build the history of the story for the narrator's turn, invoke the narrator's LLM to
    generate a new story line, and return it as a candidate for the next story line.
    """
    temperature = state.get("_temperature", 0.9)
    llm = ChatBedrockConverse(
        model_id=NARRATOR.model, max_tokens=NARRATOR.max_tokens, temperature=temperature
    )

    messages = build_messages_for_character(
        story_lines=state.get("story_lines", []),
        speaker_name=NARRATOR.name,
        other_name=PROTAGONIST.name,
        system_prompt=_build_system_prompt_for_narrator(state),
        turn_note=_build_turn_note_for_narrator(state),
    )

    text = ""
    # Sometimes the LLM might return an empty response, so we retry a few times before giving up
    for _ in range(3):
        response = llm.invoke(messages)
        text = extract_text(response.content).strip()
        if text:
            break
        else:
            logger.warning(
                "Narrator returned an empty response",
                extra={
                    "attempt": _ + 1,
                    "stop_reason": response.response_metadata.get("stopReason"),
                },
            )

    return {"narrator_candidates": [text] if text else []}


def narrator_fan_out(state: StoryState) -> list[Send]:
    """Fan out the narrator's turn by creating multiple variations with different temperatures.
    This allows us to explore a range of possible variations for the next story line to explore
    various grammar concepts and word types.

    During wind-down only one variation is generated: the goal is to close the story, so
    candidates are no longer ranked on grammar coverage.
    """
    temperatures = (
        [WIND_DOWN_TEMPERATURE] if state.get("wind_down", False) else STORY_TEMPERATURES
    )
    return [
        Send("narrator_variation", {**state, "_temperature": t}) for t in temperatures
    ]
