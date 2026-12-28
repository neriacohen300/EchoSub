"""Brings the sound of a quieted app back to its normal level, without ever making it louder than it was."""

import numpy as np

from .app_volume import QUIET
from .source import AudioBlock, Sink

LOUDEST = 1.5 * QUIET  # more than a quieted app can produce


class Amplifier:
    """A sink that passes amplified blocks on.

    A block louder than a quieted app can produce means that somebody raised the app's level. Amplifying it a thousand times would be
    dangerously loud, so it is replaced by silence.
    """

    def __init__(self, original: float, sink: Sink):
        self._gain, self._limit, self._sink = original / QUIET, original, sink
        self.blocked = 0

    def __call__(self, block: AudioBlock) -> None:
        x = block.samples
        if len(x):
            loudest = float(np.abs(x).max())
            if not loudest <= LOUDEST:  # also true for damaged samples that are not numbers
                self.blocked += 1
                x = np.zeros_like(x)
            block = AudioBlock(np.clip(x * self._gain, -self._limit, self._limit).astype(np.float32), block.arrived)
        self._sink(block)
