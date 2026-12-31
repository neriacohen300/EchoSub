"""Turns continuous audio into words that never change once given out.

Audio since the last cut is transcribed again and again as it grows. A word is committed when two passes in a row agree
on it, when the speaker has paused, when it has waited long enough, or when its deadline has come. Whisper's word times move a little from pass to
pass, so new results are matched to committed words by their text, with time only breaking ties. That is what prevents
repeated and missing words.
"""

import time
import unicodedata
from collections.abc import Callable

import numpy as np

from ..languages import SENTENCE_END, join
from ..subtitles.model import Word
from . import SPEECH_RATE as RATE
from .engine import UNHEARD, Engine
from .language import LanguageTracker

KEEP = 10.0  # s of finished audio kept as listening context
FORGET = 3.0  # s of silence after which earlier audio is no longer useful context
PAUSE = 0.6  # s of silence after speech that ends a stretch
LEAD = 0.3  # s kept before speech
NEW_AUDIO = 0.9  # s of new audio needed for another pass
MAX_WINDOW = 15.0  # s; beyond this, cut after committed words
FULL_WINDOW = 25.0  # s; beyond this, commit even without agreement (Whisper sees 30 s at once)
SETTLED = 1.0  # s of audio that must follow a word before agreement counts; what comes next corrects many words
MAX_WAIT = 4.0  # s; a word Whisper keeps changing its mind about would otherwise hold up all words after it
DETECT_EVERY = 3.0  # s of new audio between language checks
DETECT_SHARE = 4  # but at least this many times as long as a check takes: on the processor one costs as much as a whole pass
DETECT_MIN = 1.5  # s of speech needed for the first language check
CONTEXT_CHARS = 200


def normal(text: str) -> str:
    """For comparing words: no case, punctuation or Hebrew vowel points."""
    kept = (c for c in unicodedata.normalize("NFKD", text.lower()) if unicodedata.category(c)[0] in "LN")
    return "".join(kept)


PERCENT = {"percent", "אחוז", "אחוזים"}


def split(whole: Word, first: Word, second: Word) -> float:
    """What it costs to take one word and two for the same: nothing for "rockstar" and "rock star" or "90%" and "90 percent", half a mistake
    if the second is most of the whole, as in "ומחולק" and "הוא מחולק"."""
    x, y, z = normal(whole.text), normal(first.text), normal(second.text)
    if y and z and (x == y + z or (x == y and "%" in whole.text and "%" not in first.text and z in PERCENT)):
        return 0
    return 0.5 if len(z) >= 3 and x != z and x.endswith(z) and 2 * len(z) > len(x) else 2


def after_committed(committed: list[Word], words: list[Word]) -> int:
    """How many of `words` are already committed, given that `committed` were said first in the same audio.

    Finds the beginning of `words` that is most similar to `committed` by edit distance.
    """
    if not committed:
        return 0
    a, b = ([(normal(w.text), "%" in w.text) for w in each] for each in (committed, words))
    row, above = list(range(len(b) + 1)), []
    for i, x in enumerate(a, 1):
        above2, above, row = above, row, [i]
        for j, y in enumerate(b, 1):
            cost = min(above[j - 1] + (x != y), above[j] + 1, row[j - 1] + 1)
            if j > 1 and above[j - 2] < cost:
                cost = min(cost, above[j - 2] + split(committed[i - 1], words[j - 2], words[j - 1]))
            if i > 1 and above2[j - 1] < cost:
                cost = min(cost, above2[j - 1] + split(words[j - 1], committed[i - 2], committed[i - 1]))
            row.append(cost)
    end = committed[-1].end

    def apart(j: int) -> float:
        # Between equally similar beginnings, the one ending when the committed words ended. Do not look at the next word:
        # after a pause it is far away, and a word that was only respelled would be given out twice.
        return abs((words[j - 1].end if j else words[0].start) - end) if words else 0.0

    return min(range(len(b) + 1), key=lambda j: (row[j], apart(j)))


