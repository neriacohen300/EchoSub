"""One app's sound, held back so that subtitles are ready when it is heard. The app's picture is NOT delayed.

The app is turned down to 0.1%, captured, amplified again and played late.
"""

import logging
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from ..audio import loopback
from ..audio.loopback import LoopbackSource
from ..audio.source import RATE
from ..audio.timeline import Timeline
from ..subtitles.cues import LATENCY, TimedCaptions
from ..subtitles.given import Followed
from ..subtitles.model import Cue
from ..subtitles.transcript import Source
from ..texts import LANGUAGE, tr
from ..transcribe.engine import Engine
from ..transcribe.worker import State, TranscriptionWorker
from .live import heard, played, too_slow
from .measures import Measures, Recent

if sys.platform == "win32":
    from ..audio.amplify import Amplifier
    from ..audio.app_volume import MixerEntry, QuietedApp
    from ..audio.playback import DelayedPlayer
else:
    from ..audio.held import HeldApp as QuietedApp
    from ..audio.held import MixerEntry
    from ..audio.held import unchanged as Amplifier
    from ..audio.pulse_playback import PulsePlayer as DelayedPlayer

log = logging.getLogger(__name__)

KEEP_EVERY = 0.5  # s between looks at the app's volume
NEEDED_AHEAD = 1.5  # s before a word is heard, its best text so far is used. More if passes are slow
RESERVE = 1.15  # with exactly the time of two passes, one subtitle in four came a moment late on the processor


class SessionEnded(Exception):
    """The session cannot go on. The message is for the user."""


class DelayedSession:
    """One run from Start to Stop. `is_app` picks the app's entries in the Volume Mixer; `name` is for messages."""

    def __init__(self, engine: Engine, language: str | None, name: str, is_app: Callable[[MixerEntry], bool], delay: float, marker: Path,
                 output: str | None = None, translate=None, tv=None, given=None):
        """`tv`: a SpeakerChanges, for captions in the way of television. `given`: a Given, if the user can choose a subtitle file."""
        self._name, self._delay = name, delay
        self.timeline = Timeline(delay + 30)
        self.app = QuietedApp(marker, is_app)
        self.source = LoopbackSource(pid=lambda: self.app.pid)
        self.player = DelayedPlayer(self.timeline, delay, output)
        self.captions = TimedCaptions(self.player, delay, getattr(engine, "latency", LATENCY), translate, tv is not None)
        self._translate, self._behind, self._followed = translate, Recent(), Followed(given, timed=False)
        self.worker = TranscriptionWorker(self.timeline, engine, self._on_words, language, self._due, tv)
        self._error: str | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="delayed-session", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Waits until the app has its volume back and the model has finished, so call it from a thread that may wait."""
        self._stop.set()
        self._thread.join()

    def lines(self) -> list[Cue]:
        if self.failed:
            return []
        if self.player.now() is None:  # nothing is heard for some seconds; say why
            begin = self.timeline.clock_at(self.timeline.start)
            left = None if begin is None else begin + self._delay - time.perf_counter()
            return [Cue(-1, 0, 0, tr("EchoSub: starting in {left} s", left=max(1, round(left))), LANGUAGE)] if left is not None else []
        return self._followed.lines(self.timeline.played(self.player.now() * RATE) / RATE, self.captions.lines())

    def sources(self) -> list[Source]:
        """For the transcript."""
        return [Source(self._name, self.captions.store, lambda: self.timeline.clock_at(0))]

    def measures(self) -> Measures:
        now = self.player.now()
        return Measures() if now is None else Measures(self._behind.middle, max(0.0, self.timeline.end / RATE - now))

    def _on_words(self, words) -> None:
        self.captions.add(words)
        self._followed.heard(played(words, self.timeline))
        if (now := self.player.now()) is not None:
            self._behind.add(max(0.0, now - words[0].start))

    def _before(self) -> None:
        """Runs before the app's volume is changed. For modes that delay more than the sound."""

    def _tick(self) -> None:
        """Runs twice a second."""

    def _after(self) -> None:
        """Runs once the delayed sound has stopped."""

    @property
    def failed(self) -> bool:
        return self._error is not None or self.worker.state is State.FAILED

    def status(self) -> str:
        if self.failed:
            return self._error or self.worker.last_error or tr("Stopped because of an error")
        if self.worker.state is not State.RUNNING:
            return tr("Loading the speech models…")
        if self.source.state is loopback.State.RECONNECTING:
            return tr("Waiting for {name}…", name=self._name)
        if self.player.last_error:
            return self.player.last_error
        if self.player.now() is None:
            return tr("Holding back {delay:g} seconds of sound…", delay=self._delay)
        if self.worker.too_slow:
            return too_slow()
        if 2 * self.worker.slow_step > self._delay:
            return tr("Recognition takes too long for a delay of {delay:g} s, so some subtitles come late or not at all. A longer delay helps", delay=self._delay)
        language = heard(self.worker.language, self._translate)
        return tr("{name}, {delay:g} s late", name=self._name, delay=self._delay) + (f": {language}" if language else "")

    def _due(self) -> float | None:
        now = self.player.now()
        # A pass that begins now brings its words after one pass, and the next one after two. They do not all take the same time.
        return None if now is None else now + max(NEEDED_AHEAD, 2 * RESERVE * self.worker.slow_step)

    def _run(self) -> None:
        started = []
        try:
            self._before()
            self.app.start()
            for part in (lambda: self.source.start(Amplifier(self.app.original, self.timeline.add)), self.worker.start, self.player.start):
                part()
                started.append(part)
            while not self._stop.wait(KEEP_EVERY):
                if self.worker.state is State.FAILED:
                    break  # without subtitles there is no reason to keep the app quiet
                try:
                    self.app.keep()
                except OSError as e:  # Windows can refuse while an output is being removed
                    log.warning("looking after the app's volume failed: %s", e)
                self._tick()
        except SessionEnded as e:
            self._error = str(e)
        except LookupError:
            self._error = tr("{name} has not played anything yet. Play something in it, then press Start.", name=self._name)
        except ValueError:
            self._error = tr("{name} is turned down in the Windows Volume Mixer. Turn it up there, then press Start.", name=self._name)
        except OSError as e:
            log.error("delayed sound could not start: %s", e)
            self._error = tr("Windows did not allow EchoSub to change this app's volume.")
        except Exception:
            log.exception("delayed sound stopped unexpectedly")
            self._error = tr("Delayed sound stopped because of an internal error. Details are in the log.")
        finally:
            if len(started) > 2:
                self.player.stop()  # silence first, then the app gets its level back
            self._after()
            if not self.app.stop():
                log.warning("not every volume could be restored yet")
            if started:
                self.source.stop()
            self.worker.stop()
