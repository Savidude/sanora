"""Speech synthesis with Gemini TTS."""

from __future__ import annotations

import io
import logging
import re
import time
import wave
from typing import Any

from google import genai
from google.genai import errors, types

from models.narration import Audio, ScriptLine

logger = logging.getLogger(__name__)

# "Full cast with moods (Flash Lite TTS)" was the preferred variant in the
# listening test (examples/narration_spike).
TTS_MODEL = "gemini-3.8-flash-lite-tts"
LANGUAGE_CODE = "fi-FI"
# Added to every line's style so the pace suits an A1 learner.
PACE = "speak clearly, a little slower than normal conversation"
# A scene takes 15-20 seconds to synthesize; this leaves room inside the
# worker's 150 second timeout for the script, encoding and one retry.
REQUEST_TIMEOUT_MS = 50_000
RETRYABLE_STATUS = {429, 500, 503}


def tts_client(api_key: str) -> genai.Client:
    """A Gemini client for speech.

    Per-line speaker and style (`Part.speech_metadata`) is only accepted by the
    v1alpha API version.
    """
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            api_version="v1alpha", timeout=REQUEST_TIMEOUT_MS
        ),
    )


def _voice(name: str) -> types.VoiceConfig:
    return types.VoiceConfig(
        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=name)
    )


def build_request(
    lines: list[ScriptLine], voices: dict[str, str]
) -> tuple[list[types.Content], types.SpeechConfig]:
    """Build the contents and speech config for one synthesis request.

    Every line is its own text part carrying its speaker and mood. A scene with
    one speaker uses a single voice; otherwise every speaker gets theirs.
    """
    speakers = list(dict.fromkeys(line.speaker for line in lines))
    single = len(speakers) == 1
    parts = [
        types.Part(
            text=line.text,
            speech_metadata=types.SpeechMetadata(
                speaker=None if single else line.speaker,
                style=f"{line.mood}; {PACE}",
            ),
        )
        for line in lines
    ]
    if single:
        speech = types.SpeechConfig(
            language_code=LANGUAGE_CODE, voice_config=_voice(voices[speakers[0]])
        )
    else:
        speech = types.SpeechConfig(
            language_code=LANGUAGE_CODE,
            multi_speaker_voice_config=types.MultiSpeakerVoiceConfig(
                speaker_voice_configs=[
                    types.SpeakerVoiceConfig(
                        speaker=speaker, voice_config=_voice(voices[speaker])
                    )
                    for speaker in speakers
                ]
            ),
        )
    return [types.Content(role="user", parts=parts)], speech


def to_wav(data: bytes, mime_type: str) -> bytes:
    """Return the audio as WAV: Gemini sends WAV, or raw 16-bit PCM on some models."""
    if "wav" in mime_type:
        return data
    rate_match = re.search(r"rate=(\d+)", mime_type)
    rate = int(rate_match.group(1)) if rate_match else 24_000
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(data)
    return buffer.getvalue()


def wav_seconds(wav: bytes) -> float:
    with wave.open(io.BytesIO(wav)) as audio:
        return audio.getnframes() / audio.getframerate()


class GeminiSynthesizer:
    """Synthesizes a whole scene, every speaker included, in one request."""

    def __init__(self, client: Any, model: str = TTS_MODEL, retry_delay: float = 2.0):
        self.client = client
        self.model = model
        self.retry_delay = retry_delay

    def synthesize(self, lines: list[ScriptLine], voices: dict[str, str]) -> Audio:
        contents, speech = build_request(lines, voices)
        config = types.GenerateContentConfig(
            response_modalities=["AUDIO"], speech_config=speech
        )
        response = self._generate(contents, config)
        try:
            blob = response.candidates[0].content.parts[0].inline_data
        except (AttributeError, IndexError, TypeError) as error:
            raise RuntimeError("Gemini TTS returned no audio") from error
        if blob is None or not blob.data:
            raise RuntimeError("Gemini TTS returned no audio")

        wav = to_wav(blob.data, blob.mime_type or "")
        return Audio(wav=wav, seconds=wav_seconds(wav))

    def _generate(
        self, contents: list[types.Content], config: types.GenerateContentConfig
    ):
        """Call Gemini, retrying once after a rate limit or server error."""
        try:
            return self.client.models.generate_content(
                model=self.model, contents=contents, config=config
            )
        except errors.APIError as error:
            if error.code not in RETRYABLE_STATUS:
                raise
            logger.warning("Gemini TTS returned %s; retrying once", error.code)
        time.sleep(self.retry_delay)
        return self.client.models.generate_content(
            model=self.model, contents=contents, config=config
        )
