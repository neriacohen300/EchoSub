"""All cues of a session, and which one belongs on screen at a moment of the source timeline."""

import threading
from bisect import bisect_left, bisect_right

from .model import Cue

SHORTEST = 1.2  # s a cue stays up if nothing follows, so a single word can be read
LINGER = 0.3  # s a cue stays up after its last word if nothing follows
BRIDGE = 1.0  # s; a shorter pause before the next cue is not left empty, because vanishing for a moment looks like flicker


class CueStore:
    """Any thread may call it. Cue times never change here: a late cue is shown for what is left of its time, or not at all."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cues: list[Cue] = []  # by start time, then id
        self._keys: list[tuple[float, int]] = []
        self._known: dict[int, tuple[float, int]] = {}
        self.on_time = self.late = self.missed = 0
        self.version = 0  # changes with every change

    def put(self, cues: list[Cue], now: float | None = None) -> None:
        """Add new cues, or replace those with the same id. `now` is the playback time, used only to count late ones."""
        with self._lock:
            self.version += bool(cues)
            for cue in cues:
                key = (cue.start, cue.id)
                old = self._known.get(cue.id)
                if old == key and cue.text:
                    self._cues[bisect_left(self._keys, key)] = cue
                    continue
                if old:  # moved or withdrawn
                    at = bisect_left(self._keys, old)
                    del self._cues[at], self._keys[at], self._known[cue.id]
                if not cue.text:
                    continue
                at = bisect_left(self._keys, key)
                self._cues.insert(at, cue)
                self._keys.insert(at, key)
                self._known[cue.id] = key
                if old:
                    continue
                if now is None or now <= cue.start:
                    self.on_time += 1
                elif now < max(cue.end + LINGER, cue.start + SHORTEST):
                    self.late += 1
                else:
                    self.missed += 1

    def at(self, time: float) -> Cue | None:
        with self._lock:
            i = bisect_right(self._keys, (time, float("inf"))) - 1
            if i < 0:
                return None
            cue = self._cues[i]
            until = max(cue.end + LINGER, cue.start + SHORTEST)
            if i + 1 < len(self._cues) and self._cues[i + 1].start < until + BRIDGE:
                return cue
            return cue if time < until else None

    def all(self) -> list[Cue]:
        with self._lock:
            return list(self._cues)

    def remove_from(self, time: float) -> None:
        """Drop the cues that start at `time` or later."""
        with self._lock:
            self.version += 1
            i = bisect_left(self._keys, (time, -1))
            for cue in self._cues[i:]:
                del self._known[cue.id]
            del self._cues[i:], self._keys[i:]
