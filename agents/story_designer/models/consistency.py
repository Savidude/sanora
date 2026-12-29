"""Results of the checks on what the narrator and the protagonist write."""

from typing import Literal

from pydantic import BaseModel, Field

ProblemKind = Literal[
    "contradiction", "role", "who_you_are", "narrator_voice", "repeat", "reversal"
]
ReplyProblemKind = Literal["stalling", "repeat", "reversal"]


class Problem(BaseModel):
    """One way a draft does not fit the story, with the evidence for it."""

    kind: ProblemKind = Field(
        description=(
            "contradiction: the draft and the story say two things that cannot both be "
            "true. role: a person does something that does not fit who they are. "
            "who_you_are: the draft mixes up who 'you' are. narrator_voice: outside quoted "
            "speech, the narrator calls itself 'I' or 'we'. repeat: the draft asks 'you' to "
            "do or decide something you have already done or decided. reversal: the draft "
            "has 'you' undo an earlier decision, or asks you to, and nothing new has "
            "happened that gives you a reason."
        )
    )
    draft_says: str = Field(description="The exact words from the draft, copied.")
    earlier_said: str = Field(
        description=(
            "The exact words from the opening scene, the people and facts, or the recent "
            "turns, or your decisions so far that the draft goes against, copied. Empty only "
            "for narrator_voice."
        )
    )
    explanation: str = Field(description="One short sentence: why both cannot be true.")


class ConsistencyVerdict(BaseModel):
    """The checker model's verdict on one narrator draft."""

    problems: list[Problem] = Field(
        default_factory=list,
        description="Every real problem in the draft. Empty if the draft fits the story.",
    )


class ReplyProblem(BaseModel):
    """One way the protagonist's reply fails to move the story on, with the evidence for it."""

    kind: ReplyProblemKind = Field(
        description=(
            "stalling: the reply asks for more information, a promise or more time about "
            "something it already asked about, instead of choosing. repeat: the reply makes "
            "a decision that was already made. reversal: the reply undoes an earlier "
            "decision, and nothing new has happened that gives a reason."
        )
    )
    draft_says: str = Field(description="The exact words from the reply, copied.")
    earlier_said: str = Field(
        description=(
            "The exact words from the earlier decisions or the recent turns that show the "
            "problem, copied."
        )
    )
    explanation: str = Field(description="One short sentence: what is wrong.")


class ReplyVerdict(BaseModel):
    """The checker model's verdict on one protagonist reply."""

    problems: list[ReplyProblem] = Field(
        default_factory=list,
        description="Every real problem in the reply. Empty if the reply is fine.",
    )


class ReplyCheck(BaseModel):
    """What the checker found in the protagonist's reply in one turn, kept for evaluation."""

    turn: int
    # Problems in the first reply. If there were any, a second reply was written.
    problems: list[str] = Field(default_factory=list)
    # Problems still in the reply that went into the story.
    problems_kept: list[str] = Field(default_factory=list)


class DraftCheck(BaseModel):
    """The verdict for one narrator draft, kept with the draft so the decider can match it."""

    content: str
    consistent: bool
    problems: list[str] = Field(default_factory=list)


class TurnConsistency(BaseModel):
    """What the checker found in one turn's drafts, kept for evaluation."""

    turn: int
    drafts: int
    drafts_failed: int
    # True when every draft failed, so the decider had to use a draft with problems.
    chosen_failed: bool
    # True when every first draft failed, so the narrator wrote a second set.
    retried: bool = False
    problems: list[str] = Field(default_factory=list)
