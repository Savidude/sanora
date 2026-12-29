"""Builds the summarizer node that generates a concise summary of the latest turn in the story."""

from pathlib import Path

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import SystemMessage, HumanMessage
from sanora_contracts import StoryTurnSummary

from ..models.facts import StoryFacts, TurnUpdate
from ..narration.story_facts import MAX_FACTS, format_story_facts, merge_story_facts
from ..state import StoryState
from ..characters import NARRATOR, PROTAGONIST
from ..characters import LlmModel


def _build_story_so_far(
    story_lines: list[str], turn_summaries: dict[int, StoryTurnSummary]
) -> str:

    # Find the last narrator and protagonist lines
    last_narrator = next(
        (
            line
            for line in reversed(story_lines)
            if line.startswith(f"{NARRATOR.name}:")
        ),
        None,
    )
    last_protagonist = next(
        (
            line
            for line in reversed(story_lines)
            if line.startswith(f"{PROTAGONIST.name}:")
        ),
        None,
    )

    previous_context = ""
    if turn_summaries:
        history_lines = []
        for turn, summary in sorted(turn_summaries.items()):
            history_lines.append(
                f"Turn {turn}:\n"
                f"Event: {summary.event}\n"
                f"Protagonist decision: {summary.protagonist_decision}"
            )
        if history_lines:
            history = "\n".join(history_lines)
            previous_context = f"Story so far:\n{history}\n\n"

    opening = _opening(story_lines)
    opening_context = f"Opening scene:\n{opening}\n\n" if opening else ""
    content = (
        f"{opening_context}{previous_context}"
        f"Latest turn:\n{last_narrator}\n{last_protagonist}"
    )
    return content


def _opening(story_lines: list[str]) -> str:
    """The opening scene, which initialise_story stores as the first line: '--- … ---'."""
    if story_lines and story_lines[0].startswith("---"):
        return story_lines[0].strip("- \n")
    return ""


# Haiku's thinking counts toward this limit, so it is far above the length of the answer.
MAX_TOKENS = 8192
# A wrong fact carries into every later turn, and nobody waits for this call.
EFFORT = "high"

PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "summarizer_prompt.md"


def _system_prompt() -> str:
    """The summarizer prompt, read on every call like the other prompts."""
    return PROMPT_PATH.read_text(encoding="utf-8").replace("<MAX_FACTS>", str(MAX_FACTS))


def _format_previous_facts(story_facts: StoryFacts | None) -> str:
    return (
        "Story facts so far:\n"
        + (format_story_facts(story_facts) or "None yet.")
        + "\n\n"
    )


def summarizer(state: StoryState) -> dict:
    """Summarize the latest turn and update the story facts.

    One Haiku call returns both the turn summary and the updated story facts. The facts are
    merged with the previous ones in code (see narration/story_facts.py), so roles stay fixed
    and nobody drops out of the cast.
    """

    llm = (
        ChatAnthropic(
            model=LlmModel.ANTHROPIC_CLAUDE_HAIKU_5_5.value,
            max_tokens=MAX_TOKENS,
            output_config={"effort": EFFORT},
        )
        # Function calling would force a tool call, and Haiku skips thinking for those.
        .with_structured_output(TurnUpdate, method="json_schema")
        .with_retry(stop_after_attempt=3)
    )

    story_lines = state.get("story_lines", [])
    current_story = state.get("turn_summaries") or {}
    previous_facts = state.get("story_facts")

    messages = [
        SystemMessage(content=_system_prompt()),
        HumanMessage(
            content=_format_previous_facts(previous_facts)
            + _build_story_so_far(story_lines, current_story)
        ),
    ]

    update: TurnUpdate = llm.invoke(messages)

    updated_turn_summaries = dict[int, StoryTurnSummary](current_story)
    updated_turn_summaries[state.get("turn_count", 0)] = StoryTurnSummary(
        event=update.event, protagonist_decision=update.protagonist_decision
    )

    return {
        "turn_summaries": updated_turn_summaries,
        "story_facts": merge_story_facts(previous_facts, update.story_facts),
    }
