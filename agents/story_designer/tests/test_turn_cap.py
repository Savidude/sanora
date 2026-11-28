"""Tests for the maximum story turn cap."""

from story_designer.models.content import PhraseAnalysis
from story_designer.models.progress import GrammarConceptProgress, Progress
from story_designer.nodes.aggregator import aggregator
from story_designer.nodes.orchestration import check_ending
from story_designer.nodes.util import get_max_story_turns, get_wind_down_turn_limit


def _progress_with_many_unidentified_concepts() -> Progress:
    """Progress with enough unidentified concepts that grammar coverage never triggers wind-down."""
    return Progress(
        grammar_concept_progress=[
            GrammarConceptProgress(grammar_concept_code=f"concept_{i}")
            for i in range(20)
        ],
        word_category_progress=[],
    )


def _state(**overrides) -> dict:
    state = {
        "story_lines": [],
        "progress": _progress_with_many_unidentified_concepts(),
        "pending_analyses": PhraseAnalysis(),
        "turn_count": 0,
        "wind_down": False,
        "wind_down_turns": 0,
    }
    state.update(overrides)
    return state


def test_check_ending_wraps_at_max_turns_without_wind_down():
    """The story is wrapped once the turn cap is hit, even if wind-down never started."""
    state = _state(turn_count=get_max_story_turns(), wind_down=False)
    assert check_ending(state) == "wrap_story"


def test_check_ending_continues_below_max_turns():
    """Below the cap and without a completed wind-down, the narrator is fanned out again."""
    state = _state(turn_count=get_max_story_turns() - 1, wind_down=False)
    result = check_ending(state)
    assert isinstance(result, list)
    assert all(send.node == "narrator_variation" for send in result)


def test_aggregator_starts_wind_down_when_turn_budget_runs_out():
    """Wind-down starts on the first turn of the final WIND_DOWN_TURN_LIMIT turns."""
    first_wind_down_turn = get_max_story_turns() - get_wind_down_turn_limit() + 1

    before = aggregator(_state(turn_count=first_wind_down_turn - 2))
    assert before["wind_down"] is False

    at = aggregator(_state(turn_count=first_wind_down_turn - 1))
    assert at["wind_down"] is True


def test_story_wraps_exactly_at_max_turns_when_grammar_never_covered():
    """Simulate the per-turn state updates and check the story ends at the cap."""
    state = _state()

    for _ in range(get_max_story_turns() + 10):
        # aggregator and protagonist_turn run in the same superstep
        state.update(aggregator(state))
        state["turn_count"] += 1
        # summarizer
        if state["wind_down"]:
            state["wind_down_turns"] += 1

        if check_ending(state) == "wrap_story":
            break

    assert state["turn_count"] == get_max_story_turns()
    assert state["wind_down_turns"] == get_wind_down_turn_limit()
