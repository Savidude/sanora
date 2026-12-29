"""Consistency checker node: checks each narrator draft against the story so far.

The narrator is shown the story facts, but nothing makes it respect them, and the decider used
to pick drafts on grammar alone, so a draft that contradicted the story could win. This node
reads each draft in parallel with the inspector and says whether it fits; the decider then
prefers drafts that do. The epilogue and the protagonist's replies are checked with the same
code (find_problems), called from their own nodes.
"""

import re
from difflib import SequenceMatcher
from pathlib import Path

from common.logger import get_logger
from langchain_aws import ChatBedrockConverse
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import Send
from pydantic import BaseModel

from ..characters import LlmModel
from ..models.consistency import ConsistencyVerdict, DraftCheck, Problem, ReplyProblem
from ..narration.decisions import past_decisions_for_prompt
from ..narration.story_facts import story_facts_for_prompt
from ..state import StoryState

logger = get_logger(__name__)

PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "consistency_checker_prompt.md"

# Compared on lines from real stories, Haiku 4.5 flagged half of the lines that were fine
# (plot surprises counted as contradictions), and gpt-oss-120b sometimes returned no verdict.
# Qwen3 235B caught the real problems with fewer false alarms.
CHECKER_MODEL = LlmModel.QWEN3_235B

# Story lines shown besides the facts: the last few turns, where most contradictions are.
RECENT_LINES = 8

# Share of a quote's words that must be found, in order, in the text it claims to come from.
# The model sometimes changes a word or the punctuation when it copies.
QUOTE_MATCH = 0.8


def _normalise(text: str) -> str:
    text = text.casefold()
    for curly, straight in (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"')):
        text = text.replace(curly, straight)
    text = re.sub(r"[\"'.,!?;:]", "", text)
    return " ".join(text.split())


def _is_quoted_from(quote: str, text: str) -> bool:
    """Whether *quote* (mostly) appears word for word in *text*.

    Compares words, not characters, in a window of the text about as long as the quote, so a
    changed or missing word still matches but scattered common words ("the", "you") do not.
    """
    quote_words, text_words = _normalise(quote).split(), _normalise(text).split()
    if not quote_words:
        return False
    if " ".join(quote_words) in " ".join(text_words):
        return True
    window = len(quote_words) + 2
    for start in range(max(1, len(text_words) - window + 1)):
        matcher = SequenceMatcher(
            None, quote_words, text_words[start : start + window], autojunk=False
        )
        matched = sum(block.size for block in matcher.get_matching_blocks())
        if matched >= QUOTE_MATCH * len(quote_words):
            return True
    return False


def _has_evidence(problem: Problem | ReplyProblem, draft: str, context: str) -> bool:
    """Keep a problem only if both of its quotes are real.

    The checker model tends to invent problems: "the story never said Alex has tools", or a
    chain of "this implies…". A real contradiction can be shown with two quotes, so a problem
    whose quotes cannot be found is dropped.
    """
    if not _is_quoted_from(problem.draft_says, draft):
        return False
    if problem.kind == "narrator_voice":
        return True
    return _is_quoted_from(problem.earlier_said, context)


def _describe(problem: Problem | ReplyProblem) -> str:
    if problem.kind == "narrator_voice":
        return f'[{problem.kind}] {problem.explanation} (draft: "{problem.draft_says}")'
    return (
        f'[{problem.kind}] {problem.explanation} (draft: "{problem.draft_says}"; '
        f'earlier: "{problem.earlier_said}")'
    )


def _build_context(state: StoryState) -> str:
    """Everything the checker may quote as 'earlier'.

    The decisions cover the whole story, so a decision made more than RECENT_LINES ago can
    still be checked.
    """
    story_lines = state.get("story_lines", [])
    opening = story_lines[0].strip("- \n") if story_lines else ""
    recent = "\n".join(story_lines[1:][-RECENT_LINES:]) or "(The story has just started.)"
    return (
        f"OPENING SCENE:\n{opening}\n\n"
        f"PEOPLE AND FACTS:\n{story_facts_for_prompt(state.get('story_facts'))}\n\n"
        "YOUR DECISIONS SO FAR:\n"
        f"{past_decisions_for_prompt(state.get('turn_summaries'))}\n\n"
        f"MOST RECENT TURNS:\n{recent}"
    )


def consistency_checker_fan_out(state: StoryState) -> list[Send]:
    """Send each narrator draft to the consistency checker."""
    return [
        Send("consistency_checker", {**state, "_candidate_text": c})
        for c in state.get("narrator_candidates", [])
    ]


def find_problems(
    state: StoryState,
    text: str,
    label: str = "NEW NARRATOR DRAFT",
    prompt_path: Path = PROMPT_PATH,
    verdict_type: type[BaseModel] = ConsistencyVerdict,
) -> list[str]:
    """Check *text* against the story so far and describe each problem that has evidence.

    A check that fails (an error, or an answer that does not parse) must not fail the story,
    so the text then counts as having no problems.
    """
    context = _build_context(state)
    llm = (
        ChatBedrockConverse(model_id=CHECKER_MODEL, max_tokens=2048)
        .with_structured_output(verdict_type, method="function_calling")
        .with_retry(stop_after_attempt=3)
    )

    try:
        verdict = llm.invoke(
            [
                SystemMessage(content=prompt_path.read_text(encoding="utf-8")),
                HumanMessage(content=f"{context}\n\n{label}:\n{text}"),
            ]
        )
    except Exception:  # pylint: disable=broad-exception-caught
        logger.exception("Consistency check failed; treating the text as unchecked")
        return []
    if verdict is None:
        logger.warning("Consistency check gave no verdict; treating the text as unchecked")
        return []

    problems, dropped = [], []
    for problem in verdict.problems:
        (problems if _has_evidence(problem, text, context) else dropped).append(
            _describe(problem)
        )
    if dropped:
        logger.info("Dropped consistency problems without evidence", extra={"dropped": dropped})
    if problems:
        logger.info("Draft has consistency problems", extra={"problems": problems})
    return problems


def consistency_checker(state: StoryState) -> dict:
    """Check one narrator draft against the story so far."""
    draft = state.get("_candidate_text", "")
    problems = find_problems(state, draft)
    return {
        "consistency_results": [
            DraftCheck(content=draft, consistent=not problems, problems=problems)
        ]
    }
