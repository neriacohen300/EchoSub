"""Subtitles for browser video, made from sound the browser has loaded but not played yet. Nothing is delayed.

The extension sends the loaded sound and the player's position. We transcribe from the position on, as far ahead as there is sound.
"""

import base64
import itertools
import logging
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass

from ..bridge import PORT
from ..bridge.media import MediaAudio, PartDecoder, Spans
from ..bridge.server import BridgeServer
from ..subtitles.clock import Steady
from ..subtitles.cues import make_builder
from ..subtitles.model import Cue
from ..subtitles.store import CueStore
from ..subtitles.transcript import Source
from ..texts import tr
from ..transcribe import SPEECH_RATE as RATE
from ..transcribe.engine import Engine, EngineError
from ..transcribe.language import LanguageTracker
from ..transcribe.speakers import SpeakerChanges, Turns
from ..transcribe.streaming import StreamingTranscriber
from ..transcribe.vad import find_speech
from .live import heard
from .measures import Measures

log = logging.getLogger(__name__)

AHEAD = 90.0  # s; no need to work further ahead than this
FIRST, STEP = 6.0, 3.0  # s of sound in the first and each following pass
LONGEST_STEP = 12.0  # s, the same when passes take long; always, and in the first pass too, with a slow engine
LEAST = 1.0  # s of new sound worth a pass while more is still to come
BACK = 0.5  # s before the position where transcription begins, to catch the first word
URGENT = 1.5  # s before a word is heard, its best text so far is used
HURRY = 5.0  # s, the same in the first pass at the playhead: waiting for a second pass would leave the first words without text
HURRY_SLOW = 10.0  # s, the same with a slow engine, whose second pass comes late
BEHIND = 60.0  # s of played and transcribed sound kept in memory
MOST = 600.0  # s of other sound kept on either side of the position, once there is more than this
STALE = 3.0  # s without news after which the position is no longer trusted
GONE = 6.0  # s without news after which the page counts as closed
VIDEOS = 4  # kept in memory
ENOUGH = 2.0  # s of finished subtitles with which a waiting video goes on
LONGEST_WAIT = 12.0  # s; then it goes on without
SKIPPED = 1.0  # s; a larger jump of the position is a skip

ids = itertools.count()


def video_title(page: str) -> str:
    """The title of the page without what YouTube adds: "(3) Name - YouTube"."""
    title = re.sub(r"^\(\d+\+?\)\s+|\s+- YouTube$", "", " ".join(page.split())[:300])
    return "" if title == "YouTube" else title


@dataclass
class PlayerState:
    """Position of the player as last reported. `at` is the PC's wall clock, the same one Python's time.time uses."""

    source: int
    time: float
    rate: float
    playing: bool
    at: float
    duration: float | None = None  # None: a live stream
    held: bool = False  # it would play, but waits because we asked it to
    exempt: bool = False  # an advertisement or a preview, which never waits

    def now(self, clock: float) -> float:
        return self.time + (self.rate * min(max(0.0, clock - self.at), STALE) if self.playing else 0.0)


class Waiting:
    """Decides when the video of one page waits for its first subtitles: at the start, and after a skip to where none are ready."""

    def __init__(self):
        self._last: PlayerState | None = None
        self._open = True  # may still wait at this start
        self._since: float | None = None  # when it began to wait

    def __call__(self, state: PlayerState, ready: float | None, need: float, clock: float) -> bool:
        """`ready`: seconds of finished subtitles from the position on; None if we cannot make any at the moment."""
        last, self._last = self._last, state
        if last is None or state.source != last.source or abs(state.time - last.time - (last.rate * (state.at - last.at) if last.playing else 0)) > SKIPPED:
            self._open, self._since = True, None
        elif last.held and not state.held:
            self._open = False  # it goes on, perhaps because the user pressed play
        if state.exempt or state.duration is None:
            self._open = False
        if not self._open or ready is None or not (state.playing or state.held):
            return False
        if self._since is None:
            self._since = clock
        self._open = ready < min(need, state.duration - state.time - 0.5) and clock - self._since < LONGEST_WAIT
        return self._open


