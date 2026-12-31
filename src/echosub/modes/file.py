"""Subtitles for a video or sound file. Nothing is played: the file is read as fast as the models work. Must not import Qt."""

import logging
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from ..subtitles.cues import make_builder
from ..subtitles.model import Cue
from ..subtitles.store import CueStore
from ..subtitles.transcript import Source
from ..texts import tr
from ..transcribe import SPEECH_RATE as RATE
from ..transcribe.engine import Engine, EngineError
from ..transcribe.language import LanguageTracker
from ..transcribe.speakers import Turns
from ..transcribe.streaming import StreamingTranscriber
from ..transcribe.vad import find_speech
from .live import heard
from .measures import Measures

log = logging.getLogger(__name__)

STEP = 10  # s of new sound for each pass
KEPT = 60  # s of sound that stay in memory, for finding changes of speaker
APART = 0.05  # s; a smaller difference between the file's times and its sound is rounding


class Unreadable(Exception):
    """The message is for the user."""


class SoundFile:
    """The sound of a file at 16 kHz, in the time of its player: time 0 is where the video begins."""

    def __init__(self, path: Path):
        import av

        try:
            self._file = av.open(str(path), metadata_errors="replace")
        except (av.FFmpegError, OSError) as e:
            log.warning("a file could not be opened: %s", type(e).__name__)
            raise Unreadable(tr("{name} could not be opened. It may be damaged, or not a video or sound file.", name=path.name)) from e
        if not self._file.streams.audio:
            self._file.close()
            raise Unreadable(tr("{name} has no sound.", name=path.name))
        self._stream = self._file.streams.audio[0]
        self._zero = (self._file.start_time or 0) / av.time_base
        self.duration = self._file.duration / av.time_base if self._file.duration else None

    def __iter__(self) -> Iterator[np.ndarray]:
        import av

        resampler, position = av.AudioResampler("flt", "mono", RATE, threads=1), 0
        frames = self._frames()
        for frame in frames:
            at = None if frame is None or frame.time is None else round((frame.time - self._zero) * RATE)
            if frame is not None:
                frame.pts = None  # the resampler would complain about gaps; they are filled here
            for out in resampler.resample(frame):
                sound = out.to_ndarray()[0]
                if at is not None and abs(at - position) > APART * RATE:
                    if at > position:
                        for _ in range((at - position) // (STEP * RATE)):
                            yield np.zeros(STEP * RATE, np.float32)
                        yield np.zeros((at - position) % (STEP * RATE), np.float32)
                    else:
                        sound = sound[position - at :]
                    position = max(at, position)
                at = None  # only the first piece begins there
                position += len(sound)
                yield sound

    def pieces(self, start: float, seconds: float, step: float) -> Iterator[np.ndarray]:
        """`seconds` of sound from `start` on, in pieces of `step`; fewer at the end of the file. For one place after the other."""
        import av

        self._file.seek(int((start + self._zero) * av.time_base))
        resampler, position, first, last = av.AudioResampler("flt", "mono", RATE, threads=1), None, round(start * RATE), round((start + seconds) * RATE)
        waiting, size = np.zeros(0, np.float32), round(step * RATE)
        for frame in self._frames():
            if frame is not None:
                if position is None:
                    position = first if frame.time is None else round((frame.time - self._zero) * RATE)
                frame.pts = None
            for out in resampler.resample(frame):
                sound = out.to_ndarray()[0]
                begin, position = position, position + len(sound)
                waiting = np.concatenate((waiting, sound[max(0, first - begin) : max(0, last - begin)]))
            while len(waiting) >= size:
                yield waiting[:size]
                waiting = waiting[size:]
            if position is not None and position >= last:
                break
        if len(waiting):
            yield waiting

    def _frames(self):
        """Damaged places are left out. Ends with None, which empties the resampler."""
        import av

        for packet in self._file.demux(self._stream):
            try:
                yield from packet.decode()
            except av.FFmpegError as e:
                log.warning("a damaged piece of a file was left out: %s", type(e).__name__)
        yield None

    def close(self) -> None:
        self._file.close()


class FileSession:
    """One file from beginning to end, or to Stop."""

    extension = None  # not of the browser

    def __init__(self, engine: Engine, language: str | None, path: Path, translate=None, tv=None, speech=find_speech):
        """`tv`: a SpeakerChanges, for captions in the way of television."""
        self.path, self.cues = path, CueStore()
        self._engine, self._translate, self._tv, self._speech = engine, translate, tv, speech
        self._language = LanguageTracker(language)
        self._error: str | None = None
        self._loaded = self.finished = False
        self._began, self._done = 0.0, 0.0  # when the first pass began, and s of the file that are ready
        self._duration: float | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="file", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """What is ready stays in the transcript."""
        self._stop.set()
        self._thread.join()

    def lines(self) -> list[Cue]:
        return []  # nothing is being heard, so nothing belongs over the screen

    def sources(self) -> list[Source]:
        return [Source(self.path.name, self.cues, file=self.path)]

    def measures(self) -> Measures:
        return Measures()

    @property
    def failed(self) -> bool:
        return self._error is not None

    @property
    def share(self) -> float:
        """How much is ready, from 0 to 1."""
        return 1.0 if self.finished else min(0.99, self._done / self._duration) if self._duration else 0.0

    def status(self) -> str:
        if self._error:
            return self._error
        if not self._loaded:
            return tr("Loading the speech models…")
        spoken = heard(self._language.current, self._translate)
        text = f"{self.path.name}: {self.share:.0%}" + (f", {spoken}" if spoken else "")
        if self.share > 0.03 and (left := (time.perf_counter() - self._began) * (1 / self.share - 1)) > 0:
            text += tr(", about {minutes:.0f} min left", minutes=left / 60) if left > 90 else tr(", about a minute left") if left > 30 else ""
        return text

    def _run(self) -> None:
        sound = None
        try:
            sound = SoundFile(self.path)
            self._duration = sound.duration
            if prepare := getattr(self._engine, "prepare", None):
                prepare(self._language.fixed)
            self._loaded, self._began = True, time.perf_counter()
            self._transcribe(sound)
            self.finished = not self._stop.is_set()
        except (Unreadable, EngineError) as e:
            self._error = str(e)
            log.warning("subtitles for a file stopped: %s", type(e).__name__)
        except Exception:
            log.exception("subtitles for a file stopped unexpectedly")
            self._error = tr("Reading the file stopped because of an internal error. Details are in the log.")
        finally:
            if sound:
                sound.close()

    def _transcribe(self, sound: SoundFile) -> None:
        stream = StreamingTranscriber(self._engine, self._speech, self._language)
        builder = make_builder(self._translate, tv=2 * (self._tv is not None))
        kept, first = np.zeros(0, np.float32), 0  # the latest sound, and the position where it begins
        turns = Turns(self._tv, lambda at, count: kept[at - first : at - first + count]) if self._tv else None
        waiting: list[np.ndarray] = []

        def go(final: bool) -> None:
            nonlocal kept, first
            new = np.concatenate([*waiting, np.zeros(0, np.float32)])
            waiting.clear()
            stream.add(new)
            if turns:
                kept = np.concatenate((kept, new))
                gone = max(0, len(kept) - KEPT * RATE)
                kept, first = kept[gone:], first + gone
            words = stream.step(final=final)
            if turns and words:
                words = turns.mark(words, first, first + len(kept))
            self.cues.put(builder.add(words))
            self._done = stream.end / RATE

        for piece in sound:
            if self._stop.is_set():
                return
            waiting.append(piece)
            if sum(map(len, waiting)) >= STEP * RATE:
                go(False)
        go(True)
