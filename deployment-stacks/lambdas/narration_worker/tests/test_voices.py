"""Tests for choosing a voice per character."""

from models.narration import CastMember, Character
from service.voices import (
    ALL_VOICES,
    NARRATOR_VOICE,
    VOICE_POOL,
    assign_voices,
    voices_for,
)


def _character(name, gender="female", age="young"):
    return Character(name=name, gender=gender, age=age)


def test_the_same_characters_always_get_the_same_voices():
    characters = [_character("Liisa"), _character("Vartija", "male", "adult")]

    first = assign_voices(characters, {})
    second = assign_voices(characters, {})

    assert first == second
    assert [m.voice for m in first] == [
        VOICE_POOL[("female", "young")][0],
        VOICE_POOL[("male", "adult")][0],
    ]


def test_no_voice_is_used_twice_or_taken_from_the_narrator():
    characters = [_character(f"Tyttö {i}") for i in range(5)]

    voices = [m.voice for m in assign_voices(characters, {})]

    assert len(set(voices)) == 5
    assert NARRATOR_VOICE not in voices


def test_characters_with_a_voice_keep_it_and_others_avoid_it():
    cast = {"Liisa": CastMember("Liisa", "Leda", "female", "young")}

    new = assign_voices([_character("Liisa"), _character("Anna")], cast)

    assert [m.name for m in new] == ["Anna"]
    assert new[0].voice != "Leda"


def test_children_get_young_voices_and_unknown_gender_still_gets_one():
    child = assign_voices([_character("Poika", "male", "child")], {})[0]
    unknown = assign_voices([_character("Ääni", "unknown", "adult")], {})[0]

    assert child.voice in VOICE_POOL[("male", "young")]
    assert (
        unknown.voice in VOICE_POOL[("female", "adult")] + VOICE_POOL[("male", "adult")]
    )


def test_voices_are_reused_only_when_all_are_taken():
    characters = [
        _character(f"Hahmo {i}", "male", "old") for i in range(len(ALL_VOICES) + 2)
    ]

    voices = [m.voice for m in assign_voices(characters, {})]

    assert len(set(voices[: len(ALL_VOICES)])) == len(ALL_VOICES)
    assert voices[-1] == VOICE_POOL[("male", "old")][0]


def test_the_narrator_and_duplicates_are_skipped():
    new = assign_voices(
        [_character("Narrator"), _character("Anna"), _character("Anna")], {}
    )

    assert [m.name for m in new] == ["Anna"]


def test_voices_for_includes_the_narrator():
    cast = {"Liisa": CastMember("Liisa", "Leda", "female", "young")}

    assert voices_for(cast) == {"Narrator": NARRATOR_VOICE, "Liisa": "Leda"}