class StreamingTranscriber:
    """Not thread-safe; used by one worker."""

    def __init__(self, engine: Engine, find_speech: Callable[[np.ndarray], list[tuple[float, float]]],
                 language: LanguageTracker, start: int = 0):
        self._engine, self._find_speech, self._language = engine, find_speech, language
        self._start = start  # position of the window's first sample, at 16 kHz
        self._audio = np.zeros(0, np.float32)
        self._committed: list[Word] = []  # those said inside the window
        self._last: Word | None = None  # last committed word, also after it left the window
        self._previous: list[Word] = []  # uncommitted words of the previous pass
        self._context = ""  # words said before the window; Whisper skips words it is told were already said
        self._done = start  # everything before this is finished: transcribed up to a pause
        self._passed = self._detected = start  # how much audio the last pass and language check had seen
        self._detect_every = DETECT_EVERY
        self._one_pass = getattr(engine, "slow", False)  # never two passes in one step
        self._unheard = 0.0  # s at the end that the last pass may have left out
        self.passes = 0

    @property
    def end(self) -> int:
        """Position up to which audio has been received."""
        return self._start + len(self._audio)

    @property
    def tentative(self) -> list[Word]:
        """Words heard in the last pass that may still change."""
        return list(self._previous)

    @property
    def settled(self) -> int:
        """Position up to which the words are final, or nothing was said."""
        if self._previous:
            return int(self._previous[0].start * RATE)
        return max(self._done, self.end - int(self._unheard * RATE)) if self._language.current else self._done

    def add(self, audio: np.ndarray) -> None:
        self._audio = np.concatenate((self._audio, audio))

    def skip_to(self, position: int) -> None:
        """Forget the window and continue at a later position."""
        self._start, self._audio = position, np.zeros(0, np.float32)
        self._committed, self._previous, self._context = [], [], ""
        self._done = self._passed = self._detected = position

    def step(self, commit_before: float | None = None, final: bool = False) -> list[Word]:
        """Transcribe what is new and return newly committed words.

        `commit_before`: words starting before this time are due on screen, so the best current text is committed.
        `final`: no more audio will come; commit everything.
        """
        out: list[Word] = []
        length = len(self._audio) / RATE
        done = (self._done - self._start) / RATE
        everything = self._find_speech(self._audio) if length >= 0.1 else []
        speech = [(max(s, done), e) for s, e in everything if e > done + 0.05]
        if not speech:
            self._previous = []
            last = everything[-1][1] if everything else 0.0
            if final or not everything or length - last > FORGET:
                self._cut(self.end - int((0 if final else LEAD) * RATE))
            return out
        # Everything up to the last real pause is complete.
        complete = 0.0  # the end of speech that nothing can change any more, if it was not transcribed on its own
        ended = [e for (_, e), after in zip(speech, [s for s, _ in speech[1:]] + [None])
                 if after is not None or final or length - e >= PAUSE]
        if ended:
            following = next((s for s, _ in speech if s > ended[-1]), None)
            cut = min(ended[-1] + LEAD, length if following is None else (ended[-1] + following) / 2)
            if following is not None and self._one_pass:
                complete = cut
        if ended and not complete:
            out += self._commit(self._pass(self._audio[: int(cut * RATE)], undecided_ok=True))
            self._previous = []
            self._done = max(self._done, self._start + int(cut * RATE))
            self._forget_old(everything)
            if following is None:
                return out
        if self.end - self._passed < NEW_AUDIO * RATE and commit_before is None:
            return out
        # What was said before `complete` is not heard again.
        words = self._pass(self._audio, undecided_ok=False, goes_on=self._one_pass and complete <= length - UNHEARD)
        if words is None:
            return out
        agreed = 0
        for a, b in zip(self._previous, words):
            if normal(a.text) != normal(b.text) or b.end > self.end / RATE - SETTLED:
                break
            agreed += 1
        if len(self._audio) > FULL_WINDOW * RATE:
            agreed = max(agreed, len(words) - 1)
        agreed = max(agreed, sum(w.end < self.end / RATE - MAX_WAIT for w in words))
        if complete:
            agreed = max(agreed, sum(w.start < self._start / RATE + complete for w in words))
            self._done = max(self._done, self._start + int(complete * RATE))
        if commit_before is not None:
            agreed = max(agreed, sum(w.start < commit_before for w in words))
        out += self._commit(words[:agreed])
        self._previous = words[agreed:]
        self._forget_old(everything)
        if len(self._audio) > MAX_WINDOW * RATE and self._committed:
            sentences = [w for w in self._committed if w.text.endswith(SENTENCE_END)]
            self._cut(int((sentences or self._committed)[-1].end * RATE))
        return out

    def _forget_old(self, speech: list[tuple[float, float]]) -> None:
        """Keep up to KEEP seconds of finished audio, because Whisper hears words better with what came before them.

        `speech` is relative to the window start. The cut goes into a pause, never into a word.
        """
        start = self._start
        for (_, before), (after, _) in zip(speech, speech[1:]):
            cut = start + int((before + after) / 2 * RATE)
            if after - before > FORGET or self._done - self._start > KEEP * RATE:
                self._cut(min(cut, self._done))

    def _pass(self, audio: np.ndarray, undecided_ok: bool, goes_on: bool = False) -> list[Word] | None:
        """Uncommitted words in `audio`, which begins at the window start. None if the language is not known yet. `goes_on`: see Engine."""
        if not self._language.fixed:
            fresh = audio[max(0, self._done - self._start) :]  # finished audio may be in the previous language
            seconds = len(fresh) / RATE
            due = self._language.current is None or self.end - self._detected >= self._detect_every * RATE
            if due and (seconds >= DETECT_MIN or (undecided_ok and self._language.current is None)):
                before = self._language.current
                began = time.perf_counter()
                self._language.update(self._engine.detect(fresh))
                self._detect_every = max(DETECT_EVERY, DETECT_SHARE * (time.perf_counter() - began))
                self._detected = self.end
                if before != self._language.current:
                    audio = fresh
                    self._cut(self._done)
                    self._previous, self._committed, self._context = [], [], ""
            if self._language.current is None:
                return [] if undecided_ok else None
        self._passed = self.end
        self.passes += 1
        offset = self._start / RATE
        self._unheard = UNHEARD if goes_on else 0.0
        words = [Word(w.text, w.start + offset, w.end + offset, w.probability, w.language)
                 for w in self._engine.transcribe(audio, self._language.current, self._context, **({"goes_on": True} if goes_on else {}))]
        words = words[after_committed(self._committed, words) :]
        # A cut lies right behind a committed word, whose tail may be heard again.
        if words and not self._committed and self._last and words[0].start - self._last.end < 0.3 \
                and words[0].end - words[0].start < 0.6 and normal(words[0].text) == normal(self._last.text):
            words = words[1:]
        return words

    def _commit(self, words: list[Word] | None) -> list[Word]:
        out = []
        for w in words or []:
            if self._last and w.start < self._last.end:  # keep times in order
                start = self._last.end
                w = Word(w.text, start, max(w.end, start + 0.02), w.probability, w.language)
            self._last = w
            out.append(w)
        self._committed += out
        return out

    def _cut(self, position: int) -> None:
        position = min(position, self.end)
        if position <= self._start:
            return
        self._audio = self._audio[position - self._start :]
        self._start = position
        self._done = max(self._done, position)
        gone = [w for w in self._committed if (w.start + w.end) / 2 <= position / RATE]
        self._committed = self._committed[len(gone) :]
        text = self._context
        for w in gone:
            text = join(text, w.text, w.language)
        self._context = text if len(text) <= CONTEXT_CHARS else (text[-CONTEXT_CHARS:].partition(" ")[2] or text[-CONTEXT_CHARS:])
