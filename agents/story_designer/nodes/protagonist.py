"""This module defines the protagonist character and their turn logic in the 
story designer agent.
"""

from pathlib import Path
from common.logger import get_logger

from langchain_aws import ChatBedrockConverse
from ..characters import NARRATOR, PROTAGONIST, build_messages_for_character
from ..state import StoryState
from ..models.consistency import ReplyCheck, ReplyVerdict
from ..narration.decisions import past_decisions_for_prompt
from ..narration.story_facts import story_facts_for_prompt
from ..util import extract_text, get_turns_remaining
from .consistency_checker import find_problems

logger = get_logger(__name__)

PROMPTS_DIR = Path(__file__).parent.parent / "prompts"
REPLY_CHECK_PROMPT_PATH = PROMPTS_DIR / "reply_checker_prompt.md"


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
    return (
        template.replace("<MODE_INSTRUCTIONS>", mode_instructions.strip())
        .replace("<STORY_FACTS>", story_facts_for_prompt(state.get("story_facts")))
        .replace(
            "<PAST_DECISIONS>", past_decisions_for_prompt(state.get("turn_summaries"))
        )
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


def _write_reply(state: StoryState, problems: list[str] | None = None) -> str:
    """Write the protagonist's reply, or "" if the model keeps returning nothing.

    *problems* are the mistakes in a previous attempt at this reply, if there was one.
    """
    llm = ChatBedrockConverse(
        model_id=PROTAGONIST.model, max_tokens=PROTAGONIST.max_tokens
    )
    note = _build_turn_note_for_protagonist(state)
    if problems:
        listed = "\n".join(f"- {problem}" for problem in problems)
        retry_note = (
            "Your last attempt at this reply had the mistakes below. Give a different reply "
            "that makes a clear choice and moves the story on. Answer with one short, "
            f"complete sentence, and never mention this note.\n{listed}"
        )
        note = f"{note}\n\n{retry_note}" if note else retry_note

    messages = build_messages_for_character(
        story_lines=state.get("story_lines", []),
        speaker_name=PROTAGONIST.name,
        other_name=NARRATOR.name,
        system_prompt=_get_system_prompt_for_protagonist(state),
        turn_note=note,
    )

    # Sometimes the LLM might return an empty response, so we retry a few times before giving up
    for attempt in range(1, 4):
        response = llm.invoke(messages)
        text = extract_text(response.content).strip()
        if text:
            return text
        logger.warning(
            "Protagonist returned an empty response",
            extra={
                "attempt": attempt,
                "stop_reason": response.response_metadata.get("stopReason"),
            },
        )
    return ""


def _check_reply(state: StoryState, reply: str) -> list[str]:
    """Find out whether the reply stalls, repeats a decision, or reverses one."""
    return find_problems(
        state,
        reply,
        label="NEW REPLY",
        prompt_path=REPLY_CHECK_PROMPT_PATH,
        verdict_type=ReplyVerdict,
    )


def protagonist_turn(state: StoryState) -> dict:
    """Have the protagonist reply to the narrator, and add the reply to the story lines.

    A reply that stalls, repeats or reverses an earlier decision is written once more with its
    problems listed, and the attempt with fewer problems is used.
    """
    reply = _write_reply(state)
    if not reply:
        raise RuntimeError("Protagonist model returned empty text after 3 attempts")

    first_problems = problems = _check_reply(state, reply)
    if first_problems:
        second = _write_reply(state, first_problems)
        if second:
            second_problems = _check_reply(state, second)
            if len(second_problems) <= len(first_problems):
                reply, problems = second, second_problems

    turn = state.get("turn_count", 0) + 1
    return {
        "story_lines": list(state.get("story_lines", []))
        + [f"{PROTAGONIST.name}: {reply}"],
        "turn_count": turn,
        "reply_log": list(state.get("reply_log") or [])
        + [ReplyCheck(turn=turn, problems=first_problems, problems_kept=problems)],
    }
