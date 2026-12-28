"""Everything that was said, kept in memory until EchoSub closes. Must not import Qt.

Sessions come and go; their cues stay here. One press of Start makes one recording, also if a setting is changed while it runs.
"""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime

from .model import Cue
from .store import CueStore


@dataclass(frozen=True)
class Source:
    """Where a session keeps its cues. `zero` gives the performance counter time of source time 0, or None while that is unknown. It is left out
    if the times are those of a video: they mean something by themselves."""

    title: str
    cues: CueStore
    zero: Callable[[], float | None] | None = None


@dataclass
class Recording:
    title: str
    zero: float | None
    began: datetime = field(default_factory=datetime.now)
    _stores: list[tuple[CueStore, float, set[int]]] = field(default_factory=list)  # cues, s to add to their times, cues that were cleared

    @property
    def version(self) -> tuple[int, ...]:
        """Changes whenever the cues do."""
        return tuple(store.version for store, _, _ in self._stores)

    def cues(self) -> list[Cue]:
        out = []
        for store, later, cleared in self._stores:
            shown = (c for c in store.all() if c.id not in cleared)
            out += (replace(c, start=c.start + later, end=c.end + later) for c in shown) if later else shown
        return out


class Transcript:
    """For one thread. `update` has to be called now and then with the sources of the session that runs."""

    def __init__(self):
        self.recordings: list[Recording] = []
        self._known: set[CueStore] = set()
        self._cleared: dict[CueStore, set[int]] = {}
        self._going: Recording | None = None  # the one that a session with a clock adds to

    def begin(self, goes_on: bool = False) -> None:
        """A new session. `goes_on`: the same one with another setting."""
        self._cleared.clear()
        if not goes_on:
            self._going = None

    def update(self, sources: list[Source]) -> None:
        for s in sources:
            cleared = self._cleared.get(s.cues, set())
            if s.cues in self._known or all(c.id in cleared for c in s.cues.all()):
                continue
            zero = s.zero() if s.zero else None
            if s.zero and zero is None:
                continue
            into = self._going if s.zero else None
            if into is None:
                into = Recording(s.title, zero)
                self.recordings.append(into)
                if s.zero:
                    self._going = into
            into._stores.append((s.cues, zero - into.zero if s.zero else 0.0, cleared))
            self._known.add(s.cues)

    def clear(self) -> None:
        """Forget everything so far. What is said from now on is kept again. Subtitles on the screen stay."""
        self._cleared = {store: {c.id for c in store.all()} for store in {*self._known, *self._cleared}}
        self.recordings.clear()
        self._known.clear()
        self._going = None
