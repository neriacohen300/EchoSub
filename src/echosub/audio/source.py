"""What every audio source delivers, whatever the playback mode."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import numpy as np

RATE = 48000
CHANNELS = 2


@dataclass(frozen=True)
class AudioBlock:
    """Samples as float32 (frames, 2) at 48 kHz.

    `arrived` is the performance counter time at which the last sample was received. A block without samples means
    "nothing had arrived by then"; sources send these regularly so the timeline keeps moving through silence.
    """

    samples: np.ndarray
    arrived: float


Sink = Callable[[AudioBlock], None]


class AudioSource(Protocol):
    def start(self, sink: Sink) -> None:
        """Begin delivering blocks to `sink`, always from one thread."""

    def stop(self) -> None:
        """Stop and return once no more blocks will be delivered."""
