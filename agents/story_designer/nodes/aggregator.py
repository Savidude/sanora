"""Implementation of the aggregator node for the story designer"""

import os

from ..state import StoryState
from ..models.content import PhraseAnalysis
from ..models.progress import Progress
from .util import get_max_story_turns, get_wind_down_turn_limit


def aggregator(state: StoryState) -> dict:
    """Aggregator node to process inspector results, update progress on grammar concepts and word
    categories, and prepare for the next iteration of story line generation.
    """

    analysis = state["pending_analyses"]
    # Work on a copy so the incoming state is never mutated in place.
    progress: Progress = state["progress"].model_copy(deep=True)

    grammar_counts: dict[str, int] = {}
    for gf in analysis.grammar_findings:
        grammar_counts[gf.grammar_concept_code] = (
            grammar_counts.get(gf.grammar_concept_code, 0) + 1
        )

    word_counts: dict[str, int] = {}
    for wf in analysis.word_findings:
        word_counts[wf.word_category_code] = (
            word_counts.get(wf.word_category_code, 0) + 1
        )

    for grammar_concept_code, count in grammar_counts.items():
        progress.update_grammar_concept_progress(grammar_concept_code, count)

    for word_category_code, count in word_counts.items():
        progress.update_word_category_progress(word_category_code, count)

    grammar_coverage_reached = len(
        progress.get_unidentified_grammar_concepts()
    ) < int(os.getenv("WIND_DOWN_GRAMMAR_CONCEPT_THRESHOLD"))

    # Start winding down early enough that the full wind-down phase fits within the
    # maximum number of turns. The aggregator runs alongside the protagonist, so the
    # turn currently being played is turn_count + 1.
    current_turn = state.get("turn_count", 0) + 1
    turn_budget_reached = (
        current_turn > get_max_story_turns() - get_wind_down_turn_limit()
    )

    wind_down = (
        state.get("wind_down", False) or grammar_coverage_reached or turn_budget_reached
    )
    return {
        "progress": progress,
        "pending_analyses": PhraseAnalysis(),
        "wind_down": wind_down,
    }
