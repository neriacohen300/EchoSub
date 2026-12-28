"""What continuous transcription needs from a speech model."""

from typing import Protocol

import numpy as np

from ..subtitles.model import Word


class EngineError(Exception):
    """The model could not be loaded or run. The message is meant for the user."""


class Engine(Protocol):
    def transcribe(self, audio: np.ndarray, language: str, context: str) -> list[Word]:
        """Words in 16 kHz mono float32 audio, with times in seconds from its start."""

    def detect(self, audio: np.ndarray) -> dict[str, float]:
        """Probability of each supported language."""
