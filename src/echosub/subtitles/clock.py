"""Where playback is on the source timeline."""

from typing import Protocol


class PlaybackClock(Protocol):
    def now(self) -> float | None:
        """Source time, in seconds, of what is being heard right now. None while nothing has been played yet."""
