"""48 kHz stereo from the timeline as 16 kHz mono for speech recognition."""

import numpy as np

from .timeline import Timeline

HALF = 48  # filter length on each side, in 48 kHz samples (1 ms)


def _low_pass() -> np.ndarray:
    n = np.arange(-HALF, HALF + 1)
    h = np.sinc(n * 2 * 7300 / 48000) * np.kaiser(len(n), 7)
    return (h / h.sum()).astype(np.float32)


FILTER = _low_pass()


class SpeechAudio:
    """Reads a timeline at 16 kHz. Sample i is always timeline position 3 * i, however the reads are divided."""

    def __init__(self, timeline: Timeline):
        self._timeline = timeline

    @property
    def start(self) -> int:
        return -(-(self._timeline.start + HALF) // 3)

    @property
    def end(self) -> int:
        return max(0, (self._timeline.end - HALF) // 3)

    def read(self, position: int, count: int) -> np.ndarray:
        if count <= 0:
            return np.zeros(0, np.float32)
        x = self._timeline.read(position * 3 - HALF, (count - 1) * 3 + 2 * HALF + 1).mean(1)
        # Only every third output is needed, so compute just those.
        return np.lib.stride_tricks.sliding_window_view(x, 2 * HALF + 1)[::3] @ FILTER
