"""Finds where the subtitles of a file belong, by comparing them with a little of what is said. Must not import Qt.

Every word that was heard votes for each place where the file has it. Wrong places get scattered votes; the right one gets nearly all. Rare
words count more. So the place is found from anywhere in a film, and wrongly heard words do no harm.
"""

import math
import re
import threading
import unicodedata
from bisect import bisect_right
from collections import defaultdict

import numpy as np

from ..languages import WITHOUT_SPACES
from .load import Script
from .model import Cue, Word

SPANS = (6.0, 12.0, 25.0, 50.0, 100.0)  # s of the latest speech that are compared: short ones notice a skip soon, long ones find what is hard to hear
SHORT = 6.0, 30.0, 0.4, 2.0  # so little speech must fit better: up to these s, the next three numbers are those for ENOUGH, SHARE and AHEAD
RECENT = 20.0  # s that tell the exact time: with more, a film at another speed is always shown too late or early. Translated words need all of SPANS
KEEP = 180.0  # s of speech remembered
BIN = 0.25  # s
NEAR = 1.0  # s; a word may be this far from where the file has it: only the beginning and end of a subtitle are known
ENOUGH = 22.0  # points for a place; a word that the file has once in a film gives about 8
SHARE = 0.25  # of all points that the words could give
AHEAD = 1.7  # times the points of the next best place
KEPT = 0.10  # share of the points below which a place that was found counts as lost
LEAST_LOST = 60.0  # s of speech, and as many points, before it does
# Long before that, the lines are hidden: points of the latest speech that are looked at, share below which it does not fit, and above which it fits again.
# Computed with real meetings: the right place looks wrong in under 0.1% of the moments, translated in about 1%; 9 of 10 wrong ones are seen at once
DOUBT = 60.0, 0.12, 0.30
DOUBT_TRANSLATED = 200.0, 0.08, 0.15
SAME = 0.8  # s; a smaller difference is the same place, known better
PAUSE = 0.25  # s without a word, after which somebody begins to speak
SURE = 4.0  # times the error that its measuring may have, before another speed is believed; more with translated words
SURE_TRANSLATED = 6.0
STEP = 0.12  # s; smaller corrections are left out
RATES = (1.0, 25 / 23.976, 23.976 / 25, 25 / 24, 24 / 25)  # source seconds for each second of the file: films run faster on European television
_HEBREW_PREFIX = re.compile(r"^(?:ו?(?:ש|כש|מ|ל|ב|כ|ה)?)(?=[א-ת]{3,}$)")


