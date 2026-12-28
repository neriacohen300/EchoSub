"""Where playback is on the source timeline."""

from typing import Protocol


class PlaybackClock(Protocol):
    def now(self) -> float | None:
        """Source time, in seconds, of what is being heard right now. None while nothing has been played yet."""


JITTER = 0.3  # s; positions are reported not quite exactly, and a smaller step back is not a skip


class Steady:
    """Keeps a position from trembling, which at the border of two subtitles would show the first one again for a moment."""

    def __init__(self):
        self._of, self._last = None, 0.0

    def __call__(self, now: float, of: object = None) -> float:
        """`of`: what the position belongs to, such as the video."""
        if self._of is not of or not 0 < self._last - now < JITTER:
            self._of, self._last = of, now
        return self._last
