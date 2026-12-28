"""Finds speech with the Silero model that ships with faster-whisper."""

import numpy as np

from . import SPEECH_RATE


def find_speech(audio: np.ndarray) -> list[tuple[float, float]]:
    """(start, end) in seconds of each stretch of speech. Stretches are separated by at least half a second."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    options = VadOptions(min_silence_duration_ms=500, min_speech_duration_ms=100, speech_pad_ms=100)
    return [(s["start"] / SPEECH_RATE, s["end"] / SPEECH_RATE) for s in get_speech_timestamps(audio, options)]
