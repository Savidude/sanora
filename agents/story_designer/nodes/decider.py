"""Decider node implementation for selecting the best candidate story line based on inspector
results and updating the story state.
"""

import random

from ..state import StoryState
from ..models.consistency import DraftCheck, TurnConsistency
from ..models.content import Phrase
from ..models.progress import Progress
from ..characters import NARRATOR


def _get_identified_grammar_concepts(inspector_result: Phrase) -> list[str]:
    """Extract identified grammar concepts from an inspector result."""
    return [f.grammar_concept_code for f in inspector_result.analysis.grammar_findings]


def _score_phrase(inspector_result: Phrase, progress: Progress) -> int:
    """Score a phrase based on the number of newly identified grammar concepts."""

    newly_identified_concepts = 0

    identified_grammar_concept_codes = _get_identified_grammar_concepts(
        inspector_result
    )
    for code in identified_grammar_concept_codes:
        current_grammar_progess = progress.get_grammar_progress(code)
        if not current_grammar_progess.identified:
            newly_identified_concepts += 1

    return newly_identified_concepts


def _drafts_that_fit(
    inspector_results: list[Phrase], checks: list[DraftCheck]
) -> tuple[list[Phrase], dict[str, DraftCheck]]:
    """Keep the drafts that passed the consistency check.

    If every draft failed, keep the ones with the fewest problems: the story has to go on, and
    a draft with one problem is better than one with three. A draft with no check (the check
    did not arrive) counts as passing.
    """
    checks_by_content = {c.content: c for c in checks}

    def problem_count(phrase: Phrase) -> int:
        check = checks_by_content.get(phrase.content)
        return len(check.problems) if check else 0

    fewest = min(problem_count(p) for p in inspector_results)
    return [p for p in inspector_results if problem_count(p) == fewest], checks_by_content


def decider(state: StoryState) -> dict:
    """Decider node to select the best candidate story line based on inspector results and update
    the story state.

    Drafts that contradict the story (see the consistency checker) are left out first; among
    the rest, the one with the most newly covered grammar concepts wins.
    """
    inspector_results = state.get("inspector_results", [])
    if not inspector_results:
        raise ValueError("decider reached with no inspector_results in state")

    checks = state.get("consistency_results", [])
    candidates, checks_by_content = _drafts_that_fit(inspector_results, checks)

    phrases_with_scores = [
        (phrase, _score_phrase(phrase, state["progress"])) for phrase in candidates
    ]

    # Select the phrase with the most newly identified grammar concepts. Ties are broken at
    # random: candidates arrive in temperature order, so always taking the first one would
    # favour the lowest-temperature, most predictable line once grammar coverage saturates.
    best_score = max(score for _, score in phrases_with_scores)
    best_phrase = random.choice(
        [phrase for phrase, score in phrases_with_scores if score == best_score]
    )
    story_line = f"{NARRATOR.name}: {best_phrase.content}"

    new_story_lines = list(state.get("story_lines", [])) + [story_line]

    chosen_check = checks_by_content.get(best_phrase.content)
    turn_consistency = TurnConsistency(
        turn=state.get("turn_count", 0) + 1,
        drafts=len(inspector_results),
        drafts_failed=sum(
            1
            for p in inspector_results
            if (c := checks_by_content.get(p.content)) and not c.consistent
        ),
        chosen_failed=bool(chosen_check and not chosen_check.consistent),
        problems=[
            problem
            for p in inspector_results
            if (c := checks_by_content.get(p.content))
            for problem in c.problems
        ],
    )

    return {
        "story_lines": new_story_lines,
        "narrator_candidates": None,
        "inspector_results": None,
        "consistency_results": None,
        "consistency_log": list(state.get("consistency_log") or []) + [turn_consistency],
        "pending_analyses": best_phrase.analysis,
    }
