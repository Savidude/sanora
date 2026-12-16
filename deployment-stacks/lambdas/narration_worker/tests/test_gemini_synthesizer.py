"""Tests for the Gemini TTS request and response handling."""

import io
import wave
from types import SimpleNamespace

import pytest
from google.genai import errors

from service.encoding import wav_to_mp3
from service.gemini_synthesizer import (
    PACE,
    TTS_MODEL,
    GeminiSynthesizer,
    build_request,
    to_wav,
)
from models.narration import ScriptLine

VOICES = {"Narrator": "Charon", "Liisa": "Leda"}


def _pcm(seconds=0.5, rate=24_000):
    return b"\x00\x00" * int(seconds * rate)


def _wav(seconds=0.5, rate=24_000):
    return to_wav(_pcm(seconds, rate), f"audio/L16;codec=pcm;rate={rate}")


def _response(data, mime_type):
    blob = SimpleNamespace(data=data, mime_type=mime_type)
    part = SimpleNamespace(inline_data=blob)
    return SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))]
    )


class FakeModels:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def test_every_line_carries_its_speaker_and_mood():
    lines = [
        ScriptLine(speaker="Narrator", text="Hän sanoo:", mood="warm"),
        ScriptLine(speaker="Liisa", text='"Huomenta!"', mood="cheerful"),
    ]

    contents, speech = build_request(lines, VOICES)

    parts = contents[0].parts
    assert [p.speech_metadata.speaker for p in parts] == ["Narrator", "Liisa"]
    assert parts[1].speech_metadata.style == f"cheerful; {PACE}"
    assert speech.language_code == "fi-FI"
    configs = speech.multi_speaker_voice_config.speaker_voice_configs
    assert [
        (c.speaker, c.voice_config.prebuilt_voice_config.voice_name) for c in configs
    ] == [
        ("Narrator", "Charon"),
        ("Liisa", "Leda"),
    ]


def test_a_single_speaker_uses_one_voice():
    lines = [
        ScriptLine(speaker="Narrator", text="Polku on auki.", mood="relieved"),
        ScriptLine(speaker="Narrator", text="Käveletkö eteenpäin?", mood="curious"),
    ]

    contents, speech = build_request(lines, VOICES)

    assert speech.multi_speaker_voice_config is None
    assert speech.voice_config.prebuilt_voice_config.voice_name == "Charon"
    assert all(p.speech_metadata.speaker is None for p in contents[0].parts)


@pytest.mark.parametrize(
    ("data", "mime_type"),
    [(_wav(1.0), "audio/wav"), (_pcm(1.0), "audio/L16;codec=pcm;rate=24000")],
)
def test_wav_and_raw_pcm_answers_become_wav(data, mime_type):
    models = FakeModels(_response(data, mime_type))
    synthesizer = GeminiSynthesizer(SimpleNamespace(models=models))

    audio = synthesizer.synthesize(
        [ScriptLine(speaker="Narrator", text="Hei.", mood="calm")], VOICES
    )

    assert audio.seconds == pytest.approx(1.0)
    assert audio.wav[:4] == b"RIFF"
    assert models.calls[0]["model"] == TTS_MODEL == "gemini-3.8-flash-lite-tts"
    assert models.calls[0]["config"].response_modalities == ["AUDIO"]


def test_a_rate_limit_is_retried_once():
    models = FakeModels(
        errors.APIError(429, {"error": {"message": "slow down"}}),
        _response(_wav(), "audio/wav"),
    )
    synthesizer = GeminiSynthesizer(SimpleNamespace(models=models), retry_delay=0)

    synthesizer.synthesize(
        [ScriptLine(speaker="Narrator", text="Hei.", mood="calm")], VOICES
    )

    assert len(models.calls) == 2


def test_other_errors_and_missing_audio_are_raised():
    bad_request = FakeModels(errors.APIError(400, {"error": {"message": "bad"}}))
    no_audio = FakeModels(_response(b"", "audio/wav"))
    line = [ScriptLine(speaker="Narrator", text="Hei.", mood="calm")]

    with pytest.raises(errors.APIError):
        GeminiSynthesizer(
            SimpleNamespace(models=bad_request), retry_delay=0
        ).synthesize(line, VOICES)
    with pytest.raises(RuntimeError):
        GeminiSynthesizer(SimpleNamespace(models=no_audio)).synthesize(line, VOICES)


def test_wav_is_encoded_as_a_much_smaller_mp3():
    tone = b"".join(
        int(8000 * ((i // 20) % 2 * 2 - 1)).to_bytes(2, "little", signed=True)
        for i in range(48_000)
    )
    wav = to_wav(tone, "audio/L16;rate=24000")

    mp3 = wav_to_mp3(wav)

    assert mp3[:3] == b"ID3" or mp3[0] == 0xFF
    assert len(mp3) < len(wav) / 4
    with wave.open(io.BytesIO(wav)) as audio:
        assert audio.getnframes() == 48_000
