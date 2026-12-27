"""Which level a learner's total XP reaches. Plain calculation, no AWS calls.

Levels are never stored, so changing the curve changes every learner's level at once,
and making it harder demotes people.
"""

from math import isqrt

# Going from level N to N + 1 costs N times this, so each level costs more.
XP_PER_LEVEL_STEP = 50


def xp_to_reach(level: int) -> int:
    """Return the total XP at which a level starts; level 1 starts at 0."""
    return XP_PER_LEVEL_STEP * level * (level - 1) // 2


def xp_for_next_level(level: int) -> int:
    """Return the XP needed to go from the start of a level to the next one."""
    return XP_PER_LEVEL_STEP * level


def level_for(total_xp: int) -> int:
    """Return the highest level whose starting XP the total reaches."""
    # Solves xp_to_reach(level) <= total_xp, in integers so boundaries are exact.
    return (1 + isqrt(1 + 8 * total_xp // XP_PER_LEVEL_STEP)) // 2
