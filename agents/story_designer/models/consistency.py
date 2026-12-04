"""Results of the consistency checker: does a narrator draft fit the story so far?"""

from typing import Literal

from pydantic import BaseModel, Field

ProblemKind = Literal["contradiction", "role", "who_you_are", "narrator_voice", "repeat"]


class Problem(BaseModel):
    """One way a draft does not fit the story, with the evidence for it."""

    kind: ProblemKind = Field(
        description=(
            "contradiction: the draft and the story say two things that cannot both be "
            "true. role: a person does something that does not fit who they are. "
            "who_you_are: the draft mixes up who 'you' are. narrator_voice: outside quoted "
            "speech, the narrator calls itself 'I' or 'we'. repeat: the draft asks 'you' to "
            "do what you have just done."
        )
    )
    draft_says: str = Field(description="The exact words from the draft, copied.")
    earlier_said: str = Field(
        description=(
            "The exact words from the opening scene, the people and facts, or the recent "
            "turns that the draft goes against, copied. Empty only for narrator_voice."
        )
    )
    explanation: str = Field(description="One short sentence: why both cannot be true.")


class ConsistencyVerdict(BaseModel):
    """The checker model's verdict on one narrator draft."""

    problems: list[Problem] = Field(
        default_factory=list,
        description="Every real problem in the draft. Empty if the draft fits the story.",
    )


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
    problems: list[str] = Field(default_factory=list)
