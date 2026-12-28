"""Choosing a voice for each character, once per session."""

from __future__ import annotations

from models.narration import NARRATOR, CastMember, Character

# The narrator in the "Full cast with moods (Flash Lite TTS)" clips that were
# chosen in the listening test (examples/narration_spike).
NARRATOR_VOICE = "Charon"

# Reads the learner's own replies. Not in VOICE_POOL, so no character has it.
LEARNER_VOICE = "Kore"

# Gemini's prebuilt voices, grouped by how they tend to sound.
VOICE_POOL: dict[tuple[str, str], list[str]] = {
    ("female", "young"): ["Leda", "Laomedeia", "Aoede"],
    ("female", "adult"): ["Despina", "Erinome", "Callirrhoe"],
    ("female", "old"): ["Gacrux", "Vindemiatrix"],
    ("male", "young"): ["Puck", "Fenrir", "Zubenelgenubi"],
    ("male", "adult"): ["Orus", "Alnilam", "Achird"],
    ("male", "old"): ["Algenib", "Sadaltager"],
}
ALL_VOICES = [voice for voices in VOICE_POOL.values() for voice in voices]


def _candidates(character: Character) -> list[str]:
    """Voices that fit the character, best first."""
    # There are no child voices; the youngest ones come closest.
    age = "young" if character.age == "child" else character.age
    if character.gender == "unknown":
        return VOICE_POOL[("female", age)] + VOICE_POOL[("male", age)]
    return VOICE_POOL[(character.gender, age)]


def assign_voices(
    characters: list[Character],
    cast: dict[str, CastMember],
) -> list[CastMember]:
    """Return cast members for the characters who do not have a voice yet.

    The choice is deterministic: the first free voice that fits the character,
    then any free voice. A voice is reused only once every voice is taken.
    """
    used = {NARRATOR_VOICE} | {member.voice for member in cast.values()}
    new_members: list[CastMember] = []
    for character in characters:
        name = character.name.strip()
        if not name or name == NARRATOR or name in cast:
            continue
        if any(member.name == name for member in new_members):
            continue
        fitting = _candidates(character)
        voice = next(
            (v for v in fitting + ALL_VOICES if v not in used),
            fitting[0],
        )
        used.add(voice)
        new_members.append(
            CastMember(
                name=name, voice=voice, gender=character.gender, age=character.age
            )
        )
    return new_members


def voices_for(cast: dict[str, CastMember]) -> dict[str, str]:
    """Map every speaker in the session, the Narrator included, to a voice."""
    return {NARRATOR: NARRATOR_VOICE} | {
        name: member.voice for name, member in cast.items()
    }
