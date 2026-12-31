"""The subtitle file the user chose, and showing it in place of what was recognized. Must not import Qt.

There is one `Given` for the whole program. Every timeline (a video, or a session that hears an app) has a `Followed` of its own, because the file
belongs to one of them at most. Where it does not fit, the recognized subtitles stay.
"""

import logging
import threading
from collections.abc import Callable

from .load import Script
from .match import Follower
from .model import Cue, Word

log = logging.getLogger(__name__)

class Given:
    """Any thread may call it."""

    def __init__(self, translate: Callable[[str, str, str], str | None] | None = None):
        """`translate(text, from, to)`: to compare speech in another language than the file's. May raise; then those words are left out."""
        self._translate = translate
        self.script: Script | None = None
        self.listen = True  # find the place by comparing words
        self.later = 0.0  # s, chosen by the user
        self.untranslated = ""  # language of speech that could not be compared
        self.number = 0  # of the file, to notice another one
        self.watched: "Followed | None" = None  # the timeline whose subtitles were asked for last

    def use(self, script: Script | None) -> None:
        self.script, self.later, self.untranslated = script, 0.0, ""
        self.number += 1

    def use_again(self) -> None:
        """Compare from the beginning, now that something is there that was missing."""
        self.untranslated = ""
        self.number += 1

    def set_listen(self, on: bool) -> None:
        if on != self.listen:
            self.listen = on
            self.number += 1  # where it was found or put before counts no more

    def translated(self, text: str, language: str) -> str | None:
        if not self._translate or not self.script:
            return None
        try:
            answer = self._translate(text, language, self.script.language)
        except Exception as e:  # without its model, for example. The recognized subtitles must go on
            if not self.untranslated:
                log.warning("speech cannot be compared with the subtitle file: %s", type(e).__name__)
            answer = None
        self.untranslated = language if answer is None else ""
        return answer


class Followed:
    """One timeline. `timed`: its times are those of a video, which the file probably shares if nobody knows better."""

    def __init__(self, given: Given | None, timed: bool):
        self._given, self._timed = given, timed
        self._lock = threading.Lock()
        self._number, self._follower = 0, None
        self.now: float | None = None  # when subtitles were asked for last

    @property
    def follower(self) -> Follower | None:
        """None if the user chose no file."""
        if not self._given:
            return None
        with self._lock:
            if self._number != self._given.number:
                self._number, script = self._given.number, self._given.script
                self._follower = Follower(script, self._given.translated) if script else None
                if self._follower and self._timed and not self._given.listen:
                    self._follower.put(float("-inf"), 0.0)
            return self._follower

    def heard(self, words: list[Word]) -> None:
        if words and self._given and self._given.listen and (follower := self.follower):
            follower.heard(words)

    def knows(self, time: float) -> bool:
        """Are the subtitles for this moment those of the file?"""
        follower = self.follower
        return follower is not None and follower.place(time) is not None

    def lines(self, now: float | None, own: list[Cue]) -> list[Cue]:
        """What to show now. `own`: what was recognized."""
        if not self._given or now is None:
            return own
        self.now, self._given.watched = now, self
        follower = self.follower
        if follower is None or follower.place(now) is None:
            return own
        cue = follower.at(now - self._given.later)
        return [cue] if cue else []

    def put(self, cue: Cue) -> None:
        """The user hears this line of the file now."""
        if (follower := self.follower) and self.now is not None:
            follower.put(float("-inf"), self.now - cue.start)

    def fitted(self) -> list[Cue]:
        """The whole file with the times of this timeline."""
        follower = self.follower
        if follower is None or self.now is None or not (place := follower.place(self.now)):
            return []
        zero, rate = place[0] + self._given.later, place[1]
        return [Cue(c.id, zero + c.start * rate, zero + c.end * rate, c.text, c.language) for c in follower.script.cues if zero + c.end * rate > 0]
