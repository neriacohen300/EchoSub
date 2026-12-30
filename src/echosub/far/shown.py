"""The subtitles on this computer's screen, for other computers that show them too. Must not import Qt."""

import threading
import time

from ..subtitles.model import Cue


class Shown:
    """`put` is called often, from the window's thread. Any thread may `wait` for something new."""

    def __init__(self):
        self._new = threading.Condition()
        self._version = int(time.time()) * 1000  # never one that a client knows from before EchoSub was started again
        self._now: dict = {"allowed": False, "session": 0, "lines": []}
        self._cues: list[Cue] = []

    def put(self, lines: list[Cue], running: bool, allowed: bool) -> None:
        """`running`: subtitles are being made, also if none is on screen. Each session has a number, because its cues are counted from the beginning."""
        lines = [c for c in lines if c.id >= 0] if running and allowed else []  # the others are messages of EchoSub
        if (allowed, running and allowed) == (self._now["allowed"], self._now["session"] > 0) and lines == self._cues:
            return
        with self._new:
            self._version += 1
            session = 0 if not (running and allowed) else self._now["session"] or self._version
            self._cues, self._now = lines, {"allowed": allowed, "session": session,
                                            "lines": [[c.id, c.text, c.original, c.language, round(c.end - c.start, 2)] for c in lines]}
            self._new.notify_all()

    def wait(self, seen, seconds: float) -> dict:
        """What is shown now, as soon as it is something else than the version `seen`, at the latest after `seconds`."""
        with self._new:
            self._new.wait_for(lambda: self._version != seen, seconds)
            return {**self._now, "version": self._version}
