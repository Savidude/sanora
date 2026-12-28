"""Tests for making and storing one Tutor message's audio."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sanora_contracts import NarrationRequest

from models.narration import Audio, CastMember, Character, Script, ScriptLine
from service import narrator as narrator_module
from service.narrator import Narrator

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
REQUEST = NarrationRequest(
    user_sub="u1",
    session_id="s1",
    message_id="m1",
    message='Liisa[[Liisa]] sanoo[[says]]: "Hei[[hi]]!" (hi) Tilaatko[[do you order]]?',
    message_en='Liisa says: "Hi!" Do you order?',
)


class FakeStore:
    def __init__(self, cast=None):
        self.cast = dict(cast or {})
        self.audio = {}
        self.status = None
        self.error = None

    def get_cast(self, **_ids):
        return dict(self.cast)

    def add_cast_members(self, *, members, **_ids):
        for member in members:
            self.cast.setdefault(member.name, member)
        return dict(self.cast)

    def put_audio(self, key, mp3):
        self.audio[key] = mp3

    def mark_ready(self, **_kwargs):
        self.status = "ready"

    def mark_failed(self, *, error, **_kwargs):
        self.status, self.error = "failed", error


class FakeSynthesizer:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def synthesize(self, lines, voices):
        self.calls.append((lines, voices))
        if self.error:
            raise self.error
        return Audio(wav=b"wav", seconds=2.0)


def _narrator(store, synthesizer=None):
    return Narrator(
        store=store,
        text_client=lambda: SimpleNamespace(),
        synthesizer=lambda: synthesizer or FakeSynthesizer(),
        clock=lambda: NOW,
    )


@pytest.fixture(autouse=True)
def fake_pipeline(monkeypatch):
    script = Script(
        characters=[Character(name="Liisa", gender="female", age="young")],
        lines=[
            ScriptLine(speaker="Narrator", text="Liisa sanoo:", mood="warm"),
            ScriptLine(speaker="Liisa", text='"Hei!"', mood="cheerful"),
            ScriptLine(speaker="Myyjä", text="Tilaatko?", mood="busy"),
        ],
    )
    calls = {}

    def make_script(client, finnish, english, known_cast):
        calls.update(finnish=finnish, english=english, known=known_cast)
        return script, True

    monkeypatch.setattr(narrator_module, "make_script", make_script)
    monkeypatch.setattr(narrator_module, "wav_to_mp3", lambda wav: b"mp3:" + wav)
    return calls


def test_the_audio_is_stored_with_a_voice_per_character(fake_pipeline):
    store, synthesizer = FakeStore(), FakeSynthesizer()

    _narrator(store, synthesizer).narrate(REQUEST)

    assert fake_pipeline["finnish"] == 'Liisa sanoo: "Hei!" Tilaatko?'
    assert fake_pipeline["english"] == 'Liisa says: "Hi!" Do you order?'
    _, voices = synthesizer.calls[0]
    assert set(voices) == {"Narrator", "Liisa", "Myyjä"}
    assert len(set(voices.values())) == 3
    assert store.audio == {"narration/u1/s1/m1.mp3": b"mp3:wav"}
    assert store.status == "ready"


def test_known_characters_keep_their_voices(fake_pipeline):
    liisa = CastMember("Liisa", "Aoede", "female", "young")
    store, synthesizer = FakeStore(cast={"Liisa": liisa}), FakeSynthesizer()

    _narrator(store, synthesizer).narrate(REQUEST)

    assert fake_pipeline["known"] == [liisa]
    assert synthesizer.calls[0][1]["Liisa"] == "Aoede"


def test_a_failure_is_recorded_and_raised():
    store = FakeStore()

    with pytest.raises(RuntimeError):
        _narrator(store, FakeSynthesizer(RuntimeError("tts down"))).narrate(REQUEST)

    assert store.status == "failed"
    assert "tts down" in store.error


def test_a_message_that_is_only_glosses_fails():
    store = FakeStore()

    with pytest.raises(ValueError):
        _narrator(store).narrate(REQUEST.model_copy(update={"message": "[[hi]] (hi)"}))

    assert store.status == "failed"


def test_a_learners_reply_is_one_line_in_its_own_voice(fake_pipeline):
    store, synthesizer = FakeStore(), FakeSynthesizer()
    reply = REQUEST.model_copy(
        update={"role": "learner", "message": "Avaan oven.", "message_en": None}
    )

    _narrator(store, synthesizer).narrate(reply)

    ((lines, voices),) = synthesizer.calls
    assert [line.text for line in lines] == ["Avaan oven."]
    assert voices == {lines[0].speaker: "Kore"}
    # No script was written and no character was cast.
    assert fake_pipeline == {}
    assert store.cast == {}
    assert store.audio == {"narration/u1/s1/m1.mp3": b"mp3:wav"}
    assert store.status == "ready"