class Video:
    """The sound of one video, and its cues so far. `step` belongs to one thread; the rest may be called from any."""

    def __init__(self, engine: Engine, language: str | None, speech=find_speech, translate=None, tv: SpeakerChanges | None = None):
        self._translate, self._tv = translate, tv
        self._turns: Turns | None = None  # of the stream
        self.audio, self.cues = MediaAudio(), CueStore()
        self.titles: Counter[str] = Counter()  # how often each was seen: around a change of video, the page shows the wrong one for a moment
        self._engine, self._speech = engine, speech
        self.language = LanguageTracker(language)
        self._parts: dict[int, tuple[int, PartDecoder]] = {}  # by SourceBuffer: number of the part, decoder
        self._inits: dict[int, bytes] = {}
        self._lock = threading.Lock()
        self._replaced = False  # another sound track or quality was chosen
        self._covered = Spans()  # transcribed, or being transcribed
        self._stream: StreamingTranscriber | None = None
        self._builder = make_builder(translate, tv=2 * (tv is not None))
        self._took = 0.0  # s the last pass took
        self._sure = 0  # position up to which the stream's words are final
        self._pending: tuple[int, int] | None = None  # what the stream has heard but not finished

    @property
    def title(self) -> str:
        return self.titles.most_common(1)[0][0] if self.titles else tr("YouTube video")

    def receive(self, piece: dict) -> None:
        data = base64.b64decode(piece["data"])
        buffer, part = int(piece["buffer"]), int(piece["part"])
        number, decoder = self._parts.get(buffer, (None, None))
        other = False  # another track or quality
        if piece["init"]:
            other = self._inits.get(buffer, data) != data
            self._inits[buffer] = data
        if number != part:
            if decoder:
                decoder.close()
                if other:
                    decoder.join()  # or its last sound could come after the new one
            decoder = PartDecoder(str(piece["mime"]), float(piece["offset"]), self.audio, self._replace_from if other else None)
            self._parts[buffer] = (part, decoder)
            if not piece["init"] and buffer in self._inits:
                decoder.feed(self._header(self._inits[buffer]))
        decoder.feed(data)

    def _replace_from(self, position: int) -> None:
        """Another track begins here. What is loaded of the old one further on will be replaced too, so it must not be transcribed meanwhile."""
        self.audio.forget(position, 1 << 62)
        with self._lock:
            self._replaced = True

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

    def ready(self, now: float) -> float:
        """Seconds from `now` on whose subtitles are finished."""
        position = int(now * RATE)
        with self._lock:
            start = self._covered.next_start(position)
            if self._covered.holding(position) is None and start is not None and start - position < BACK * RATE:
                position = start  # the sound of a video may begin a little after its picture
            end = self._covered.first_outside(position)
            if self._pending and self._pending[0] <= end and position < self._pending[1]:
                end = self._pending[0]
        return max(0.0, end / RATE - now)

    @property
    def enough(self) -> float:
        """Seconds of finished subtitles with which playback will not catch up with us."""
        return max(ENOUGH, 1.2 * self._took)

    def step(self, now: float, rate: float = 1.0, duration: float | None = None) -> bool:
        """One pass of the model for what is needed next. False if there is nothing to do yet."""
        with self._lock:
            replaced, self._replaced = self._replaced, False
        if replaced:
            self._start_over(now)
        self._forget(now)
        have, position = self.audio.spans(), max(0, int((now - BACK) * RATE))
        want = self._wanted(have, position)
        if want is None:
            return False
        if self._stream and want != self._stream.end:
            self._abandon()
            want = self._wanted(have, position)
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
            hurry = HURRY_SLOW if getattr(self._engine, "slow", False) else HURRY
            urgent = hurry if want < (now + 1) * RATE else URGENT
            self._stream, self._builder, self._sure = StreamingTranscriber(self._engine, self._speech, self.language, want), make_builder(self._translate, ids, tv=2 * (self._tv is not None)), want
            self._began, self._turns = want, Turns(self._tv, lambda first, count: self.audio.read(first, first + count)) if self._tv else None
        self._stream.add(self.audio.read(want, want + length))
        with self._lock:
            self._covered.add(want, want + length)
            self._pending = (self._pending[0] if self._pending else want, want + length)
        began = time.perf_counter()
        words = self._stream.step(now + max(urgent, 2 * self._took) * rate, final)  # the next words come after two passes
        self._took = time.perf_counter() - began
        if words:
            self._sure = max(self._sure, int(words[-1].end * RATE))
            if self._turns:
                words = self._turns.mark(words, self._began, want + length)
            self.cues.put(self._builder.add(words, now), now)
        with self._lock:
            self._pending = None if final else (self._stream.settled, want + length)
        if final:
            self._stream = None
        return True

    def _forget(self, now: float) -> None:
        """Only sound that is transcribed: the browser does not send it again when the user comes back to what was skipped, and after a skip back
        its new sound may be here before we know the new position."""
        done, behind = Spans(), int((now - BEHIND) * RATE)
        with self._lock:
            done.all = list(self._covered.all)
        if self._stream:
            done.remove(self._sure, self._stream.end)  # not final yet
        for start, end in done.all:
            self.audio.forget(start, min(end, behind))
        if sum(end - start for start, end in self.audio.spans().all) > MOST * RATE:
            self.audio.forget(0, int((now - MOST) * RATE))
            self.audio.forget(int((now + MOST) * RATE), 1 << 62)

    def _wanted(self, have: Spans, position: int) -> int | None:
        """Where to transcribe next: at `position`, or after what is done there, or if that is not loaded, further on. None: no sound."""
        with self._lock:
            want = self._covered.first_outside(position)
            if not have.holding(want):
                later = have.next_start(want)
                return None if later is None else self._covered.first_outside(later)
            return want

    def _abandon(self) -> None:
        """The user went elsewhere: words that were not final yet are not covered."""
        with self._lock:
            self._covered.remove(self._sure, self._stream.end)
            self._pending = None
        self._stream = None

    def _start_over(self, now: float) -> None:
        """Another sound track may be in another language. Keep only what is on screen."""
        self._stream = None
        with self._lock:
            self._covered.remove(int(now * RATE), 1 << 62)
            self._pending = None
        self.cues.remove_from(now)


