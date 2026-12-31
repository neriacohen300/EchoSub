"""Everything that was said, kept in memory until EchoSub closes. Must not import Qt.

Sessions come and go; their cues stay here. One press of Start makes one recording, also if a setting is changed while it runs.
What the user corrects is kept beside the cues, which belong to the session and stay as they were heard.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from .model import Cue
from .store import CueStore


NO_VIDEO = 1e6  # s, 11 days. Live streams that count from 1970 or from their beginning are far beyond it; their transcript begins at 0


@dataclass(frozen=True)
class Source:
    """Where a session keeps its cues. `zero` gives the performance counter time of source time 0, or None while that is unknown. It is left out
    if the times are those of a video: they mean something by themselves."""

    title: str
    cues: CueStore
    zero: Callable[[], float | None] | None = None
    file: Path | None = None  # that the subtitles belong to


@dataclass
class Recording:
    title: str
    zero: float | None
    began: datetime = field(default_factory=datetime.now)
    file: Path | None = None
    _stores: list[tuple[CueStore, float, set[int]]] = field(default_factory=list)  # cues, s to add to their times, cues that were cleared
    _corrected: dict[tuple[int, int], tuple[Cue, str, str]] = field(default_factory=dict)  # by store and cue: the cue as heard, then text and original as they should be
    _before: list[dict] = field(default_factory=list)  # what `_corrected` was before each change
    _changes: int = 0

    @property
    def version(self) -> tuple[int, ...]:
        """Changes whenever the cues do."""
        return self._changes, *(store.version for store, _, _ in self._stores)

    def _rows(self) -> list[tuple[tuple[int, int], Cue, Cue]]:
        """Store and number of each cue, the cue as heard, and as it is shown."""
        out = []
        for n, (store, later, cleared) in enumerate(self._stores):
            for c in store.all():
                if c.id in cleared:
                    continue
                heard, text, original = self._corrected.get((n, c.id), (None, "", ""))
                # A cue that has grown since is shown as heard, or its new words would be lost
                shown = replace(c, text=text, original=original) if heard and (heard.text, heard.original) == (c.text, c.original) else c
                if shown.text:
                    out.append(((n, c.id), c, replace(shown, start=max(0.0, c.start + later), end=max(0.0, c.end + later)) if later else shown))
        return out

    def cues(self) -> list[Cue]:
        return [shown for _, _, shown in self._rows()]

    def correct(self, cue: Cue, text: str) -> bool:
        """Gives `cue`, one of `cues()`, another text. An empty one removes it. False if it is no longer there, or nothing changes."""
        text = "\n".join(filter(None, (" ".join(line.split()) for line in text.splitlines())))
        return self._change([(key, heard, text, cue.original if text else "") for key, heard, shown in self._rows() if shown == cue and shown.text != text][:1])

    def replace_all(self, old: str, new: str) -> int:
        """Everywhere, whatever the case, also inside words: Hebrew joins small words to the next one. Returns the number of subtitles changed."""
        found, new = re.compile(r"[^\S\n]+".join(map(re.escape, old.split())), re.IGNORECASE), " ".join(new.split())
        if not old.strip():
            return 0
        out = []
        for key, heard, shown in self._rows():
            text, original = (found.sub(lambda _: new, t) for t in (shown.text, shown.original))
            if (text, original) != (shown.text, shown.original):
                out.append((key, heard, text if new else re.sub(r"[^\S\n]{2,}", " ", text).strip(), original))
        self._change(out)
        return len(out)

    def _change(self, changes: list[tuple[tuple[int, int], Cue, str, str]]) -> bool:
        if changes:
            self._before.append(self._corrected)
            self._corrected = self._corrected | {key: (heard, text, original) for key, heard, text, original in changes}
            self._changes += 1
        return bool(changes)

    def undo(self) -> bool:
        """Takes the last correction back."""
        if self._before:
            self._corrected = self._before.pop()
            self._changes += 1
            return True
        return False


def dated_name(recording: Recording) -> str:
    """For a file: without what Windows does not allow in names, and short enough for any folder."""
    title = " ".join(re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", recording.title).split())[:80].strip(" .")
    return f"EchoSub {recording.began:%Y-%m-%d %H.%M}" + (f" {title}" if title else "")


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
            if s.zero is None:
                for r in self.recordings:
                    if any(store is s.cues for store, _, _ in r._stores):
                        r.title = s.title  # that of a video becomes known a little later
            if s.cues in self._known or all(c.id in cleared for c in s.cues.all()):
                continue
            zero = s.zero() if s.zero else None
            if s.zero and zero is None:
                continue
            into = self._going if s.zero else None
            if into is None:
                into = Recording(s.title, zero, file=s.file)
                self.recordings.append(into)
                if s.zero:
                    self._going = into
            first = next((c.start for c in s.cues.all() if c.id not in cleared), 0.0)
            into._stores.append((s.cues, zero - into.zero if s.zero else -first if first > NO_VIDEO else 0.0, cleared))
            self._known.add(s.cues)

    def clear(self) -> None:
        """Forget everything so far. What is said from now on is kept again. Subtitles on the screen stay."""
        self._cleared = {store: {c.id for c in store.all()} for store in {*self._known, *self._cleared}}
        self.recordings.clear()
        self._known.clear()
        self._going = None
