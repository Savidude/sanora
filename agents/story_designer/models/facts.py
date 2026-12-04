"""What is established in the story so far: who the people are and what is true.

The narrator and protagonist are small models that lose track of details over a long
history: a hairdresser ends up driving a bus, or a wedding at 6 p.m. moves to tomorrow. The
summarizer keeps these facts up to date every turn, and they are shown to both characters.
"""

from pydantic import BaseModel, Field


class CastMember(BaseModel):
    """A person in the story, other than the user's character."""

    name: str = Field(description="The name the story uses for this person, e.g. 'Lisa'.")
    role: str = Field(
        description=(
            "Who this person is: their job and how they relate to the user's character, "
            "e.g. 'hairdresser at the salon'."
        )
    )
    status: str = Field(
        description=(
            "Where this person is and what they are doing right now, e.g. 'at the salon, "
            "cutting a customer's hair' or 'left for the station'."
        )
    )


class StoryFacts(BaseModel):
    """Everything established in the story that later turns must stay consistent with."""

    cast: list[CastMember] = Field(
        default_factory=list,
        description="Every person who has appeared in the story, not including the user.",
    )
    facts: list[str] = Field(
        default_factory=list,
        description=(
            "Short statements that are true in the story right now and limit what can happen "
            "next: times and deadlines, places, important objects and who has them, money, "
            "promises, and what people know. Current states, not past events. The user's "
            "character is 'you'. e.g. 'The wedding is at 6 p.m.'"
        ),
    )


class TurnUpdate(BaseModel):
    """The summarizer's output for one turn: the turn summary and the updated story facts."""

    event: str = Field(description="What happened in the narrator's line.")
    protagonist_decision: str = Field(description="What the protagonist decided.")
    story_facts: StoryFacts = Field(
        description=(
            "The full, updated story facts after this turn: the previous cast and facts, "
            "with new people and facts added, statuses updated, and facts that are no "
            "longer true removed or replaced."
        )
    )
