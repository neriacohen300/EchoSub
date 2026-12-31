"""Gives the subtitles of a file the times of a video file, by listening to some short places of it. Nothing is played. Must not import Qt."""

import logging
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from statistics import median

from ..subtitles import export
from ..subtitles.load import Script
from ..subtitles.match import RATES, Follower
from ..subtitles.model import Cue
from ..texts import tr
from ..transcribe import SPEECH_RATE as RATE
from ..transcribe.engine import Engine, EngineError
from ..transcribe.language import LanguageTracker
from ..transcribe.streaming import StreamingTranscriber
from ..transcribe.vad import find_speech
from .file import STEP, SoundFile, Unreadable

log = logging.getLogger(__name__)

PLACES = 6  # that are listened to
LONG = 40.0  # s of each, and LONGER if its place was not found
LONGER = 90.0
AGREE = 0.6  # s; places further apart than this belong to different cuts of the film


class Fit:
    """`start`, then look at `share`, `finished` and `error`. `cues` has the result; `save` writes it."""

    def __init__(self, engine: Engine, language: str | None, script: Script, video: Path, translate: Callable[[str, str], str | None] | None = None, speech=find_speech):
        self.script, self.video, self.cues = script, video, []
        self._engine, self._language, self._translate, self._speech = engine, LanguageTracker(language), translate, speech
        self._heard: list[Follower] = []  # one for each place that was found
        self.share, self.finished, self.error = 0.0, False, ""
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="fit", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.ident:
            self._thread.join()

    def save(self, path: Path) -> None:
        export.save(self.cues, path)

    def _run(self) -> None:
        sound = None
        try:
            sound = SoundFile(self.video)
            if prepare := getattr(self._engine, "prepare", None):
                prepare(self._language.fixed)
            length = sound.duration or self.script.length
            found = self._listen(sound, length)
            if self._stop.is_set():
                return
            if not found:
                self.error = tr("These subtitles do not seem to belong to {name}. Nothing was changed.", name=self.video.name)
                return
            self.cues = self._fitted(found)
            self.share, self.finished = 1.0, True
        except (Unreadable, EngineError) as e:
            self.error = str(e)
        except Exception:
            log.exception("fitting subtitles stopped unexpectedly")
            self.error = tr("Reading the file stopped because of an internal error. Details are in the log.")
        finally:
            if sound:
                sound.close()

    def _listen(self, sound: SoundFile, length: float) -> list[tuple[float, float, float]]:
        """Where the file's time 0 is, seen from each place, and the rate."""
        out = []
        for n in range(PLACES):
            start = max(0.0, length * (0.04 + 0.88 * n / (PLACES - 1)))
            stream, follower, begun = StreamingTranscriber(self._engine, self._speech, self._language, int(start * RATE)), Follower(self.script, self._translate), 0.0
            for piece in sound.pieces(start, LONGER, STEP):
                if self._stop.is_set():
                    return []
                stream.add(piece)
                begun += len(piece) / RATE
                follower.heard(stream.step())
                if begun >= LONG and follower.placed:
                    break
            follower.heard(stream.step(final=True))
            middle = start + begun / 2  # if the film runs at another speed that was not noticed yet, the place is right here
            if follower.placed and (place := follower.place(middle)):
                out.append((middle, *place))
                self._heard.append(follower)
            self.share = 0.95 * (n + 1) / PLACES
        return out

    def _fitted(self, found: list[tuple[float, float, float]]) -> list[Cue]:
        """One straight line through all places if they lie on one, or else each subtitle with the place nearest to it."""
        inside, lines = [((at - zero) / rate, at) for at, zero, rate in found], []
        first, last = inside[0], inside[-1]
        speeds = [*RATES, *(r * x for r in RATES for x in (24 / 23.976, 23.976 / 24))]
        if len(found) >= 4:  # a line through two places proves nothing: the film may have been cut between them
            speeds.append((last[1] - first[1]) / max(1.0, last[0] - first[0]))
        for rate in speeds:
            zero = median(at - i * rate for i, at in inside)
            if 0.9 < rate < 1.1 and all(abs(zero + i * rate - at) < AGREE for i, at in inside):
                # Now that the speed is known, each place can tell the time better
                better = [f.nearer(zero, rate) for f in self._heard]
                lines.append((max(better) - min(better), median(better), rate))
        if lines:
            _, zero, rate = min(lines)
            return self._moved(lambda time: (zero, rate))
        return self._moved(lambda time: min(found, key=lambda f: abs((f[0] - f[1]) / f[2] - time))[1:])

    def _moved(self, place) -> list[Cue]:
        out = []
        for c in self.script.cues:
            zero, rate = place(c.start)
            if zero + c.end * rate > 0:
                out.append(replace(c, start=max(0.0, zero + c.start * rate), end=zero + c.end * rate))
        return out


def beside(video: Path, language: str) -> Path:
    """Where players look for the subtitles of a video. Never a file that is there already."""
    names = [f"{video.stem}.srt", *([f"{video.stem}.{language}.srt"] if language else []), f"{video.stem}.EchoSub.srt"]
    n = 2
    while True:
        for name in names:
            if not (path := video.with_name(name)).exists():
                return path
        names, n = [f"{video.stem}.EchoSub{n}.srt"], n + 1
