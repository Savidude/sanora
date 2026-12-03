"""Utility functions for the Story Designer nodes"""

import os

from .models.progress import GrammarConceptProgress, WordCategoryProgress

DEFAULT_MAX_STORY_TURNS = 30
DEFAULT_MIN_STORY_TURNS = 15


def get_max_story_turns() -> int:
    """Hard upper bound on the number of turns (narrator + protagonist exchanges) in a story."""
    return int(os.getenv("MAX_STORY_TURNS", str(DEFAULT_MAX_STORY_TURNS)))


def get_min_story_turns() -> int:
    """Lower bound on the number of turns before the epilogue.

    Grammar coverage alone does not end the story before this: wind-down starts no earlier
    than needed for its last turn to land on this turn. Never above the maximum.
    """
    min_turns = int(os.getenv("MIN_STORY_TURNS", str(DEFAULT_MIN_STORY_TURNS)))
    return min(min_turns, get_max_story_turns())


def get_wind_down_turn_limit() -> int:
    """Number of turns the story spends winding down before it is wrapped up."""
    return int(os.getenv("WIND_DOWN_TURN_LIMIT"))


def get_final_turn(state: dict) -> int:
    """Return the last turn (1-indexed) that will be played before the epilogue.

    Outside wind-down this is the hard turn cap. During wind-down it is the last turn of the
    wind-down phase, never beyond the cap.
    """
    max_turns = get_max_story_turns()
    if not state.get("wind_down", False):
        return max_turns

    start_turn = state.get("wind_down_start_turn") or state.get("turn_count", 0) + 1
    return min(start_turn + get_wind_down_turn_limit() - 1, max_turns)


def get_turns_remaining(state: dict) -> int:
    """Number of turns left, including the turn currently being played.

    Must be called before the protagonist increments ``turn_count`` for the current turn, i.e. by
    the narrator and the protagonist, which both see ``turn_count`` as the number of completed turns.
    """
    return max(get_final_turn(state) - state.get("turn_count", 0), 0)


def generate_grammar_concept_lines(
    unidentified_concepts: list[GrammarConceptProgress],
) -> list[str]:
    """Generate formatted strings for unidentified grammar concepts."""
    from .nodes.orchestration import CURRICULUM

    lookup = CURRICULUM.grammar_concept_lookup
    return [
        f"- {concept.code}: {concept.description}"
        for gc in unidentified_concepts
        if (concept := lookup.get(gc.grammar_concept_code))
    ]


def generate_word_category_lines(categories: list[WordCategoryProgress]) -> list[str]:
    """Generate formatted strings for least identified word categories."""
    from .nodes.orchestration import CURRICULUM

    lookup = CURRICULUM.word_category_lookup
    return [
        f"- {category.code}: {category.description}"
        for wc in categories
        if (category := lookup.get(wc.word_category_code))
    ]


def extract_text(content) -> str:
    """Extract text from the model response content."""
    if isinstance(content, str):
        return content
    parts = []
    for block in content:
        if not isinstance(block, dict):
            parts.append(str(block))
            continue
        if "reasoning_content" in block:
            continue  # skip CoT on purpose
        parts.append(block.get("text", ""))
    return "".join(parts)
