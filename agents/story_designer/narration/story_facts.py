"""Keep the story facts consistent between turns and show them to the characters.

The summarizer returns the full, updated facts every turn. Its answer is merged with the
previous facts in code instead of replacing them, so that a slip in one turn can not rewrite
the story: a person's role is fixed when they first appear (only their status changes), and
nobody drops out of the cast because the summarizer forgot to list them.
"""

from ..models.facts import CastMember, StoryFacts

# Facts shown to the characters. Kept short so the prompt stays focused; the summarizer is
# asked to keep only the facts that matter for what happens next.
MAX_FACTS = 12


_ARTICLES = ("the ", "a ", "an ")


def _key(name: str) -> str:
    """Match names loosely: 'The bus driver' and 'bus driver' are the same person."""
    key = " ".join(name.casefold().split())
    for article in _ARTICLES:
        if key.startswith(article):
            return key[len(article):]
    return key


def merge_story_facts(previous: StoryFacts | None, update: StoryFacts) -> StoryFacts:
    """Merge the summarizer's *update* into the *previous* story facts."""
    previous = previous or StoryFacts()

    updates_by_name = {_key(m.name): m for m in update.cast if m.name.strip()}
    cast: list[CastMember] = []
    for member in previous.cast:
        updated = updates_by_name.pop(_key(member.name), None)
        cast.append(
            member.model_copy(update={"status": updated.status})
            if updated and updated.status.strip()
            else member
        )
    # People who are new this turn, in the order the summarizer listed them.
    cast.extend(updates_by_name.values())

    facts = [f.strip() for f in update.facts if f.strip()]
    if not facts:
        # An empty list is far more likely a summarizer slip than every fact becoming false.
        facts = list(previous.facts)
    return StoryFacts(cast=cast, facts=facts[-MAX_FACTS:])


def format_story_facts(story_facts: StoryFacts | None) -> str:
    """Render the story facts for a character's system prompt, or "" if there are none."""
    if not story_facts or not (story_facts.cast or story_facts.facts):
        return ""

    sections = []
    if story_facts.cast:
        people = "\n".join(
            f"- {m.name}: {m.role}. Now: {m.status}" for m in story_facts.cast
        )
        sections.append(f"PEOPLE IN THE STORY:\n{people}")
    if story_facts.facts:
        facts = "\n".join(f"- {fact}" for fact in story_facts.facts)
        sections.append(f"FACTS SO FAR:\n{facts}")
    return "\n\n".join(sections)


NO_FACTS_YET = "Nothing beyond the opening scene has been established yet."


def story_facts_for_prompt(story_facts: StoryFacts | None) -> str:
    """The text that replaces <STORY_FACTS> in a character's prompt."""
    return format_story_facts(story_facts) or NO_FACTS_YET
