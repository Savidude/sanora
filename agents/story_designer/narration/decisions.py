"""The user's decisions so far, shown to the characters and to the checkers.

The characters see the whole dialogue but do not keep track of what was settled in it: the
narrator asked "Will you leave the stone?" one turn after "I'll keep the stone", and the
protagonist asked for one more explanation ten turns in a row. The summarizer already records
one decision per turn, so they are listed here instead of being worked out again.
"""

from sanora_contracts import StoryTurnSummary

NO_DECISIONS_YET = "None yet."


def past_decisions_for_prompt(turn_summaries: dict[int, StoryTurnSummary] | None) -> str:
    """The text that replaces <PAST_DECISIONS> in a character's prompt, oldest first."""
    lines = [
        f"- Turn {turn}: {summary.protagonist_decision.strip()}"
        for turn, summary in sorted((turn_summaries or {}).items())
        if summary.protagonist_decision.strip()
    ]
    return "\n".join(lines) or NO_DECISIONS_YET
