"""Tests for the level a learner's total XP reaches."""

import pytest

from v1.models.xp import XpAward, XpTotal
from v1.service.xp.levels import level_for, xp_for_next_level, xp_to_reach


@pytest.mark.parametrize(
    ("total", "number", "into_level", "for_next"),
    [
        (0, 1, 0, 50),  # a new learner
        (49, 1, 49, 50),
        (50, 2, 0, 100),
        (149, 2, 99, 100),
        (150, 3, 0, 150),
        (153, 3, 3, 150),
        (2250, 10, 0, 500),
        (9500, 20, 0, 1000),
    ],
)
def test_the_level_and_progress_follow_from_the_total(
    total, number, into_level, for_next
):
    assert XpTotal(total=total).level.model_dump() == {
        "number": number,
        "xp_into_level": into_level,
        "xp_for_next_level": for_next,
    }


def test_every_level_starts_exactly_where_the_previous_one_ends():
    for level in range(1, 500):
        end = xp_to_reach(level) + xp_for_next_level(level)
        assert end == xp_to_reach(level + 1)
        assert (level_for(end - 1), level_for(end)) == (level, level + 1)


@pytest.mark.parametrize(
    ("earned", "total", "leveled_up"),
    [
        (8, 49, False),
        (8, 50, True),  # lands exactly on the level
        (8, 57, True),
        (8, 58, False),  # was already on it
        (0, 50, False),
    ],
)
def test_leveled_up_only_on_the_message_that_reaches_the_level(
    earned, total, leveled_up
):
    assert XpAward(earned=earned, total=total).leveled_up is leveled_up
