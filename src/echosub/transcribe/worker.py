"""Runs continuous transcription of a timeline on its own thread."""

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from enum import Enum

from ..audio.resample import SpeechAudio
from ..audio.timeline import Timeline
from ..subtitles.model import Word
from ..texts import tr
from . import SPEECH_RATE
from .engine import Engine, EngineError, GoOn
from .language import LanguageTracker
from .speakers import SpeakerChanges, Turns
from .streaming import StreamingTranscriber
from .vad import find_speech

log = logging.getLogger(__name__)

INTERVAL = 1.0  # s between passes
MAX_BEHIND = 30.0  # s of waiting audio; older audio is skipped, never the newest
TWICE_WITHIN = 300.0  # s; skipped twice in this time, the computer is too slow. Once can be a model being loaded


class State(Enum):
    STOPPED = "stopped"
    LOADING = "loading"
    RUNNING = "running"
    FAILED = "failed"


class TranscriptionWorker:
    """`on_words` receives newly committed words, from the worker thread."""

    def __init__(self, timeline: Timeline, engine: Engine, on_words: Callable[[list[Word]], None], language: str | None = None,
                 due: Callable[[], float | None] = lambda: None, speakers: SpeakerChanges | None = None):
        """`due` returns the source time up to which words are needed on screen, or None. With `speakers`, words tell where another person starts."""
        self._audio, self._engine, self._on_words, self._due = SpeechAudio(timeline), engine, on_words, due
        self._language = LanguageTracker(language)
        self._turns = Turns(speakers, self._audio.read) if speakers else None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="transcription", daemon=True)
        self.state = State.STOPPED
        self.last_error: str | None = None
        self.last_step = 0.0  # s the last step took
        self._steps: deque[float] = deque(maxlen=5)
        self.skipped = 0.0  # s of audio never transcribed because we fell behind
        self._skips: deque[float] = deque(maxlen=2)  # when

    @property
    def too_slow(self) -> bool:
        """Speech is lost again and again, because recognition takes longer than the speech."""
        return len(self._skips) == 2 and time.monotonic() - self._skips[0] < TWICE_WITHIN

    @property
    def language(self) -> str | None:
        return self._language.current

    @property
    def slow_step(self) -> float:
        """s that a slow step takes, going by the last few; a single outlier does not count."""
        return sorted(self._steps)[-2] if len(self._steps) > 1 else self.last_step

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Returns once the pass in progress has finished."""
        self._stop.set()
        if self._thread.ident:  # it was started
            self._thread.join()

    def _run(self) -> None:
        self.state, go_on = State.LOADING, GoOn()
        try:
            stream = self._stream()
            self._load()
            self.state = State.RUNNING
            while not self._stop.is_set():
                began = time.perf_counter()
                try:
                    self._step(stream)
                except Exception as e:
                    go_on(e)
                    stream = self._stream()
                self.last_step = time.perf_counter() - began
                self._steps.append(self.last_step)
                self._stop.wait(max(0.05, INTERVAL - self.last_step))
            self.state = State.STOPPED
        except EngineError as e:  # shown to the user, who decides; never switch to another device silently
            log.error("%s", e)
            self.last_error, self.state = str(e), State.FAILED
        except Exception:  # a fault in our own code must not look like silence
            log.exception("transcription stopped unexpectedly")
            self.last_error, self.state = tr("Transcription stopped because of an internal error. Details are in the log."), State.FAILED

    def _stream(self) -> StreamingTranscriber:
        """For what is said from now on."""
        return StreamingTranscriber(self._engine, find_speech, self._language, max(self._audio.start, self._audio.end))

    def _load(self) -> None:
        if prepare := getattr(self._engine, "prepare", None):
            prepare(self._language.fixed)

    def _step(self, stream: StreamingTranscriber) -> None:
        end = self._audio.end
        first = max(self._audio.start, end - int(MAX_BEHIND * SPEECH_RATE))
        if stream.end < first:
            self.skipped += (first - stream.end) / SPEECH_RATE
            self._skips.append(time.monotonic())
            log.warning("transcription fell behind, skipped %.1f s", (first - stream.end) / SPEECH_RATE)
            stream.skip_to(first)
        stream.add(self._audio.read(stream.end, end - stream.end))
        words = stream.step(self._due())
        if words and self._turns:
            words = self._turns.mark(words, self._audio.start, self._audio.end)
        if words:
            self._on_words(words)
