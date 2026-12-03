"""Implementation of the aggregator node for the story designer"""

import os

from ..state import StoryState
from ..models.content import PhraseAnalysis
from ..models.progress import Progress
from ..util import (
    get_max_story_turns,
    get_min_story_turns,
    get_wind_down_turn_limit,
)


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

    update: dict = {
        "progress": progress,
        "pending_analyses": PhraseAnalysis(),
    }
    if state.get("wind_down", False):
        return update

    # The aggregator runs alongside the protagonist at the end of a turn, so the turn
    # being played is turn_count + 1 and wind-down takes effect from the turn after it.
    # This way both the narrator and the protagonist play every wind-down turn in
    # wind-down mode.
    next_turn = state.get("turn_count", 0) + 2

    # Start winding down early enough that the full wind-down phase fits within the
    # maximum number of turns.
    turn_budget_reached = next_turn > get_max_story_turns() - get_wind_down_turn_limit()

    # Grammar coverage only ends the story once it is long enough: the last wind-down turn
    # must land on or after the minimum story length.
    long_enough = next_turn + get_wind_down_turn_limit() - 1 >= get_min_story_turns()

    if (grammar_coverage_reached and long_enough) or turn_budget_reached:
        update["wind_down"] = True
        update["wind_down_start_turn"] = next_turn
    return update