def tokens(text: str, language: str) -> list[str]:
    """The words of a text, as they are compared."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    if language in WITHOUT_SPACES:
        letters = [c for c in text if c.isalnum()]
        return ["".join(pair) for pair in zip(letters, letters[1:])]
    found = re.findall(r"\w+", re.sub(r"['’׳״\"]", "", text))
    return [_HEBREW_PREFIX.sub("", w) for w in found] if language == "he" else found


class Follower:
    """`heard` belongs to one thread at a time; the rest may be called from any. `translate(text, language)` gives a text in the language of the
    file, or None; without it only speech in that language is compared."""

    def __init__(self, script: Script, translate=None):
        self.script, self._translate = script, translate
        self._lock = threading.Lock()
        self._starts = [c.start for c in script.cues]
        places: dict[str, list[tuple[float, bool]]] = defaultdict(list)
        for c in script.cues:
            said = tokens(c.text, script.language)
            for i, word in enumerate(said):
                places[word].append((c.start + (c.end - c.start) * 0.9 * i / len(said), i < 2))
        count = sum(map(len, places.values()))
        self._places = {w: np.array([t for t, _ in p]) for w, p in places.items()}
        self._first = {w: np.array([f for _, f in p]) for w, p in places.items()}
        self._weight = {w: math.log(count / len(p)) for w, p in places.items()}
        self._unknown = math.log(count or 1)
        self._heard: list[tuple[float, str]] = []  # when, and which word
        self._waiting: list[Word] = []  # of a sentence that is not finished, to be translated
        self._found: list[tuple[float, float, float] | tuple[float, None, None]] = []  # from which source time on, source time of the file's 0, rate
        self._begins: list[float] = []  # where somebody began to speak after a pause
        self._ended = float("-inf")  # the last word
        self._other = False  # the speech is in another language than the file
        self._timed = float("-inf")  # when the speed was last looked at
        self._hidden: tuple[float, float] | None = None  # the place, while what is said does not fit it: after a skip, or in an advertisement
        self._reached = float("-inf")  # the furthest that was heard
        self._by_hand = False  # the user chose the place, and nothing that was heard has confirmed it
        self.version = 0

    # What the file has at a moment

    @property
    def placed(self) -> bool:
        with self._lock:
            return bool(self._found) and self._found[-1][1] is not None

    def place(self, time: float) -> tuple[float, float] | None:
        """Source time of the file's beginning, and rate, as they are at the source time `time`."""
        with self._lock:
            if not self._found:
                return None
            _, zero, rate = self._found[max(0, bisect_right(self._found, time, key=lambda f: f[0]) - 1)]
            return None if zero is None else (zero, rate)

    def at(self, time: float) -> Cue | None:
        """The subtitle for the source time `time`, with times of the source."""
        if not (place := self.place(time)):
            return None
        zero, rate = place
        inside = (time - zero) / rate
        i = bisect_right(self._starts, inside) - 1
        if i < 0 or inside >= self.script.cues[i].end:
            return None
        c = self.script.cues[i]
        return Cue(c.id, zero + c.start * rate, zero + c.end * rate, c.text, c.language)

    def line(self, time: float) -> int | None:
        """Number of the last line that began before the source time `time`."""
        if not (place := self.place(time)):
            return None
        i = bisect_right(self._starts, (time - place[0]) / place[1]) - 1
        return i if i >= 0 else None

    def put(self, time: float, zero: float, rate: float = 1.0) -> None:
        """The user knows the place: at the source time `time` the file began at `zero`."""
        with self._lock:
            self._found, self._hidden, self._by_hand = [(time, zero, rate)], None, True
            self.version += 1

    def nearer(self, zero: float, rate: float) -> float:
        """A better `zero`, by all that was heard, for a place that is about right. For the thread that calls `heard`."""
        return self._exact(self._heard, (zero, rate))[0] if self._heard else zero

    # Finding it

    def heard(self, words: list[Word]) -> bool:
        """New words, with source times. True if the place changed."""
        for w in words:
            if not self._begins or not 0 <= w.start - self._ended < PAUSE:
                self._begins.append(w.start)
            self._ended = w.end
        self._begins = [t for t in self._begins if words[-1].end - KEEP < t <= words[-1].end] if words else self._begins
        said = self._understood(words)
        if not said:
            return False
        first, last = said[0][0], said[-1][0]
        self._reached = max(self._reached, last)
        # What was heard before at the same time is replaced: the user went back
        self._heard = sorted([h for h in self._heard if last - KEEP < h[0] <= last + KEEP and not first <= h[0] <= last] + said)
        return self._search(last)

    def _understood(self, words: list[Word]) -> list[tuple[float, str]]:
        language = self.script.language
        same = [w for w in words if w.language == language or not language or not w.language]
        self._other = len(same) < len(words)
        out = []
        for w in same:
            parts = tokens(w.text, language)
            out += [(w.start + (w.end - w.start) * i / len(parts), part) for i, part in enumerate(parts)]
        if self._translate:
            for w in words:
                if w.language == language:
                    continue
                self._waiting.append(w)
                if w.text.endswith((".", "?", "!", "。", "؟")) or w.end - self._waiting[0].start > 8:
                    out += self._translated()
        return sorted(out)

    def _translated(self) -> list[tuple[float, str]]:
        words, self._waiting = self._waiting, []
        text = self._translate(" ".join(w.text for w in words), words[0].language)
        said = tokens(text or "", self.script.language)
        start, end = words[0].start, words[-1].end
        return [(start + (end - start) * i / len(said), word) for i, word in enumerate(said)]

    def _search(self, now: float) -> bool:
        current = self.place(now) or self._hidden
        changed = current is not None and self._doubt(now, current)
        for span in SPANS:
            said = [h for h in self._heard if now - span <= h[0] <= now]
            if not said:
                continue
            best = self._vote(said, *(SHORT[1:] if span <= SHORT[0] else (ENOUGH, SHARE, AHEAD)))
            if best and current:  # both as the place of what is said now
                here, there = (now - current[0]) / current[1], (now - best[0]) / best[1]
                if abs(here - there) < SAME:
                    return changed if self.place(now) is None else self._speed(now, current) or self._refine(now, current) or changed
                if self._points(said, current)[0] > 0.5 * best[2]:
                    return changed
            if best:
                if self._share(now, best[:2])[0] < (DOUBT_TRANSLATED if self._other else DOUBT)[2]:
                    return changed  # it was the place, but no more
                begins = min((t for t, w in said if self._near(t, w, best[:2]) and not (current and self._near(t, w, current))), default=now)
                return self._set(now, begins if self._found else float("-inf"), *best[:2])
        if current:
            said = [h for h in self._heard if now - SPANS[-1] <= h[0] <= now]
            points, possible = self._points(said, current)
            if said and now - said[0][0] > LEAST_LOST and possible > LEAST_LOST and points < KEPT * possible:
                return self._set(now, now, None, None)
        return changed

    def _doubt(self, now: float, current: tuple[float, float]) -> bool:
        """Hides the place while the latest words do not fit it at all, and shows it again when they do."""
        _, least, again = DOUBT_TRANSLATED if self._other else DOUBT
        if self._by_hand:
            return False
        (share, said), hidden = self._share(now, current), self.place(now) is None
        if hidden and again <= share <= 1:
            return self._set(now, self._fits_since(said, current), *current)
        if not hidden and share < least:
            self._set(now, said[-1][0], None, None)
            self._hidden = current
            return True
        return False

    def _share(self, now: float, place: tuple[float, float]) -> tuple[float, list[tuple[float, str]]]:
        """How much of the latest words fits this place, and those words, the last one first. More than 1: too little was said to tell."""
        enough = (DOUBT_TRANSLATED if self._other else DOUBT)[0]
        said, possible = [], 0.0
        for t, w in reversed([h for h in self._heard if h[0] <= now]):
            said.append((t, w))
            possible += self._weight.get(w, self._unknown)
            if possible >= enough:
                break
        return (self._points(said, place)[0] / possible if possible >= enough else 2.0), said

    def _fits_since(self, said: list[tuple[float, str]], place: tuple[float, float]) -> float:
        return min(t for t, w in said if self._near(t, w, place))

    def _set(self, now: float, since: float, zero: float | None, rate: float | None) -> bool:
        """If the user went back, what was known of the time further on stays: a browser does not send that sound again."""
        later = []
        if self._reached > now:
            at = min((t for t, _ in self._heard if t > now), default=now + KEEP)
            known = self.place(at) or (None, None)
            with self._lock:
                later = [(at, *known), *(f for f in self._found if f[0] > at)] if self._found else []
        with self._lock:
            self._found, self._hidden, self._by_hand = [f for f in self._found if f[0] < since] + [(since, zero, rate), *later], None, False
            self.version += 1
        return True

    def _near(self, time: float, word: str, place: tuple[float, float]) -> bool:
        places = self._places.get(word)
        return places is not None and bool(np.any(np.abs(place[0] + places * place[1] - time) <= NEAR))

    def _points(self, said: list[tuple[float, str]], place: tuple[float, float]) -> tuple[float, float]:
        """That these words give to a place, and that they could give at most."""
        return sum(self._weight[w] for t, w in said if self._near(t, w, place)), sum(self._weight.get(w, self._unknown) for _, w in said)

    def _vote(self, said: list[tuple[float, str]], enough: float, share: float, ahead: float) -> tuple[float, float, float] | None:
        """The place that fits, its rate and points; None if none does clearly."""
        possible = sum(self._weight.get(w, self._unknown) for _, w in said)
        if possible < enough or possible * SHARE < ENOUGH * 0.5:
            return None
        middle = said[len(said) // 2][0]
        found = []
        for rate in RATES if said[-1][0] - said[0][0] > 40 else RATES[:1]:
            reach = round(NEAR / BIN)
            before = reach + round((middle - said[0][0] + KEEP) / rate / BIN)  # bins, for places before the file begins
            votes = np.zeros(before + round((self.script.length + said[-1][0] - middle + KEEP) / BIN) + reach)
            for t, w in said:
                if (places := self._places.get(w)) is None or self._weight[w] < 3:
                    continue
                # The place is told by where the file is at the middle of what was said, so that rates can be compared
                at = np.round((places - (t - middle) / rate) / BIN).astype(int) + before
                near = (at[:, None] + np.arange(-reach, reach + 1)).ravel()
                votes[near] = votes[near] + self._weight[w]  # once for each place, however often it is in `near`
            top = int(np.argmax(votes))
            points, low, high = float(votes[top]), max(0, top - 2 * reach), top + 2 * reach + 1
            inside = (low + float(np.mean(np.flatnonzero(votes[low:high] >= points - 1e-6))) - before) * BIN
            votes[max(0, top - 3 * reach) : top + 3 * reach + 1] = 0
            found.append((points, -abs(rate - 1), rate, inside, float(votes.max())))
        plain = found[0]
        points, _, rate, inside, other = max(found)
        if rate != 1 and points < 1.3 * plain[0]:
            points, _, rate, inside, other = plain
        if points < enough or points < share * possible or points < ahead * other:
            return None
        return self._exact(said, (middle - inside * rate, rate)) + (points,)

    def _exact(self, said: list[tuple[float, str]], place: tuple[float, float]) -> tuple[float, float]:
        later = self._later(said, place)
        place = place[0] + (float(np.median(later)) if later else 0.0), place[1]
        return self._by_pauses(said, place) if self._other else place

    def _by_pauses(self, said: list[tuple[float, str]], place: tuple[float, float]) -> tuple[float, float]:
        """Translated words come in another order. But in every language, subtitles begin where somebody begins to speak."""
        first, last = said[0][0], said[-1][0]
        begins = np.array([t for t in self._begins if first - 2 <= t <= last + 2])
        starts = place[0] + np.array(self._starts) * place[1]
        starts = starts[(starts >= first - 1) & (starts <= last + 1)]
        if len(begins) < 5 or len(starts) < 5:
            return place
        moved = np.arange(-1.5, 1.5, 0.05)
        apart = np.abs(starts[None, :, None] + moved[:, None, None] - begins[None, None, :]).min(axis=2)
        fits = np.exp(-(apart**2) / (2 * 0.15**2)).sum(axis=1) - 0.15 * len(starts) * moved**2
        return place[0] + float(moved[int(np.argmax(fits))]), place[1]

    def _later(self, said: list[tuple[float, str]], place: tuple[float, float]) -> list[float]:
        """How much later than in the file each word came. Subtitles begin with the speech, so the first words of each tell the time best."""
        found = self._differences(said, place, first=True)
        return [later for _, later in (found if len(found) >= 4 else self._differences(said, place))]

    def _differences(self, said: list[tuple[float, str]], place: tuple[float, float], first: bool = False) -> list[tuple[float, float]]:
        """When each word was heard, and how much later that is than in the file. `first`: only of words with which a subtitle begins."""
        out = []
        for t, w in said:
            if (places := self._places.get(w)) is None:
                continue
            later = t - (place[0] + places * place[1])
            i = int(np.argmin(np.abs(later)))
            if abs(later[i]) <= NEAR + BIN and (not first or self._first[w][i]):
                out.append((t, float(later[i])))
        return out

    def _speed(self, now: float, current: tuple[float, float]) -> bool:
        """Whether the film runs faster or slower than the file shows only after a while: the words come later and later, or earlier."""
        said = [h for h in self._heard if now - SPANS[-1] <= h[0] <= now]
        if now - said[0][0] < 40 or now - self._timed < 5:
            return False
        self._timed = now
        when, later = np.array(self._differences(said, current)).reshape(-1, 2).T
        for _ in range(3):  # each time without the words that lie far from the line
            if len(when) < 15 or np.ptp(when) < 30:
                return False
            middle = float(when.mean())
            slope = float(((when - middle) * (later - later.mean())).sum() / ((when - middle) ** 2).sum())
            left = later - later.mean() - slope * (when - middle)
            spread = max(0.05, 1.5 * float(np.median(np.abs(left))))
            unsure = spread / float(np.sqrt(((when - middle) ** 2).sum()))
            near = np.abs(left) < 2.5 * spread
            when, later = when[near], later[near]
        rate = min(RATES, key=lambda r: abs(r - current[1] * (1 + slope)))
        if rate == current[1] or abs(slope) < (SURE_TRANSLATED if self._other else SURE) * unsure or abs(rate / current[1] - 1 - slope) > 0.012:
            return False
        inside = (now - current[0] - float(later.mean()) - slope * (now - middle)) / current[1]
        return self._correct(now, current, *self._exact(said, (now - inside * rate, rate)))

    def _refine(self, now: float, current: tuple[float, float]) -> bool:
        exact = self._exact([h for h in self._heard if h[0] <= now and now - h[0] <= (SPANS[-1] if self._other else RECENT)], current)
        if abs(exact[0] - current[0]) < STEP:
            return False
        return self._correct(now, current, *exact)

    def _correct(self, now: float, current: tuple[float, float], zero: float, rate: float) -> bool:
        """The same place, known better, wherever it was found."""
        with self._lock:
            begins = bisect_right(self._found, now, key=lambda f: f[0]) - 1
            self._found = [(f[0], zero, rate) if i == begins or i > begins and f[1] is not None and f[2] == current[1] and abs(f[1] - current[0]) < SAME else f for i, f in enumerate(self._found)]
            self.version += 1
        return True
