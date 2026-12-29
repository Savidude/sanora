"""Dataclasses for keeping track of the story state agent."""

from typing import Annotated

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages
from sanora_contracts import StoryTurnSummary
from typing_extensions import TypedDict

from .models.consistency import DraftCheck, ReplyCheck, TurnConsistency
from .models.content import Phrase, PhraseAnalysis
from .models.facts import StoryFacts
from .models.progress import Progress


def _candidates_reducer(existing: list[str], update: list[str] | None) -> list[str]:
    if update is None:
        return []
    return existing + update


def _inspector_results_reducer(
    existing: list[Phrase], update: list[Phrase] | None
) -> list[Phrase]:
    if update is None:
        return []
    return existing + update


def _consistency_results_reducer(
    existing: list[DraftCheck], update: list[DraftCheck] | None
) -> list[DraftCheck]:
    if update is None:
        return []
    return existing + update


class StoryState(TypedDict):
    """State of the story designer agent."""

    story_opening: str
    messages: Annotated[list[BaseMessage], add_messages]
    story_lines: list[str]
    narrator_candidates: Annotated[list[str], _candidates_reducer]
    inspector_results: Annotated[list[Phrase], _inspector_results_reducer]
    # One check per narrator draft from the consistency checker; the decider resets it.
    consistency_results: Annotated[list[DraftCheck], _consistency_results_reducer]
    # What the checker found each turn, kept for evaluation.
    consistency_log: list[TurnConsistency]
    # Problems found in this turn's drafts when all of them failed. While it is set, the
    # narrator is writing its second and last set of drafts; the decider then clears it.
    draft_feedback: list[str]
    # What the checker found in the protagonist's replies and the epilogue, for evaluation.
    reply_log: list[ReplyCheck]
    ending_problems: list[str]
    progress: Progress
    pending_analyses: PhraseAnalysis
    turn_count: int
    complication_plan: list[str]
    # Who the people are and what is true in the story; updated by the summarizer each turn.
    story_facts: StoryFacts
    turn_summaries: dict[int, StoryTurnSummary]
    wind_down: bool
    # First turn (1-indexed) played in wind-down mode; set when wind-down is triggered.
    wind_down_start_turn: int
    full_story: str
    ending: str
    title: str
