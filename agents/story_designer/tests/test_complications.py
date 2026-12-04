"""Tests for pacing one complication across several turns."""

import random

from story_designer.narration.complications import (
    COMPLICATION_TURNS,
    COMPLICATIONS,
    OPENING_PROBLEM_DIRECTION,
    plan_complications,
    story_direction,
)
from story_designer.nodes.narrator import narrator_fan_out
from story_designer.nodes.orchestration import initialise_story
from story_designer.util import get_max_story_turns

PLAN = ["a misunderstanding between two people", "good news that creates a new problem"]


def test_plan_uses_different_complications():
    plan = plan_complications(5, random.Random(0))
    assert len(plan) == 5
    assert len(set(plan)) == 5
    assert set(plan) <= set(COMPLICATIONS)


def test_plan_never_asks_for_more_than_exist():
    assert len(plan_complications(100)) == len(COMPLICATIONS)


def test_first_arc_develops_the_openings_problem():
    for turn_count in range(COMPLICATION_TURNS):
        assert story_direction(PLAN, turn_count) == OPENING_PROBLEM_DIRECTION


def test_each_arc_introduces_develops_and_resolves_one_complication():
    directions = [
        story_direction(PLAN, t)
        for t in range(COMPLICATION_TURNS, 2 * COMPLICATION_TURNS)
    ]

    assert all(PLAN[0] in d for d in directions)
    assert directions[0].startswith("Introduce a new complication")
    assert all(d.startswith("Keep developing") for d in directions[1:-1])
    assert directions[-1].startswith("Bring the current complication")


def test_next_arc_moves_to_the_next_complication():
    assert PLAN[1] in story_direction(PLAN, 2 * COMPLICATION_TURNS)


def test_plan_cycles_if_the_story_outlives_it():
    assert PLAN[0] in story_direction(PLAN, 3 * COMPLICATION_TURNS)


def test_empty_plan_falls_back_to_the_opening_problem():
    assert story_direction([], 2 * COMPLICATION_TURNS) == OPENING_PROBLEM_DIRECTION


def test_story_starts_with_a_plan_for_every_arc():
    state = initialise_story({"story_opening": "A quiet train station at night."})
    assert len(state["complication_plan"]) == get_max_story_turns() // COMPLICATION_TURNS


def test_all_candidates_in_a_turn_share_the_same_direction():
    state = initialise_story({"story_opening": "A quiet train station at night."})
    state.update({"story_lines": [], "turn_count": COMPLICATION_TURNS + 1, "wind_down": False})

    sends = narrator_fan_out(state)

    assert {"_complication"} & set(sends[0].arg) == set()
    plans = {tuple(send.arg["complication_plan"]) for send in sends}
    assert len(plans) == 1


def test_every_complication_step_points_back_to_the_opening_goal():
    for turn_count in range(COMPLICATION_TURNS, 2 * COMPLICATION_TURNS):
        assert "main goal from the opening scene" in story_direction(PLAN, turn_count)


def test_title_quotes_and_markdown_are_removed():
    from story_designer.nodes.orchestration import clean_title

    assert clean_title('"Snowbound Journey to a New Beginning"') == "Snowbound Journey to a New Beginning"
    assert clean_title("**“The Last Bus”**\n") == "The Last Bus"
    assert clean_title("Tom's Cake") == "Tom's Cake"
