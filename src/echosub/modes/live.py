"""Live subtitles for whatever the PC is playing. Nothing is delayed, so they trail the speech by a few seconds."""

import time
from dataclasses import replace

from ..audio import loopback
from ..audio.loopback import LoopbackSource
from ..audio.source import RATE
from ..audio.timeline import Timeline
from ..languages import name
from ..subtitles.cues import LiveCaptions
from ..subtitles.given import Followed
from ..subtitles.model import Cue, Word
from ..subtitles.transcript import Source
from ..texts import tr
from ..transcribe.engine import Engine
from ..transcribe.worker import State, TranscriptionWorker
from .measures import Measures, Recent


def heard(language: str | None, translate) -> str:
    """For the status line: the language being spoken, and what it is translated to."""
    if not language or translate is None or language == translate.target:
        return name(language)
    return tr("{language} to {target}", language=name(language), target=name(translate.target)) if translate.possible(language) else tr("{language}, which cannot be translated", language=name(language))


def too_slow() -> str:
    return tr("Recognition cannot keep up, so some speech has no subtitles. Closing other programs or choosing a smaller speech model may help")


def played(words: list[Word], timeline: Timeline) -> list[Word]:
    """With the times that a player shows, which stand still while it is paused."""
    return [replace(w, start=timeline.played(w.start * RATE) / RATE, end=timeline.played(w.end * RATE) / RATE) for w in words]


class LiveSession:
    """One run from Start to Stop. `language` is a code of languages.NAMES or None for automatic."""

    def __init__(self, engine: Engine, language: str | None, source=None, translate=None, tv=None, given=None):
        """`tv`: a SpeakerChanges, for captions in the way of television. `given`: a Given, if the user can choose a subtitle file."""
        self._translate, self._captions = translate, LiveCaptions(translate=translate, tv=tv is not None)
        self._timeline, self._behind = Timeline(60), Recent()
        self._source = source or LoopbackSource()
        self._followed = Followed(given, timed=False)
        self._worker = TranscriptionWorker(self._timeline, engine, self._on_words, language, speakers=tv)

    def start(self) -> None:
        self._source.start(self._timeline.add)
        self._worker.start()

    def stop(self) -> None:
        """Waits for the model to finish what it is doing, so call it from a thread that may wait."""
        self._source.stop()
        self._worker.stop()

    def lines(self) -> list[Cue]:
        clock, end = time.perf_counter(), self._timeline.end
        newest = self._timeline.clock_at(end)
        now = None if newest is None else self._timeline.played(end + (clock - newest) * RATE) / RATE
        return self._followed.lines(now, self._captions.lines(clock))

    def sources(self) -> list[Source]:
        """For the transcript."""
        return [Source(tr("Live"), self._captions.store, lambda: self._timeline.clock_at(0))]

    @property
    def failed(self) -> bool:
        return self._worker.state is State.FAILED

    def status(self) -> str:
        if self.failed:
            return self._worker.last_error or tr("Transcription stopped")
        if self._worker.state is not State.RUNNING:
            return tr("Loading the speech models…")
        if self._source.state is loopback.State.RECONNECTING:
            return tr("Waiting for a sound device…")
        if self._worker.too_slow:
            return too_slow()
        spoken = heard(self._worker.language, self._translate)
        return tr("Listening: {spoken}", spoken=spoken) if spoken else tr("Listening")

    def measures(self) -> Measures:
        return Measures(self._behind.middle)

    def _on_words(self, words) -> None:
        self._captions.add(words, time.perf_counter())
        self._followed.heard(played(words, self._timeline))
        if (heard_at := self._timeline.clock_at(int(words[-1].end * RATE))) is not None:
            self._behind.add(max(0.0, time.perf_counter() - heard_at))