class BrowserSession:
    """One run from Start to Stop."""

    def __init__(self, engine: Engine, language: str | None, code: str, port: int = PORT, speech=find_speech, translate=None, wait=True, tv=None):
        """`wait`: a video waits until its first subtitles are ready. `tv`: a SpeakerChanges, for captions in the way of television."""
        self._translate, self._wait, self._tv = translate, wait, tv
        self._waiting: dict[str, Waiting] = {}  # by page
        self._engine, self._language, self._code, self._port, self._speech = engine, language, code, port, speech
        self._lock = threading.Lock()
        self._pages: dict[str, tuple[PlayerState, float, float]] = {}  # with the time of the last news, and since when it plays or not
        self._steady = Steady()
        self._next: dict[str, int] = {}
        self._refused = -GONE  # when the extension last came without the right code
        self._came = -GONE  # when it last came with it
        self.outdated = False  # the extension in the browser is older than EchoSub. The browser keeps the old one until it is reloaded by hand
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
        """A message of the extension. The answer says which piece of sound is wanted next, and whether the video should wait."""
        page, first, s = str(message["page"]), int(message["from"]), message["state"]
        if not max(abs(s["time"]), abs(s["rate"])) < 1e9:
            raise ValueError("time or speed")
        state = PlayerState(int(s["source"]), float(s["time"]), float(s["rate"]), bool(s["playing"]), float(s["at"]),
                            None if s["duration"] is None else float(s["duration"]),
                            bool(s.get("held")), bool(s.get("exempt")))
        with self._lock:
            news = self._came = time.monotonic()
            self.outdated = "title" not in message  # what the newest extension added; change it when a later one adds more
            before = self._pages.get(page)
            self._pages[page] = (state, news, before[2] if before and (before[0].playing or before[0].held) == (state.playing or state.held) else news)
            expected = self._next.get(page, 0)
            for number, piece in enumerate(message["pieces"], first):
                if number >= expected:
                    self._video(page, int(piece["source"])).receive(piece)
                    expected = number + 1
            self._next[page] = expected
            title, watched = video_title(str(message.get("title") or "")), self.videos.get((page, state.source))
            if title and watched and not state.exempt:
                watched.titles[title] += 1
            waiting = self._waiting.setdefault(page, Waiting())
        return {"next": expected, "hold": self._wait and self._should_wait(waiting, state)}

    def _should_wait(self, waiting: Waiting, state: PlayerState) -> bool:
        video, watched = self.current()
        able = video is not None and watched is state and self._loaded and not self.failed
        return waiting(state, video.ready(state.now(time.time())) if able else None, video.enough * state.rate if able else 0.0, time.monotonic())

    def refused(self) -> None:
        self._refused = time.monotonic()

    def paired(self) -> None:
        self._came = time.monotonic()

    @property
    def extension(self) -> bool | None:
        """Is it connected? False if its code is wrong, None if it was not heard lately: it only speaks from YouTube pages."""
        if max(self._came, self._refused) < time.monotonic() - GONE:
            return None
        return self._came >= self._refused

    def measures(self) -> Measures:
        video, state = self.current()
        if not video:
            return Measures()
        ahead = video.ahead(state.now(time.time()))
        return Measures(0.0 if ahead else None, ahead)

    def _video(self, page: str, source: int) -> Video:
        key = (page, source)
        video = self.videos.pop(key, None) or Video(self._engine, self._language, self._speech, self._translate, self._tv)
        self.videos[key] = video
        while len(self.videos) > VIDEOS:
            self.videos.pop(next(iter(self.videos))).close()
        return video

    def current(self) -> tuple[Video | None, PlayerState | None]:
        """The video being watched: the page that plays, or else the last one that did. Of several, the one that began last, so that it does not alternate."""
        with self._lock:
            fresh = [(s.playing or s.held, since, page, s) for page, (s, news, since) in self._pages.items() if time.monotonic() - news < GONE]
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
            return [Source(video.title, video.cues) for video in self.videos.values()]

    @property
    def failed(self) -> bool:
        return self._error is not None

    def status(self) -> str:
        if self._error:
            return self._error
        if not self._loaded:
            return tr("Loading the speech models…")
        video, state = self.current()
        if not state and time.monotonic() - self._refused < GONE:
            return tr("The extension needs the code from Settings. Click its icon in the browser and type it there")
        if not state:
            return tr("Waiting for YouTube. Reload its page if a video is already open")
        if not video:
            return tr("Waiting for the video's sound…")
        language = heard(video.language.current, self._translate)
        return "YouTube" + (f": {language}" if language else "") + tr(", {seconds:.0f} s ready", seconds=video.ahead(state.now(time.time())))

    def _run(self) -> None:
        try:
            self._server = BridgeServer(self.receive, self._code, self.refused, self._port, self.paired)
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
            self._error = tr("Another program is using EchoSub's connection to the browser.")
        except Exception:
            log.exception("look-ahead stopped unexpectedly")
            self._error = tr("Subtitles for YouTube stopped because of an internal error. Details are in the log.")
        finally:
            if self._server:
                self._server.stop()
            for video in self.videos.values():
                video.close()
