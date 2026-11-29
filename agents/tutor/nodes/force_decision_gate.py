"""Decide whether the tutor should force the current story decision.

The decision is a deterministic rule rather than an LLM call: the learner gets
a fixed number of nudges toward the expected action, and the next mismatch
completes that action on their behalf so the story never stays stuck.
"""

import os

from langgraph.types import Command

from ..models import FallbackContext
from ..state import TutorState, story_state_to_dict

DEFAULT_NUDGES_BEFORE_FORCE = 2


def _nudges_before_force() -> int:
    """Return how many nudges the learner gets before the action is forced."""
    value = os.getenv("TUTOR_NUDGES_BEFORE_FORCE")
    if value is None:
        return DEFAULT_NUDGES_BEFORE_FORCE

    nudges = int(value)
    if nudges < 1:
        # The first mismatch must always receive a helpful nudge.
        raise ValueError("TUTOR_NUDGES_BEFORE_FORCE must be at least 1")
    return nudges


def force_decision_gate(state: TutorState) -> Command:
    """Choose between nudging the user and forcing the current decision."""
    current_story_state = state.get("current_story_state", 1)
    story_state = story_state_to_dict(state["story_states"][current_story_state])
    fallback_attempts = state.get("fallback_attempts", 0)
    next_story_state = current_story_state + 1
    is_final_state = next_story_state not in state["story_states"]

    should_force = fallback_attempts >= _nudges_before_force()

    if should_force and is_final_state:
        if state.get("ending"):
            # Complete the story instead of nudging forever on its last decision.
            return Command(
                update={
                    "current_story_state": next_story_state,
                    "story_complete": True,
                    "fallback_context": None,
                    "fallback_attempts": 0,
                },
                goto="story_ending",
            )
        # Stories designed before endings existed have nothing to show after the
        # final state, so keep nudging as before.
        should_force = False

    if should_force:
        update = {
            "current_story_state": next_story_state,
            "fallback_context": FallbackContext(
                mode="forced",
                forced_action=story_state["user_action"],
            ),
            "fallback_attempts": 0,
        }
    else:
        update = {
            "current_story_state": current_story_state,
            "fallback_context": FallbackContext(
                mode="nudge",
                forced_action=None,
            ),
            "fallback_attempts": fallback_attempts + 1,
        }

    return Command(update=update, goto="fallback_facilitator")
