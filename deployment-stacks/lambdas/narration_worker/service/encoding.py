"""Compressing narration audio for mobile listeners."""

from __future__ import annotations

import io
import wave

import lameenc

# Speech in mono at 64 kbps: a 16 second scene is about 130 KB, against about
# 770 KB as WAV.
BIT_RATE_KBPS = 64


def wav_to_mp3(wav: bytes, bit_rate_kbps: int = BIT_RATE_KBPS) -> bytes:
    """Encode 16-bit PCM WAV audio as MP3."""
    with wave.open(io.BytesIO(wav)) as audio:
        if audio.getsampwidth() != 2:
            raise ValueError("Only 16-bit WAV audio can be encoded")
        channels = audio.getnchannels()
        rate = audio.getframerate()
        frames = audio.readframes(audio.getnframes())

    encoder = lameenc.Encoder()
    encoder.set_bit_rate(bit_rate_kbps)
    encoder.set_in_sample_rate(rate)
    encoder.set_channels(channels)
    encoder.set_quality(2)
    return bytes(encoder.encode(frames) + encoder.flush())
