"""Contains nodes responsible for orchestrating the agents in the Story Designer."""

from langchain_aws import ChatBedrockConverse
from langchain_core.messages import HumanMessage, SystemMessage

from ..characters import LlmModel
from ..models.curriculum import Curriculum
from ..models.facts import StoryFacts
from ..models.progress import GrammarConceptProgress, Progress, WordCategoryProgress
from ..state import StoryState
from ..narration.complications import COMPLICATION_TURNS, plan_complications
from .narrator import narrator_fan_out
from ..util import extract_text, get_final_turn, get_max_story_turns

CURRICULUM: Curriculum = Curriculum.load()


def _initialize_progress() -> Progress:
    """Initialise the progress tracking for a story design session, based on the curriculum."""

    grammar_concept_progress = [
        GrammarConceptProgress(grammar_concept_code=gc.code)
        for level in CURRICULUM.levels
        for gc in level.grammar_concepts
    ]
    word_category_progress = [
        WordCategoryProgress(word_category_code=wc.code)
        for level in CURRICULUM.levels
        for wc in level.word_categories
    ]
    return Progress(
        grammar_concept_progress=grammar_concept_progress,
        word_category_progress=word_category_progress,
    )


def initialise_story(state: StoryState) -> dict:  # pylint: disable=unused-argument
    """Initialise the story state."""
    opening = state["story_opening"].strip()
    story_opening = SystemMessage(content=opening)
    return {
        "messages": [story_opening],
        "story_lines": [f"--- {opening} ---"],
        "progress": _initialize_progress(),
        "complication_plan": plan_complications(
            get_max_story_turns() // COMPLICATION_TURNS
        ),
        "story_facts": StoryFacts(),
        "consistency_log": [],
        "draft_feedback": [],
        "reply_log": [],
        "ending_problems": [],
        "wind_down": False,
    }


def check_ending(state: StoryState) -> str | list:
    """Decide whether the story should end, and either route to the narrator's epilogue or
    fan out to the narrator for the next turn.

    The story ends once the final turn has been played: the last wind-down turn, or the
    maximum number of turns, whichever comes first. The cap applies regardless of grammar
    coverage or wind-down progress. The epilogue does not count toward the cap.
    """
    if state.get("turn_count", 0) >= get_final_turn(state):
        return "narrator_epilogue"

    return narrator_fan_out(state)


def clean_title(raw: str) -> str:
    """Strip the quotation marks and Markdown the title model adds despite being told not to."""
    return raw.strip().strip("*#").strip().strip('"\'“”‘’').strip()


def wrap_story(state: StoryState) -> dict:
    """Wrap up the story by compiling the story and generating a title from its summaries and
    ending."""
    lines = state.get("story_lines", [])
    formatted = "\n\n".join(lines)

    turn_summaries = state.get("turn_summaries", {})
    summary_text = "\n\n".join(
        f"Turn {turn}:\n"
        f"Event: {summary.event}\n"
        f"Protagonist decision: {summary.protagonist_decision}"
        for turn, summary in sorted(turn_summaries.items())
    )
    if not summary_text:
        summary_text = "No turn summaries are available."

    ending = state.get("ending", "")
    if ending:
        summary_text = f"{summary_text}\n\nEnding:\n{ending}"

    title_llm = ChatBedrockConverse(
        model_id=LlmModel.AMAZON_NOVA_MICRO,
        max_tokens=64,
    )
    title_response = title_llm.invoke(
        [
            SystemMessage(
                content=(
                    "You are a creative story title generator. "
                    "Create one concise, evocative title based on all the supplied "
                    "turn summaries and the ending. Return only the title, without "
                    "quotation marks, Markdown, or any explanation."
                )
            ),
            HumanMessage(content=summary_text),
        ]
    )
    title = clean_title(extract_text(title_response.content))

    return {"full_story": formatted, "title": title}
