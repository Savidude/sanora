"""Models for the learner's experience points (XP)."""

from pydantic import BaseModel


class XpAward(BaseModel):
    """What one learner message earned, and the learner's total after it."""

    earned: int
    total: int


class XpTotal(BaseModel):
    """All the XP the learner has earned."""

    total: int
