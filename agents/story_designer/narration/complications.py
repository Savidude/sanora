"""Pacing of complications across the story.

Without pacing, the narrator adds a new, unrelated complication every turn and the story
turns into a pile of loose problems. Instead, the story is split into arcs of
COMPLICATION_TURNS turns. The first arc develops the problem from the opening scene; every
later arc introduces one complication, develops it, and brings it to a turning point before
the next one starts. Every complication is an obstacle to the main goal of the opening, so
the story stays one story instead of a series of unrelated episodes.

The complication for each arc is chosen once, when the story starts, and stored in the
story state. Each turn then looks up its arc from the turn number, so every narrator
candidate in a turn works on the same complication.
"""

import random

# Turns spent on each complication: introduce it, develop it, bring it to a turning point.
COMPLICATION_TURNS = 4

# Complication types, kept general on purpose so the narrator fills in the details from the
# story itself.
COMPLICATIONS = (
    "someone the user's character trusts changes their mind or wants something different",
    "time pressure: something has to happen very soon",
    "a misunderstanding between two people",
    "a plan goes wrong in a small, realistic way",
    "someone asks the user's character for an urgent favour",
    "the weather, traffic, noise, or a crowd gets in the way",
    "the user's character makes a mistake and has to fix it",
    "two people want opposite things and both ask for help",
    "good news that creates a new problem",
    "a person already in the story arrives with their own goal",
    "someone tells a small lie and the user's character notices",
    "the user's character has to choose between helping two different people",
    "something breaks or runs out at a bad moment",
    "a character already in the story reveals a feeling or a wish they kept quiet",
    "someone gets the wrong idea about the user's character",
    "a person who could help is not available, and someone unexpected steps in",
)

OPENING_PROBLEM_DIRECTION = (
    "Develop the problem from the opening scene. Do not add a new problem yet: make the "
    "situation harder, raise the stakes, or reveal something new about it."
)
# Every complication must stand in the way of the main goal from the opening scene. Without
# this, each arc becomes its own episode and the opening's goal is forgotten until the ending.
INTRODUCE_DIRECTION = (
    "Introduce a new complication of this kind: {complication}. It must make the main goal "
    "from the opening scene harder to reach, and it must grow out of the people and places "
    "already in the story. A new person may appear if the complication needs someone with "
    "a job nobody in the story has."
)
DEVELOP_DIRECTION = (
    "Keep developing the current complication ({complication}). Make it harder or reveal "
    "something about it, and show how it puts the main goal from the opening scene at risk. "
    "Do not add another problem."
)
TURNING_POINT_DIRECTION = (
    "Bring the current complication ({complication}) to a turning point this turn: it is "
    "solved, or it changes the situation in a clear way. The change must be real: do not "
    "replace the problem with a new requirement of the same kind. Show what this means for "
    "the main goal from the opening scene. Do not add another problem."
)


def plan_complications(arcs: int, rng: random.Random | None = None) -> list[str]:
    """Choose a different complication for each arc after the opening arc."""
    rng = rng or random.Random()
    count = min(arcs, len(COMPLICATIONS))
    return rng.sample(COMPLICATIONS, count)


def story_direction(complication_plan: list[str], turn_count: int) -> str:
    """Return the narrator's story direction for the turn after *turn_count* completed turns.

    The first arc develops the opening's own problem. Later arcs use the planned
    complications in order, and cycle through the plan if the story outlives it.
    """
    arc, step = divmod(turn_count, COMPLICATION_TURNS)
    if arc == 0 or not complication_plan:
        return OPENING_PROBLEM_DIRECTION

    complication = complication_plan[(arc - 1) % len(complication_plan)]
    if step == 0:
        template = INTRODUCE_DIRECTION
    elif step == COMPLICATION_TURNS - 1:
        template = TURNING_POINT_DIRECTION
    else:
        template = DEVELOP_DIRECTION
    return template.format(complication=complication)
