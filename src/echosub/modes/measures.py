"""Numbers about a running session, for the main window. Must not import Qt."""

from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class Measures:
    behind: float | None = None  # s from when words are heard to when their subtitles come; 0: they are there in time; None: not known yet
    ahead: float | None = None  # s of what will be heard next that is already here; None: not known, or there is no such thing


class Recent:
    """The middle one of the last few values, so that a single slow pass does not jump out."""

    def __init__(self, count: int = 5):
        self._values: deque[float] = deque(maxlen=count)

    def add(self, value: float) -> None:
        self._values.append(value)

    @property
    def middle(self) -> float | None:
        values = sorted(self._values.copy())  # another thread may add meanwhile
        return values[len(values) // 2] if values else None
