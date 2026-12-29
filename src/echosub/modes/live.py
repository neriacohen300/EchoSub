"""Live subtitles for whatever the PC is playing. Nothing is delayed, so they trail the speech by a few seconds."""

import time

from ..audio import loopback
from ..audio.loopback import LoopbackSource
from ..audio.source import RATE
from ..audio.timeline import Timeline
from ..languages import name
from ..subtitles.cues import LiveCaptions
from ..subtitles.model import Cue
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


class LiveSession:
    """One run from Start to Stop. `language` is a code of languages.NAMES or None for automatic."""

    def __init__(self, engine: Engine, language: str | None, source=None, translate=None, tv=None):
        """`tv`: a SpeakerChanges, for captions in the way of television."""
        self._translate, self._captions = translate, LiveCaptions(translate=translate, tv=tv is not None)
        self._timeline, self._behind = Timeline(60), Recent()
        self._source = source or LoopbackSource()
        self._worker = TranscriptionWorker(self._timeline, engine, self._on_words, language, speakers=tv)

    def start(self) -> None:
        self._source.start(self._timeline.add)
        self._worker.start()

    def stop(self) -> None:
        """Waits for the model to finish what it is doing, so call it from a thread that may wait."""
        self._source.stop()
        self._worker.stop()

    def lines(self) -> list[Cue]:
        return self._captions.lines(time.perf_counter())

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
        spoken = heard(self._worker.language, self._translate)
        return tr("Listening: {spoken}", spoken=spoken) if spoken else tr("Listening")

    def measures(self) -> Measures:
        return Measures(self._behind.middle)

    def _on_words(self, words) -> None:
        self._captions.add(words, time.perf_counter())
        if (heard_at := self._timeline.clock_at(int(words[-1].end * RATE))) is not None:
            self._behind.add(max(0.0, time.perf_counter() - heard_at))
