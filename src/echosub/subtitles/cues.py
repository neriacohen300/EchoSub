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
LINE = 42  # letters in a line of TV captions, as Netflix asks for
NEW_SPEAKER = "- "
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
                self._cue = Cue(next(self._ids), w.start, w.end, w.text, w.language, turn=w.turn)
            changed[self._cue.id] = self._cue
        return list(changed.values())

    def _fits(self, c: Cue, w: Word) -> bool:
        share = 0.5 if w.language in WIDE else 1.0
        finished = c.text.endswith(SENTENCE_END) and len(c.text) >= self._least * share
        return (not finished and not w.turn and w.language == c.language and w.start - c.end < self._pause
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


def wrap(text: str, lines: int, language: str) -> str | None:
    """`text` in at most `lines` (1 or 2) short lines of about the same length, or None if it is too long for that."""
    longest = LINE // 2 if language in WIDE else LINE
    if len(text) <= longest:
        return text
    if lines < 2:
        return None
    spaced = language not in WITHOUT_SPACES
    places = [i for i in range(1, len(text)) if (text[i] == " " or not spaced) and i <= longest and len(text[i:].strip()) <= longest]
    if not places:
        return None
    best = min(places, key=lambda i: abs(i - len(text) / 2) - (len(text) * 0.15 if text[i - 1] in ".,;:?!…،؛。、，？！" else 0))
    return f"{text[:best].strip()}\n{text[best:].strip()}"


class TvBuilder:
    """Like CueBuilder, but in the way of television: at most `lines` short lines, and a dash where another person starts. Two people who take
    turns quickly share a cue, with a line each."""

    def __init__(self, ids: Iterator[int] | None = None, lines: int = 2, max_seconds: float = 6.0, pause: float = 0.8):
        self._lines, self._max_seconds, self._pause = lines, max_seconds, pause
        self._least = LINE * lines * 0.4  # letters; a shorter sentence does not end a cue
        self._ids = ids or itertools.count()
        self._cue: Cue | None = None
        self._said: list[str] = []  # by one person each

    def add(self, words: list[Word], played: float | None = None) -> list[Cue]:
        """As CueBuilder.add."""
        changed: dict[int, Cue] = {}
        for w in words:
            c, text = self._cue, None
            if c and self._goes_on(c, w) and (played is None or c.start > played or c.id in changed):
                said = [*self._said, NEW_SPEAKER + w.text] if w.turn else [*self._said[:-1], join(self._said[-1], w.text, w.language)]
                text = self._arrange(said, w.language)
            if text is None:
                said = [(NEW_SPEAKER if w.turn else "") + w.text]
                self._cue = Cue(next(self._ids), w.start, w.end, said[0], w.language, turn=w.turn)
            else:
                self._cue = replace(c, end=w.end, text=text)
            self._said = said
            changed[self._cue.id] = self._cue
        return list(changed.values())

    def _goes_on(self, c: Cue, w: Word) -> bool:
        share = 0.5 if w.language in WIDE else 1.0
        finished = c.text.endswith(SENTENCE_END) and len(c.text) >= self._least * share and not w.turn
        return not finished and w.language == c.language and w.start - c.end < self._pause and w.end - c.start <= self._max_seconds

    def _arrange(self, said: list[str], language: str) -> str | None:
        """None if it does not fit."""
        if len(said) == 1:
            return wrap(said[0], self._lines, language)
        lines = [wrap(s, 1, language) for s in said]
        return "\n".join(lines) if len(said) <= self._lines and None not in lines else None


class TranslatingBuilder:
    """Like CueBuilder, but its cues hold the translation. Words are gathered into sentences, because fragments translate badly, and the result is
    cut into cues of a size that can be read, spread over the time in which the sentence was said.

    `translate(text, language)` gives None if a language is not translated; then the text is shown as it was said.
    """

    def __init__(self, translate, ids: Iterator[int] | None = None, max_chars: int = 84, max_seconds: float = 10.0, tv: int = 0):
        """`tv`: how many short lines a cue may have in the way of television, or 0."""
        self._translate, self._max_chars, self._tv = translate, LINE * tv or max_chars, tv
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
            if self._tv:
                text = (NEW_SPEAKER if group.turn else "") + text
                while count < PARTS and any(wrap(p, self._tv, language) is None for p in split(text, count, language)):
                    count += 1
            pieces = split(text, count, language)
            originals = split(group.text, count, group.language) if translated and self._translate.keep_original else [""] * count
            before = self._parts[1] if self._parts[0] == group.id else 0
            self._parts = (group.id, count)
            start, whole = group.start, sum(map(len, pieces)) or 1
            for k in range(max(count, before)):
                piece = pieces[k] if k < count else ""
                shown = self._tv and wrap(piece, self._tv, language) or piece
                end = start + (group.end - group.start) * len(piece) / whole
                out.append(Cue(group.id * PARTS + k, start, end, shown, language, originals[k] if k < count else ""))
                start = end
        return out


def make_builder(translate, ids: Iterator[int] | None = None, max_chars: int = 84, max_seconds: float = 6.0, tv: int = 0):
    """`translate` is None if subtitles show what was said. `tv`: lines of a cue in the way of television, or 0 for the usual way."""
    if tv and translate is None:
        return TvBuilder(ids, tv, max_seconds)
    if translate is None:
        return CueBuilder(ids, max_chars=max_chars, max_seconds=max_seconds)
    if translate.keep_original:
        tv = min(tv, 1)  # the original has the other line
    return TranslatingBuilder(translate, ids, max_chars, max_seconds, tv)


class TimedCaptions:
    """What to show when playback is delayed or read ahead: the cue belonging to what is being heard."""

    def __init__(self, clock: PlaybackClock, delay: float, latency: float = LATENCY, translate=None, tv: bool = False):
        # A translated group may be longer: it stops growing when it comes on screen anyway, and fragments translate badly.
        longest = 10.0 if translate else longest_cue(delay, latency)
        self._builder, self._clock, self.store = make_builder(translate, max_seconds=longest, tv=2 * tv), clock, CueStore()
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

    def __init__(self, lines: int = 2, translate=None, tv: bool = False):
        if tv and translate and translate.keep_original:
            lines = 1  # which is two with the original
        self._builder, self._count = make_builder(translate, max_chars=42, tv=int(tv)), lines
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
