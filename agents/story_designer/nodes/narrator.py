"""Contains nodes required for the functioning of the narrator agent"""

import random
from pathlib import Path

from langchain_aws import ChatBedrockConverse
from langgraph.types import Send

from ..characters import NARRATOR, PROTAGONIST, build_messages_for_character
from ..state import StoryState
from ..narration.complications import story_direction
from ..narration.decisions import past_decisions_for_prompt
from ..narration.leaked_reasoning import invoke_narrator
from ..narration.story_facts import story_facts_for_prompt
from ..util import generate_grammar_concept_lines, get_turns_remaining

PROMPTS_DIR = Path(__file__).parent.parent / "prompts"

# Temperatures used to explore multiple candidates while building the story.
STORY_TEMPERATURES = [0.2, 0.5, 0.9]

# Number of not-yet-covered grammar concepts each candidate is asked to focus on. Candidates
# get different focus concepts, so they differ in exactly what the decider scores on. One is
# enough: asking for several per turn makes the narrator squeeze grammar in unnaturally.
GRAMMAR_TARGETS_PER_CANDIDATE = 1


def _assign_grammar_targets(
    concept_codes: list[str], candidates: int, per_candidate: int
) -> list[list[str]]:
    """Split the unused grammar concepts into a focus group for each candidate.

    Groups are disjoint while there are enough concepts. When there are fewer concepts than
    candidates need, the groups are topped up from the remaining concepts so that no candidate
    is left without a focus.
    """
    shuffled = random.sample(concept_codes, len(concept_codes))
    groups = [
        shuffled[i * per_candidate : (i + 1) * per_candidate] for i in range(candidates)
    ]
    for group in groups:
        if shuffled and len(group) < per_candidate:
            extras = [c for c in shuffled if c not in group]
            group.extend(
                random.sample(extras, min(per_candidate - len(group), len(extras)))
            )
    return groups


def _build_grammar_focus(state: StoryState) -> str:
    """Return the grammar section for this candidate, or nothing if it has no focus concept.

    Only the candidate's focus concepts are shown, not the full list of unused ones: the
    inspector checks every line against all unused concepts anyway, so listing them only
    tempts the narrator to cram them in.
    """
    targets = set(state.get("_grammar_targets") or [])
    target_lines = generate_grammar_concept_lines(
        [
            gc
            for gc in state["progress"].get_unidentified_grammar_concepts()
            if gc.grammar_concept_code in targets
        ]
    )
    if not target_lines:
        return ""
    return (
        (PROMPTS_DIR / "narrator_grammar_focus.md")
        .read_text(encoding="utf-8")
        .replace("<GRAMMAR_TARGETS>", "\n".join(target_lines))
    )


def _build_system_prompt_for_narrator(state: StoryState) -> str:
    """Build the system prompt for the narrator.

    While building the story, the prompt pushes the story forward and names the candidate's
    focus grammar concept. During wind-down, those instructions are replaced with instructions
    to close the story, and no grammar concepts are listed.
    """
    template = (PROMPTS_DIR / "narrator_prompt_template.md").read_text(encoding="utf-8")

    if state.get("wind_down", False):
        mode_instructions = (PROMPTS_DIR / "narrator_wind_down_mode.md").read_text(
            encoding="utf-8"
        )
    else:
        mode_instructions = (
            (PROMPTS_DIR / "narrator_story_mode.md")
            .read_text(encoding="utf-8")
            .replace("<GRAMMAR_FOCUS>", _build_grammar_focus(state))
            .replace(
                "<STORY_DIRECTION>",
                story_direction(
                    state.get("complication_plan") or [], state.get("turn_count", 0)
                ),
            )
        )

    return (
        template.replace("<MODE_INSTRUCTIONS>", mode_instructions.strip())
        .replace("<STORY_FACTS>", story_facts_for_prompt(state.get("story_facts")))
        .replace(
            "<PAST_DECISIONS>", past_decisions_for_prompt(state.get("turn_summaries"))
        )
    )


def retry_note(problems: list[str]) -> str:
    """Tell the narrator what was wrong with its last attempt at this text."""
    listed = "\n".join(f"- {problem}" for problem in problems)
    return (
        "Your last attempt had the mistakes below. Write something different that does not "
        f"make them, and never mention them or this note.\n{listed}"
    )


def _build_turn_note_for_narrator(state: StoryState) -> str | None:
    """Build the note for this turn: wind-down pacing, and what was wrong with the last drafts."""
    feedback = state.get("draft_feedback")
    notes = [_build_pacing_note(state), retry_note(feedback) if feedback else None]
    return "\n\n".join(note for note in notes if note) or None


def _build_pacing_note(state: StoryState) -> str | None:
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

    text = invoke_narrator(llm, messages, purpose="story turn")
    return {"narrator_candidates": [text] if text else []}


def narrator_fan_out(state: StoryState) -> list[Send]:
    """Fan out the narrator's turn by creating multiple variations with different temperatures.
    This allows us to explore a range of possible variations for the next story line to explore
    various grammar concepts and word types.

    During wind-down the variations get no grammar focus, since the goal is to close the
    story. There are still several, so that a draft that contradicts the story can be dropped:
    with a single draft, the ending once had the user give up a stone they had just decided
    to keep, although the checker had caught it.
    """
    if state.get("wind_down", False):
        return [
            Send("narrator_variation", {**state, "_temperature": t})
            for t in STORY_TEMPERATURES
        ]

    unused_codes = [
        gc.grammar_concept_code
        for gc in state["progress"].get_unidentified_grammar_concepts()
    ]
    grammar_targets = _assign_grammar_targets(
        unused_codes, len(STORY_TEMPERATURES), GRAMMAR_TARGETS_PER_CANDIDATE
    )
    return [
        Send(
            "narrator_variation",
            {
                **state,
                "_temperature": t,
                "_grammar_targets": targets,
            },
        )
        for t, targets in zip(STORY_TEMPERATURES, grammar_targets)
    ]
