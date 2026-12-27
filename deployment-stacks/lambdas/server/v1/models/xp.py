"""Models for the learner's experience points (XP) and level."""

from pydantic import BaseModel, computed_field

from v1.service.xp.levels import level_for, xp_for_next_level, xp_to_reach


class XpLevel(BaseModel):
    """A level and the progress made towards the next one."""

    number: int
    xp_into_level: int
    xp_for_next_level: int


class XpTotal(BaseModel):
    """All the XP the learner has earned, and the level it reaches."""

    total: int

    @computed_field
    @property
    def level(self) -> XpLevel:
        number = level_for(self.total)
        return XpLevel(
            number=number,
            xp_into_level=self.total - xp_to_reach(number),
            xp_for_next_level=xp_for_next_level(number),
        )


class XpAward(XpTotal):
    """What a message or a reading earned, and the learner's total after it."""

    earned: int

    @computed_field
    @property
    def leveled_up(self) -> bool:
        """Whether this award took the learner to a new level."""
        return level_for(self.total) > level_for(self.total - self.earned)


class ReadingAward(XpAward):
    """What reading a scene aloud added, which is 0 unless it beat earlier readings."""

    # Everything that reading this scene has earned in this session.
    scene_xp: int
