"""What continuous transcription needs from a speech model."""

import logging
import time
from collections.abc import Callable
from typing import Protocol, TypeVar

import numpy as np

from ..subtitles.model import Word

log = logging.getLogger(__name__)
Result = TypeVar("Result")
AT_MOST = 30.0  # s between two second attempts; a model that fails more often is not usable


class EngineError(Exception):
    """The model could not be loaded or run. The message is meant for the user."""


class SecondChance:
    """A graphics card can fail for a moment, when its memory is short or the PC wakes up. A model that failed is not used again: it is loaded anew,
    and the same work is done once more, so that one fault does not end the subtitles of a whole film."""

    def __init__(self, forget: Callable[[], None]):
        """`forget` drops the loaded models. The work must load what it needs."""
        self._forget, self._last = forget, float("-inf")

    def __call__(self, work: Callable[[], Result]) -> Result:
        try:
            return work()
        except RuntimeError as e:
            self._forget()
            if time.monotonic() - self._last < AT_MOST:
                raise
            self._last = time.monotonic()
            log.warning("a model failed and is loaded again: %s", e)
        try:
            return work()
        except RuntimeError:
            self._forget()  # the next start begins with a fresh one
            raise


class Engine(Protocol):
    def transcribe(self, audio: np.ndarray, language: str, context: str) -> list[Word]:
        """Words in 16 kHz mono float32 audio, with times in seconds from its start."""

    def detect(self, audio: np.ndarray) -> dict[str, float]:
        """Probability of each supported language."""
