"""Subtitles for browser video, made from sound the browser has loaded but not played yet. Nothing is delayed.

The extension sends the loaded sound and the player's position. We transcribe from the position on, as far ahead as there is sound.
"""

import base64
import itertools
import logging
import threading
import time
from dataclasses import dataclass

from ..bridge import PORT
from ..bridge.media import MediaAudio, PartDecoder, Spans
from ..bridge.server import BridgeServer
from ..subtitles.clock import Steady
from ..subtitles.cues import make_builder
from ..subtitles.model import Cue
from ..subtitles.store import CueStore
from ..subtitles.transcript import Source
from ..transcribe import SPEECH_RATE as RATE
from ..transcribe.engine import Engine, EngineError
from ..transcribe.language import LanguageTracker
from ..transcribe.streaming import StreamingTranscriber
from ..transcribe.vad import find_speech
from .live import heard

log = logging.getLogger(__name__)

AHEAD = 90.0  # s; no need to work further ahead than this
FIRST, STEP = 6.0, 3.0  # s of sound in the first and each following pass
LONGEST_STEP = 12.0  # s, the same when passes take long; always, and in the first pass too, with a slow engine
LEAST = 1.0  # s of new sound worth a pass while more is still to come
BACK = 0.5  # s before the position where transcription begins, to catch the first word
URGENT = 1.5  # s before a word is heard, its best text so far is used
HURRY = 5.0  # s, the same in the first pass at the playhead: waiting for a second pass would leave the first words without text
BEHIND = 60.0  # s of played sound kept in memory
STALE = 3.0  # s without news after which the position is no longer trusted
GONE = 6.0  # s without news after which the page counts as closed
VIDEOS = 4  # kept in memory

ids = itertools.count()


@dataclass
class PlayerState:
    """Position of the player as last reported. `at` is the PC's wall clock, the same one Python's time.time uses."""

    source: int
    time: float
    rate: float
    playing: bool
    at: float
    duration: float | None = None

    def now(self, clock: float) -> float:
        return self.time + (self.rate * min(max(0.0, clock - self.at), STALE) if self.playing else 0.0)


class Video:
    """The sound of one video, and its cues so far. `step` belongs to one thread; the rest may be called from any."""

    def __init__(self, engine: Engine, language: str | None, speech=find_speech, translate=None):
        self._translate = translate
        self.audio, self.cues = MediaAudio(), CueStore()
        self._engine, self._speech = engine, speech
        self.language = LanguageTracker(language)
        self._parts: dict[int, tuple[int, PartDecoder]] = {}  # by SourceBuffer: number of the part, decoder
        self._inits: dict[int, bytes] = {}
        self._lock = threading.Lock()
        self._replaced = False  # another sound track or quality was chosen
        self._covered = Spans()  # transcribed, or being transcribed
        self._stream: StreamingTranscriber | None = None
        self._builder = make_builder(translate)
        self._took = 0.0  # s the last pass took
        self._sure = 0  # position up to which the stream's words are final

    def receive(self, piece: dict) -> None:
        data = base64.b64decode(piece["data"])
        buffer, part = int(piece["buffer"]), int(piece["part"])
        number, decoder = self._parts.get(buffer, (None, None))
        if piece["init"]:
            if self._inits.get(buffer, data) != data:
                with self._lock:
                    self._replaced = True
            self._inits[buffer] = data
        if number != part:
            if decoder:
                decoder.close()
            decoder = PartDecoder(str(piece["mime"]), float(piece["offset"]), self.audio)
            self._parts[buffer] = (part, decoder)
            if not piece["init"] and buffer in self._inits:
                decoder.feed(self._header(self._inits[buffer]))
        decoder.feed(data)

    @staticmethod
    def _header(init: bytes) -> bytes:
        """The description at the beginning of a file, without the first sound if both came together."""
        for mark, back in ((b"\x1f\x43\xb6\x75", 0), (b"moof", 4)):
            at = init.find(mark)
            if at > back:
                return init[: at - back]
        return init

    def close(self) -> None:
        for _, decoder in self._parts.values():
            decoder.close()

    def ahead(self, now: float) -> float:
        """Seconds from `now` on that are transcribed."""
        with self._lock:
            return max(0.0, (self._covered.first_outside(int(now * RATE)) / RATE) - now)

    def step(self, now: float, rate: float = 1.0, duration: float | None = None) -> bool:
        """One pass of the model for what is needed next. False if there is nothing to do yet."""
        with self._lock:
            replaced, self._replaced = self._replaced, False
        if replaced:
            self._start_over(now)
        have, position = self.audio.spans(), max(0, int((now - BACK) * RATE))
        with self._lock:
            want = self._covered.first_outside(position)
        if self._stream and want != self._stream.end:
            self._abandon()
            with self._lock:
                want = self._covered.first_outside(position)
        if not have.holding(want):  # not loaded: perhaps something further on is
            later = have.next_start(want)
            if later is None:
                return False
            with self._lock:
                want = self._covered.first_outside(later)
            if self._stream:
                self._abandon()
        held = have.holding(want)
        if not held or want > (now + AHEAD) * RATE:
            return False
        with self._lock:
            following = self._covered.next_start(want + 1)
        limit = min(held[1], held[1] if following is None else following)
        closed = following is not None and following <= held[1]  # joins on to what was transcribed before
        ended = duration is not None and held[1] >= (duration - 0.5) * RATE
        if getattr(self._engine, "slow", False):
            size = LONGEST_STEP
        else:
            size = min(LONGEST_STEP, max(STEP, 1.5 * self._took * rate)) if self._stream else FIRST
        length = min(limit - want, int(size * RATE))
        final = want + length == limit and (closed or ended)
        if length < LEAST * RATE and not final:
            return False
        urgent = URGENT
        if not self._stream:
            urgent = HURRY if want < (now + 1) * RATE else URGENT
            self._stream, self._builder, self._sure = StreamingTranscriber(self._engine, self._speech, self.language, want), make_builder(self._translate, ids), want
        self._stream.add(self.audio.read(want, want + length))
        with self._lock:
            self._covered.add(want, want + length)
        began = time.perf_counter()
        words = self._stream.step(now + max(urgent, 2 * self._took) * rate, final)  # the next words come after two passes
        self._took = time.perf_counter() - began
        if words:
            self._sure = max(self._sure, int(words[-1].end * RATE))
            self.cues.put(self._builder.add(words, now), now)
        if final:
            self._stream = None
        self.audio.forget(0, int((now - BEHIND) * RATE))
        return True

    def _abandon(self) -> None:
        """The user went elsewhere: words that were not final yet are not covered."""
        with self._lock:
            self._covered.remove(self._sure, self._stream.end)
        self._stream = None

    def _start_over(self, now: float) -> None:
        """Another sound track may be in another language. Keep only what is on screen."""
        self._stream = None
        with self._lock:
            self._covered.remove(int(now * RATE), 1 << 62)
        self.cues.remove_from(now)


