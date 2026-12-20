"""Give the story's people names that are common in the language being taught.

Stories are written once, in English, with English names. When a session starts, the tutor
asks a small model for a name in its own language for each person ("Lisa" -> "Liisa"), and
code puts the new names into the scenario, the story states and the ending. The model only
chooses names; it never rewrites the story, so the text stays exactly as the story designer
wrote it apart from the names.

This runs before the graph, not as a graph node: `story_states` is written once per session
(see `_assign_once` in state.py), so a node could not replace the English states. Every
`initialize` starts a new runtime session, so a session is never half renamed.

Renaming must never stop a session from starting: if anything goes wrong, the story keeps its
English names.
"""

import logging
import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from langchain_aws import ChatBedrockConverse
from langchain_core.messages import HumanMessage, SystemMessage

from .models import LlmModel, NameLocalizerOutput, NameMapping, TutorModel
from .state import StoryStateValue, story_state_to_dict

logger = logging.getLogger(__name__)

# The language this tutor teaches. A tutor for another language passes its own.
DEFAULT_LANGUAGE = "Finnish"

MODEL = TutorModel(model=LlmModel.AMAZON_NOVA_2_LITE, max_tokens=512)

_PROMPT_PATH = Path(__file__).parent / "prompts" / "name_localizer.md"


@dataclass
class LocalizedStory:
    """The story with its people renamed, and the names that were replaced."""

    scenario: str
    ending: str
    story_states: dict[int, StoryStateValue]
    # Original name word -> the word that replaced it. Empty when nothing was renamed.
    name_map: dict[str, str] = field(default_factory=dict)


@cache
def _llm():
    """Build the name localizer model once and reuse it across sessions."""
    return (
        ChatBedrockConverse(model_id=MODEL.model, max_tokens=MODEL.max_tokens)
        .with_structured_output(NameLocalizerOutput, method="function_calling")
        .with_retry(stop_after_attempt=3)
    )


def _system_prompt(language: str) -> str:
    return _PROMPT_PATH.read_text(encoding="utf-8").replace("<TARGET_LANGUAGE>", language)


def _story_text(
    scenario: str,
    ending: str,
    story_states: dict[int, StoryStateValue],
    characters: list[str],
) -> str:
    """Lay out the people and the story for the model."""
    people = "\n".join(f"- {name}" for name in characters)
    turns = []
    for turn in sorted(story_states):
        state = story_state_to_dict(story_states[turn])
        turns.append(
            f"Turn {turn}: {state.get('event', '')}\n"
            f"What you do: {state.get('user_action', '')}"
        )
    sections = [f"PEOPLE IN THE STORY:\n{people}", f"OPENING:\n{scenario}"]
    if turns:
        sections.append("STORY:\n" + "\n\n".join(turns))
    if ending:
        sections.append(f"ENDING:\n{ending}")
    return "\n\n".join(sections)


def _word_pattern(words) -> re.Pattern[str]:
    """Match any of *words* as a whole word, case-sensitively, trying longer words first."""
    alternatives = "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)")


# One name word: letters only, joined by an apostrophe or hyphen ("O'Brien", "Anne-Marie").
# Titles ("Dr.") and anything with digits or spaces are not name words.
_NAME_WORD = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")


def _is_name_word(text: str) -> bool:
    return bool(_NAME_WORD.fullmatch(text))


def _is_also_a_word(name: str, story_text: str) -> bool:
    """Return whether *name* is also used as an ordinary word in the story.

    A name like "Will" or "Hope" is also an English word, and replacing it would change the
    word too ("Will you help?" -> "Jussi you help?"). Replacement matches capitals exactly,
    so the risk is the word at the start of a sentence. A story that also uses the word in
    lower case ("you will", "I hope") shows the name is a word, so it is never replaced.
    """
    word = name.lower()
    return word != name and bool(_word_pattern([word]).search(story_text))


def _valid_name_map(
    mappings: list[NameMapping], characters: list[str], story_text: str
) -> dict[str, str]:
    """Keep only the replacements that are safe to apply.

    A replacement is kept only if its original is a capitalized whole word of one of the
    cast's names, made of letters, so the model cannot rename ordinary words or titles.

    Names that are also English words keep their English form. Two checks catch them, so a
    slip in one is covered by the other: the model must say for every name whether it is also
    a word, and code drops any name the story also uses in lower case.

    Every person must end up with a different name, so a new name already given to someone,
    or already used by someone in the story, is dropped (that person keeps their English name).
    """
    cast_text = "\n".join(characters)
    name_map: dict[str, str] = {}
    for mapping in mappings:
        original = mapping.original.strip()
        localized = mapping.localized.strip()
        if not (_is_name_word(original) and _is_name_word(localized)):
            continue
        if not original[0].isupper() or original == localized or original in name_map:
            continue
        if not _word_pattern([original]).search(cast_text):
            continue
        if mapping.also_english_word or _is_also_a_word(original, story_text):
            logger.info("Keeping the English name %r: it is also a word", original)
            continue
        name_map[original] = localized

    taken = set(name_map)
    unique: dict[str, str] = {}
    for original, localized in name_map.items():
        if localized in taken or _word_pattern([localized]).search(cast_text):
            continue
        unique[original] = localized
        taken.add(localized)
    return unique


def apply_name_map(text: str, name_map: dict[str, str]) -> str:
    """Replace each whole-word name in *text* in a single pass.

    One pass means a new name is never replaced again: with Lisa -> Anna and Anna -> Liisa,
    "Lisa" becomes "Anna", not "Liisa".
    """
    if not name_map or not text:
        return text
    return _word_pattern(name_map).sub(lambda match: name_map[match.group(0)], text)


def _all_text(scenario: str, ending: str, story_states: dict[int, StoryStateValue]) -> str:
    """Every piece of text the names are replaced in."""
    texts = [scenario, ending]
    for state in story_states.values():
        texts.extend(v for v in story_state_to_dict(state).values() if isinstance(v, str))
    return "\n".join(texts)


def _rename_state(state: StoryStateValue, name_map: dict[str, str]) -> dict[str, str]:
    return {
        key: apply_name_map(value, name_map) if isinstance(value, str) else value
        for key, value in story_state_to_dict(state).items()
    }


def localize_story(
    scenario: str,
    ending: str,
    story_states: dict[int, StoryStateValue],
    characters: list[str],
    language: str = DEFAULT_LANGUAGE,
) -> LocalizedStory:
    """Return the story with its people given names common in *language*.

    Stories without a cast (those made before the cast was stored) are returned unchanged,
    without a model call. So is the story when the model call fails.
    """
    unchanged = LocalizedStory(scenario=scenario, ending=ending, story_states=story_states)
    characters = [name.strip() for name in characters if name and name.strip()]
    if not characters:
        return unchanged

    try:
        output = _llm().invoke(
            [
                SystemMessage(content=_system_prompt(language)),
                HumanMessage(content=_story_text(scenario, ending, story_states, characters)),
            ]
        )
        if output is None:
            raise ValueError("The name localizer returned no names")
        name_map = _valid_name_map(
            output.names, characters, _all_text(scenario, ending, story_states)
        )
    except Exception:  # noqa: BLE001 - renaming is optional; keep the English names
        logger.warning("Could not localize character names", exc_info=True)
        return unchanged

    if not name_map:
        return unchanged

    logger.info("Localized character names: %s", name_map)
    return LocalizedStory(
        scenario=apply_name_map(scenario, name_map),
        ending=apply_name_map(ending, name_map),
        story_states={
            turn: _rename_state(state, name_map) for turn, state in story_states.items()
        },
        name_map=name_map,
    )
