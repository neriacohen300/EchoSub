"""Shows the subtitles that another computer shows, at the same moment. Nothing is heard or recognized here."""

import logging
import threading
import time

from ..far.client import Link, Refused
from ..languages import NAMES
from ..subtitles.model import Cue
from ..subtitles.store import CueStore
from ..subtitles.transcript import Source
from ..texts import tr
from ..transcribe.engine import EngineError
from .measures import Measures

log = logging.getLogger(__name__)

STALE = 4.0  # s without an answer, then nothing is shown: the subtitle may be long gone there. An answer comes at least every second
AGAIN = 2.0  # s before the next try. There is no last one: a second screen may be switched on before the computer that makes the subtitles
LETTERS = 2000


class WatchSession:
    def __init__(self, link: Link):
        self._link, self._store = link, CueStore()
        self._lines: list[Cue] = []
        self._ids: dict[tuple[int, int], int] = {}  # ours, by session and cue there
        self._zero = time.perf_counter()
        self._heard_from = float("-inf")
        self._state = "looking"
        self._problem = ""
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="watch", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.ident:
            self._thread.join()
        self._link.close()

    def lines(self) -> list[Cue]:
        return self._lines if time.perf_counter() - self._heard_from < STALE else []

    def sources(self) -> list[Source]:
        return [Source(tr("Another computer"), self._store, lambda: self._zero)]

    @property
    def failed(self) -> bool:
        return self._state == "failed"

    @property
    def name(self) -> str:
        return self._link.name

    def status(self) -> str:
        name = self._link.name
        match self._state:
            case "failed":
                return self._problem
            case "looking":
                return tr("Looking for the other computer…")
            case "lost":
                return tr("The other computer does not answer. EchoSub keeps trying.")
            case "closed":
                return tr("{name} does not show its subtitles to others. This can be turned on there, under Settings.", name=name)
            case "idle":
                return tr("Connected to {name}. Waiting for subtitles to start there.", name=name)
        return tr("Showing the subtitles of {name}", name=name)

    def measures(self) -> Measures:
        return Measures()

    def _run(self) -> None:
        seen = -1
        while not self._stop.is_set():
            try:
                said = self._link.ask({"do": "watch", "seen": seen}, patience=0)
                seen = said.get("version")
                self._take(said)
            except Refused as e:
                self._problem, self._state = str(e), "failed"
                return
            except EngineError:
                self._state = "looking" if self._state == "looking" else "lost"
                self._stop.wait(AGAIN)
            except Exception:
                log.exception("the subtitles of the other computer could not be read")
                self._problem, self._state = tr("Transcription stopped because of an internal error. Details are in the log."), "failed"
                return

    def _take(self, said: dict) -> None:
        now, session, out = time.perf_counter(), int(said["session"]), []
        for number, text, original, language, length in said["lines"][:10]:
            key = session, int(number)
            before = next((c for c in self._lines if c.id == self._ids.get(key)), None)
            start = before.start if before else now - self._zero
            cue = Cue(self._ids.setdefault(key, len(self._ids)), start, start + min(60.0, max(0.0, float(length))), str(text)[:LETTERS],
                      language if language in NAMES else "", str(original)[:LETTERS])
            out.append(cue)
            if cue != before:
                self._store.put([cue])
        self._lines, self._heard_from = out, now
        self._state = "closed" if not said["allowed"] else "showing" if session else "idle"
