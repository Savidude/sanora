"""Epilogue node: the narrator's final line that brings the story to a conclusion."""

from pathlib import Path

from common.logger import get_logger
from langchain_aws import ChatBedrockConverse

from ..characters import NARRATOR, PROTAGONIST, build_messages_for_character
from ..state import StoryState
from ..narration.decisions import past_decisions_for_prompt
from ..narration.leaked_reasoning import invoke_narrator
from ..narration.story_facts import story_facts_for_prompt
from .consistency_checker import find_problems
from .narrator import retry_note

logger = get_logger(__name__)

EPILOGUE_PROMPT_PATH = (
    Path(__file__).parent.parent / "prompts" / "narrator_epilogue_prompt.md"
)
EPILOGUE_TEMPERATURE = 0.5
EPILOGUE_TURN_NOTE = (
    "The user's character has taken their final action. Write the ending of the "
    "story now. Do not ask a question."
)
EPILOGUE_CHECK_LABEL = "NEW NARRATOR DRAFT (the ending, after your last decision)"


def _write_ending(state: StoryState, problems: list[str] | None = None) -> str:
    """Write the ending; *problems* are the mistakes in a previous attempt, if there was one."""
    llm = ChatBedrockConverse(
        model_id=NARRATOR.model,
        max_tokens=NARRATOR.max_tokens,
        temperature=EPILOGUE_TEMPERATURE,
    )
    note = EPILOGUE_TURN_NOTE
    if problems:
        note = f"{note}\n\n{retry_note(problems)}"

    messages = build_messages_for_character(
        story_lines=state.get("story_lines", []),
        speaker_name=NARRATOR.name,
        other_name=PROTAGONIST.name,
        system_prompt=EPILOGUE_PROMPT_PATH.read_text(encoding="utf-8")
        .replace("<STORY_FACTS>", story_facts_for_prompt(state.get("story_facts")))
        .replace(
            "<PAST_DECISIONS>", past_decisions_for_prompt(state.get("turn_summaries"))
        ),
        turn_note=note,
    )
    return invoke_narrator(llm, messages, purpose="epilogue")


def narrator_epilogue(state: StoryState) -> dict:
    """Have the narrator write the ending of the story, so that the narrator always gets the
    last word after the protagonist's final action.

    The epilogue is not analysed for grammar concepts and is not part of the turn summaries:
    it is stored separately as ``ending``. If the narrator fails to produce an ending, the
    story is wrapped up without one rather than failing the whole run.

    An ending that contradicts the story is written once more with its problems listed, and
    the attempt with fewer problems is used.
    """
    ending = _write_ending(state)

    if not ending:
        logger.error("Narrator failed to produce an epilogue; wrapping up without one")
        return {"ending": ""}

    problems = find_problems(state, ending, label=EPILOGUE_CHECK_LABEL)
    if problems:
        second = _write_ending(state, problems)
        if second:
            second_problems = find_problems(state, second, label=EPILOGUE_CHECK_LABEL)
            if len(second_problems) <= len(problems):
                ending, problems = second, second_problems

    return {
        "story_lines": list(state.get("story_lines", []))
        + [f"{NARRATOR.name}: {ending}"],
        "ending": ending,
        "ending_problems": problems,
    }
