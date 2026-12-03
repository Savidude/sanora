"""Tests for the maximum story turn cap and the wind-down schedule."""

from story_designer.models.content import PhraseAnalysis
from story_designer.models.progress import GrammarConceptProgress, Progress
from story_designer.nodes.aggregator import aggregator
from story_designer.nodes.orchestration import check_ending
from story_designer.util import (
    get_max_story_turns,
    get_min_story_turns,
    get_turns_remaining,
    get_wind_down_turn_limit,
)


def _progress(unidentified: int = 20) -> Progress:
    """Progress with the given number of unidentified grammar concepts."""
    return Progress(
        grammar_concept_progress=[
            GrammarConceptProgress(grammar_concept_code=f"concept_{i}")
            for i in range(unidentified)
        ],
        word_category_progress=[],
    )


def _state(**overrides) -> dict:
    state = {
        "story_lines": [],
        "progress": _progress(),
        "pending_analyses": PhraseAnalysis(),
        "turn_count": 0,
        "wind_down": False,
    }
    state.update(overrides)
    return state


def _simulate_story(state: dict) -> tuple[dict, list[int], list[int]]:
    """Play turns the way the graph does until check_ending routes to the epilogue.

    Returns the final state, the turns played in wind-down mode, and the turns-remaining
    count the narrator saw on each wind-down turn.
    """
    wind_down_turns: list[int] = []
    turns_remaining_seen: list[int] = []

    for _ in range(get_max_story_turns() + 10):
        current_turn = state["turn_count"] + 1
        # narrator / protagonist: wind-down mode is read at the start of the turn
        if state.get("wind_down"):
            wind_down_turns.append(current_turn)
            turns_remaining_seen.append(get_turns_remaining(state))

        # aggregator and protagonist_turn run in the same superstep
        state.update(aggregator(state))
        state["turn_count"] += 1

        if check_ending(state) == "narrator_epilogue":
            return state, wind_down_turns, turns_remaining_seen

    raise AssertionError("story never ended")


def test_check_ending_routes_to_epilogue_at_max_turns_without_wind_down():
    """The story ends once the turn cap is hit, even if wind-down never started."""
    state = _state(turn_count=get_max_story_turns(), wind_down=False)
    assert check_ending(state) == "narrator_epilogue"


def test_check_ending_continues_below_max_turns():
    """Below the cap and outside wind-down, the narrator is fanned out again."""
    state = _state(turn_count=get_max_story_turns() - 1, wind_down=False)
    result = check_ending(state)
    assert isinstance(result, list)
    assert all(send.node == "narrator_variation" for send in result)


def test_check_ending_routes_to_epilogue_after_wind_down_phase():
    """The story ends after the last wind-down turn has been played."""
    limit = get_wind_down_turn_limit()
    state = _state(wind_down=True, wind_down_start_turn=4, turn_count=4 + limit - 2)
    assert isinstance(check_ending(state), list)

    state["turn_count"] = 4 + limit - 1
    assert check_ending(state) == "narrator_epilogue"


def test_aggregator_starts_wind_down_from_next_turn_when_budget_runs_out():
    """Wind-down is scheduled so the final WIND_DOWN_TURN_LIMIT turns are all wind-down turns."""
    first_wind_down_turn = get_max_story_turns() - get_wind_down_turn_limit() + 1

    # Aggregator of the turn two before the first wind-down turn: not yet.
    before = aggregator(_state(turn_count=first_wind_down_turn - 3))
    assert "wind_down" not in before

    # Aggregator of the turn just before the first wind-down turn.
    at = aggregator(_state(turn_count=first_wind_down_turn - 2))
    assert at["wind_down"] is True
    assert at["wind_down_start_turn"] == first_wind_down_turn


def test_aggregator_does_not_reschedule_wind_down():
    """Once wind-down has started, its start turn is never moved."""
    result = aggregator(_state(wind_down=True, wind_down_start_turn=7, turn_count=10))
    assert "wind_down" not in result
    assert "wind_down_start_turn" not in result


def test_story_ends_exactly_at_max_turns_when_grammar_never_covered():
    """Without grammar coverage, the story plays the full wind-down and ends at the cap."""
    state, wind_down_turns, turns_remaining = _simulate_story(_state())

    max_turns = get_max_story_turns()
    limit = get_wind_down_turn_limit()
    assert state["turn_count"] == max_turns
    assert wind_down_turns == list(range(max_turns - limit + 1, max_turns + 1))
    assert turns_remaining == list(range(limit, 0, -1))


def test_story_ends_after_full_wind_down_when_grammar_covered_early():
    """When grammar coverage is reached early, the story still runs to the minimum length:
    wind-down is scheduled so its last turn lands exactly on the minimum, every wind-down
    turn is played in wind-down mode, and the countdown reaches the final turn."""
    # Zero unidentified concepts: coverage is reached at the end of turn 1.
    state, wind_down_turns, turns_remaining = _simulate_story(
        _state(progress=_progress(unidentified=0))
    )

    min_turns = get_min_story_turns()
    limit = get_wind_down_turn_limit()
    assert state["turn_count"] == min_turns
    assert wind_down_turns == list(range(min_turns - limit + 1, min_turns + 1))
    assert turns_remaining == list(range(limit, 0, -1))


def test_story_ends_after_coverage_once_past_the_minimum(monkeypatch):
    """Past the minimum length, coverage starts wind-down straight away."""
    monkeypatch.setenv("MIN_STORY_TURNS", "3")
    state, wind_down_turns, _ = _simulate_story(_state(progress=_progress(unidentified=0)))

    limit = get_wind_down_turn_limit()
    assert wind_down_turns == list(range(2, 2 + limit))
    assert state["turn_count"] == 1 + limit


def test_min_story_turns_never_exceeds_max(monkeypatch):
    monkeypatch.setenv("MIN_STORY_TURNS", "99")
    assert get_min_story_turns() == get_max_story_turns()
