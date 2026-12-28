"""Groups words into cues, and decides what live subtitles show."""

import itertools
import threading
from collections.abc import Iterator
from dataclasses import replace

from ..languages import SENTENCE_END, WITHOUT_SPACES, join
from .clock import PlaybackClock, Steady
from .model import Cue, Word
from .store import CueStore

WIDE = {"zh", "ja", "ko", "yue"}  # their letters are twice as wide
PARTS = 16  # numbers set aside for the cues made from one translated group


LATENCY = 2.9  # s; see WhisperEngine.latency


def longest_cue(delay: float, latency: float = LATENCY, margin: float = 1.0) -> float:
    """Longest cue, in seconds, that can still be complete before its first word is played. `latency`: 95% of words are final by then."""
    return min(6.0, max(1.0, delay - latency - margin))


class CueBuilder:
    """A cue grows as words arrive. Each change is reported as the same id with new content."""

    def __init__(self, ids: Iterator[int] | None = None, max_chars: int = 42, max_seconds: float = 6.0, pause: float = 0.8,
                 least: int | None = None):
        """`ids` gives the numbers of new cues; share one between builders whose cues end up together. A sentence shorter than `least`
        letters does not end a cue."""
        self._max_chars, self._max_seconds, self._pause = max_chars, max_seconds, pause
        self._least = max_chars * 0.4 if least is None else least
        self._cue: Cue | None = None
        self._ids = ids or itertools.count()

    def add(self, words: list[Word], played: float | None = None) -> list[Cue]:
        """New and changed cues, in order. A cue given out before that began before the source time `played` is on screen and no longer grows."""
        changed: dict[int, Cue] = {}
        for w in words:
            c = self._cue
            if c and self._fits(c, w) and (played is None or c.start > played or c.id in changed):
                self._cue = replace(c, end=w.end, text=join(c.text, w.text, w.language))
            else:
                self._cue = Cue(next(self._ids), w.start, w.end, w.text, w.language)
            changed[self._cue.id] = self._cue
        return list(changed.values())

    def _fits(self, c: Cue, w: Word) -> bool:
        share = 0.5 if w.language in WIDE else 1.0
        finished = c.text.endswith(SENTENCE_END) and len(c.text) >= self._least * share
        return (not finished and w.language == c.language and w.start - c.end < self._pause
                and len(c.text) + 1 + len(w.text) <= self._max_chars * share and w.end - c.start <= self._max_seconds)


def split(text: str, count: int, language: str) -> list[str]:
    """`text` in `count` pieces of about the same length, some perhaps empty. Breaks after punctuation if there is some nearby."""
    if count < 2:
        return [text]
    spaced = language not in WITHOUT_SPACES
    places = [i for i, c in enumerate(text) if c == " "] if spaced else list(range(1, len(text)))
    cuts, last = [], 0
    for k in range(1, count):
        aim, reach = len(text) * k / count, len(text) / count * 0.35
        free = [p for p in places if p > last]
        if not free:
            break
        last = min(free, key=lambda p: abs(p - aim) - (reach if text[p - 1] in ".,;:?!…،؛。、，？！" else 0))
        cuts.append(last)
    pieces = [text[a:b].strip() for a, b in zip([0, *cuts], [*cuts, len(text)])]
    return pieces + [""] * (count - len(pieces))


class TranslatingBuilder:
    """Like CueBuilder, but its cues hold the translation. Words are gathered into sentences, because fragments translate badly, and the result is
    cut into cues of a size that can be read, spread over the time in which the sentence was said.

    `translate(text, language)` gives None if a language is not translated; then the text is shown as it was said.
    """

    def __init__(self, translate, ids: Iterator[int] | None = None, max_chars: int = 84, max_seconds: float = 10.0):
        self._translate, self._max_chars = translate, max_chars
        self._groups = CueBuilder(ids, max_chars=180, max_seconds=max_seconds, least=30)
        self._parts: tuple[int, int] = (-1, 0)  # group, and how many cues it had

    def add(self, words: list[Word], played: float | None = None) -> list[Cue]:
        out: list[Cue] = []
        for group in self._groups.add(words, played):
            text, language = self._translate(group.text, group.language), self._translate.target
            translated = text is not None
            if not translated:
                text, language = group.text, group.language
            count = min(PARTS, max(1, -(-len(text) * (2 if language in WIDE else 1) // self._max_chars)))
            pieces = split(text, count, language)
            originals = split(group.text, count, group.language) if translated and self._translate.keep_original else [""] * count
            before = self._parts[1] if self._parts[0] == group.id else 0
            self._parts = (group.id, count)
            start, whole = group.start, sum(map(len, pieces)) or 1
            for k in range(max(count, before)):
                piece = pieces[k] if k < count else ""
                end = start + (group.end - group.start) * len(piece) / whole
                out.append(Cue(group.id * PARTS + k, start, end, piece, language, originals[k] if k < count else ""))
                start = end
        return out


def make_builder(translate, ids: Iterator[int] | None = None, max_chars: int = 84, max_seconds: float = 6.0):
    """`translate` is None if subtitles show what was said."""
    if translate is None:
        return CueBuilder(ids, max_chars=max_chars, max_seconds=max_seconds)
    return TranslatingBuilder(translate, ids, max_chars, max_seconds)


class TimedCaptions:
    """What to show when playback is delayed or read ahead: the cue belonging to what is being heard."""

    def __init__(self, clock: PlaybackClock, delay: float, latency: float = LATENCY, translate=None):
        # A translated group may be longer: it stops growing when it comes on screen anyway, and fragments translate badly.
        longest = 10.0 if translate else longest_cue(delay, latency)
        self._builder, self._clock, self.store = make_builder(translate, max_seconds=longest), clock, CueStore()
        self._steady = Steady()

    def add(self, words: list[Word]) -> None:
        now = self._clock.now()
        self.store.put(self._builder.add(words, now), now)

    def lines(self) -> list[Cue]:
        now = self._clock.now()
        cue = None if now is None else self.store.at(self._steady(now))
        return [cue] if cue else []


class LiveCaptions:
    """What to show when nothing is delayed: the newest cue, with the one before it above. Any thread may call it.

    Live subtitles have no playback clock. A cue is shown as soon as it is ready and stays long enough to read.
    """

    def __init__(self, lines: int = 2, translate=None):
        self._builder, self._count = make_builder(translate, max_chars=42), lines
        self.store = CueStore()  # everything, for the transcript
        self._lock = threading.Lock()
        self._shown: dict[int, tuple[Cue, float]] = {}  # with the time each last changed

    def add(self, words: list[Word], now: float) -> None:
        cues = self._builder.add(words)  # one thread adds; translating takes a moment, and `lines` must not wait for it
        self.store.put(cues)
        with self._lock:
            for cue in cues:
                before = self._shown.pop(cue.id, None)
                if cue.text:
                    self._shown[cue.id] = (cue, before[1] if before and before[0].text == cue.text else now)
            for old in sorted(self._shown)[: -self._count]:
                del self._shown[old]

    def lines(self, now: float) -> list[Cue]:
        with self._lock:
            return [cue for _, (cue, changed) in sorted(self._shown.items()) if now - changed < self._reading_time(cue)]

    @staticmethod
    def _reading_time(cue: Cue) -> float:
        return min(6.0, max(2.5, 1.5 + 0.07 * len(cue.text)))
