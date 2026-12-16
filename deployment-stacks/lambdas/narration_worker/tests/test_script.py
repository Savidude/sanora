"""Tests for the performance script: who reads each line, and the exact-text check."""

from types import SimpleNamespace

from models.narration import CastMember, Character, Script, ScriptLine
from service.script import NARRATOR_MOOD, build_prompt, make_script

FINNISH = 'Hän sanoo: "Huomenta! Mitä saisi olla?" Tilaatko kahvin?'


def _client(script=None, error=None, calls=None):
    def generate_content(**kwargs):
        if calls is not None:
            calls.update(kwargs)
        if error:
            raise error
        return SimpleNamespace(parsed=script, text=None)

    return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))


def _script(*lines, characters=()):
    return Script(
        characters=list(characters),
        lines=[ScriptLine(speaker=s, text=t, mood=m) for s, t, m in lines],
    )


def test_a_script_that_keeps_the_text_is_used():
    script = _script(
        ("Narrator", "Hän sanoo: ", "warm"),
        ("Liisa", '"Huomenta! Mitä saisi olla?"', "cheerful"),
        ("Narrator", " Tilaatko kahvin?", "inviting"),
        characters=[Character(name="Liisa", gender="female", age="young")],
    )

    result, from_model = make_script(_client(script), FINNISH, "English", [])

    assert from_model
    assert [line.speaker for line in result.lines] == ["Narrator", "Liisa", "Narrator"]
    assert result.lines[0].text == "Hän sanoo:"
    assert result.characters[0].name == "Liisa"


def test_a_script_that_changes_the_text_falls_back_to_the_narrator():
    script = _script(("Narrator", "Hän sanoo: Hei! Tilaatko kahvin?", "warm"))

    result, from_model = make_script(_client(script), FINNISH, "English", [])

    assert not from_model
    assert result.lines == [
        ScriptLine(speaker="Narrator", text=FINNISH, mood=NARRATOR_MOOD)
    ]


def test_a_failed_request_falls_back_to_the_narrator():
    result, from_model = make_script(
        _client(error=RuntimeError("boom")), FINNISH, "", []
    )

    assert not from_model
    assert result.lines[0].text == FINNISH


def test_empty_lines_are_dropped():
    script = _script(
        ("Narrator", FINNISH, "warm"),
        ("Liisa", "  ", "cheerful"),
    )

    result, _ = make_script(_client(script), FINNISH, "", [])

    assert [line.speaker for line in result.lines] == ["Narrator"]


def test_known_characters_are_named_in_the_prompt_and_braces_are_kept():
    calls = {}
    known = [CastMember(name="Vartija", voice="Orus", gender="male", age="adult")]

    make_script(
        _client(_script(("Narrator", "{english} x", "calm")), calls=calls),
        "{english} x",
        "E",
        known,
    )

    assert '"Vartija"' in calls["contents"]
    assert "{english} x" in calls["contents"]
    assert calls["model"] == "gemini-3.8-flash"


def test_prompt_without_known_characters_has_no_cast_note():
    assert "spoken earlier" not in build_prompt("Hei.", "Hi.", [])