class BrowserSession:
    """One run from Start to Stop."""

    def __init__(self, engine: Engine, language: str | None, code: str, port: int = PORT, speech=find_speech, translate=None):
        self._translate = translate
        self._engine, self._language, self._code, self._port, self._speech = engine, language, code, port, speech
        self._lock = threading.Lock()
        self._pages: dict[str, tuple[PlayerState, float, float]] = {}  # with the time of the last news, and since when it plays or not
        self._steady = Steady()
        self._next: dict[str, int] = {}
        self._refused = -GONE  # when the extension last came without the right code
        self.videos: dict[tuple[str, int], Video] = {}  # most recently used last
        self._server: BridgeServer | None = None
        self._error: str | None = None
        self._loaded = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="look-ahead", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join()

    def receive(self, message: dict) -> dict:
        """A message of the extension. The answer says which piece of sound is wanted next."""
        page, first, s = str(message["page"]), int(message["from"]), message["state"]
        state = PlayerState(int(s["source"]), float(s["time"]), float(s["rate"]), bool(s["playing"]), float(s["at"]),
                            None if s["duration"] is None else float(s["duration"]))
        with self._lock:
            news = time.monotonic()
            before = self._pages.get(page)
            self._pages[page] = (state, news, before[2] if before and before[0].playing == state.playing else news)
            expected = self._next.get(page, 0)
            for number, piece in enumerate(message["pieces"], first):
                if number >= expected:
                    self._video(page, int(piece["source"])).receive(piece)
                    expected = number + 1
            self._next[page] = expected
            return {"next": expected}

    def refused(self) -> None:
        self._refused = time.monotonic()

    def _video(self, page: str, source: int) -> Video:
        key = (page, source)
        video = self.videos.pop(key, None) or Video(self._engine, self._language, self._speech, self._translate)
        self.videos[key] = video
        while len(self.videos) > VIDEOS:
            self.videos.pop(next(iter(self.videos))).close()
        return video

    def current(self) -> tuple[Video | None, PlayerState | None]:
        """The video being watched: the page that plays, or else the last one that did. Of several, the one that began last, so that it does not alternate."""
        with self._lock:
            fresh = [(s.playing, since, page, s) for page, (s, news, since) in self._pages.items() if time.monotonic() - news < GONE]
            if not fresh:
                return None, None
            _, _, page, state = max(fresh, key=lambda x: x[:3])
            return self.videos.get((page, state.source)), state

    def lines(self) -> list[Cue]:
        video, state = self.current()
        if not video:
            return []
        cue = video.cues.at(self._steady(state.now(time.time()), video))
        return [cue] if cue and not self.failed else []

    def sources(self) -> list[Source]:
        """For the transcript. Times are those of the video."""
        with self._lock:
            return [Source("YouTube video", video.cues) for video in self.videos.values()]

    @property
    def failed(self) -> bool:
        return self._error is not None

    def status(self) -> str:
        if self._error:
            return self._error
        if not self._loaded:
            return "Loading the speech models…"
        video, state = self.current()
        if not state and time.monotonic() - self._refused < GONE:
            return "The extension needs the code below. Click its icon in the browser and type it there"
        if not state:
            return "Waiting for YouTube. Reload its page if a video is already open"
        if not video:
            return "Waiting for the video's sound…"
        language = heard(video.language.current, self._translate)
        return "YouTube" + (f": {language}" if language else "") + f", {video.ahead(state.now(time.time())):.0f} s ready"

    def _run(self) -> None:
        try:
            self._server = BridgeServer(self.receive, self._code, self.refused, self._port)
            self._server.start()
            if prepare := getattr(self._engine, "prepare", None):
                prepare(self._language)
            self._loaded = True
            while not self._stop.is_set():
                video, state = self.current()
                if not (video and video.step(state.now(time.time()), state.rate, state.duration)):
                    self._stop.wait(0.1)
        except EngineError as e:
            log.error("%s", e)
            self._error = str(e)
        except OSError as e:
            log.error("the browser connection could not be opened: %s", e)
            self._error = "Another program is using EchoSub's connection to the browser."
        except Exception:
            log.exception("look-ahead stopped unexpectedly")
            self._error = "Subtitles for YouTube stopped because of an internal error. Details are in the log."
        finally:
            if self._server:
                self._server.stop()
            for video in self.videos.values():
                video.close()
