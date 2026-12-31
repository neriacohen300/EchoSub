"""Sound of one browser video, addressed by the time shown in its player."""

import logging
import threading
from collections import deque
from collections.abc import Callable

import numpy as np

from ..transcribe import SPEECH_RATE as RATE

log = logging.getLogger(__name__)

JOINED = int(0.03 * RATE)  # samples; smaller gaps and overlaps are rounding in the file's time stamps


SMALL_GAP = RATE // 20  # 50 ms


class Spans:
    """Sorted, non-overlapping stretches [start, end) of whole numbers."""

    def __init__(self):
        self.all: list[tuple[int, int]] = []

    def add(self, start: int, end: int) -> None:
        if end <= start:
            return
        apart = [s for s in self.all if s[1] < start or s[0] > end]
        touching = [s for s in self.all if not (s[1] < start or s[0] > end)]
        self.all = sorted([*apart, (min([start, *(s[0] for s in touching)]), max([end, *(s[1] for s in touching)]))])

    def remove(self, start: int, end: int) -> None:
        if end <= start:
            return
        self.all = [part for a, b in self.all for part in ((a, min(b, start)), (max(a, end), b)) if part[0] < part[1]]

    def holding(self, position: int) -> tuple[int, int] | None:
        return next((s for s in self.all if s[0] <= position < s[1]), None)

    def first_outside(self, position: int) -> int:
        """The first number from `position` on that is in no stretch."""
        held = self.holding(position)
        return held[1] if held else position

    def next_start(self, position: int) -> int | None:
        return next((s[0] for s in self.all if s[0] >= position), None)


class MediaAudio:
    """16 kHz mono sound in blocks, so that only what is needed takes memory. Any thread may use it."""

    BLOCK = 10 * RATE

    def __init__(self):
        self._lock = threading.Lock()
        self._blocks: dict[int, np.ndarray] = {}
        self._spans = Spans()

    def put(self, position: int, samples: np.ndarray) -> None:
        if position < 0:
            samples, position = samples[-position:], 0
        with self._lock:
            done = 0
            while done < len(samples):
                block, at = divmod(position + done, self.BLOCK)
                part = samples[done : done + self.BLOCK - at]
                if block not in self._blocks:
                    self._blocks[block] = np.zeros(self.BLOCK, np.float32)
                self._blocks[block][at : at + len(part)] = part
                done += len(part)
            # Stretches from two files seldom meet exactly. Browsers play over such gaps, so nothing must wait there either
            before = max((b for _, b in self._spans.all if b <= position), default=None)
            after = self._spans.next_start(position + len(samples))
            start = position if before is None or position - before > SMALL_GAP else before
            end = position + len(samples)
            self._spans.add(start, end if after is None or after - end > SMALL_GAP else after)

    def read(self, start: int, end: int) -> np.ndarray:
        """Silence stands in for sound that is not there."""
        out = np.zeros(max(0, end - start), np.float32)
        with self._lock:
            for block in range(start // self.BLOCK, -(-end // self.BLOCK)):
                if block in self._blocks:
                    first = block * self.BLOCK
                    a, b = max(start, first), min(end, first + self.BLOCK)
                    out[a - start : b - start] = self._blocks[block][a - first : b - first]
        return out

    def spans(self) -> Spans:
        with self._lock:
            copy = Spans()
            copy.all = list(self._spans.all)
            return copy

    def forget(self, start: int, end: int) -> None:
        with self._lock:
            self._spans.remove(start, end)
            for block in list(self._blocks):
                if not any(a < (block + 1) * self.BLOCK and b > block * self.BLOCK for a, b in self._spans.all):
                    del self._blocks[block]


def protected(init: bytes) -> bool:
    """Whether the description at the beginning of a file says that the sound is encrypted, as in films from streaming services."""
    if init.startswith(b"\x1a\x45\xdf\xa3"):
        return b"\x50\x35" in init[init.find(b"\x6d\x80") :] if b"\x6d\x80" in init else False  # WebM: ContentEncryption within ContentEncodings
    return b"enca" in init


class PartDecoder:
    """Decodes one unbroken run of file bytes on its own thread, as they arrive."""

    def __init__(self, mime: str, offset: float, audio: MediaAudio, begins: Callable[[int], None] | None = None):
        """`begins` is called with the position of the first sound, before it is put into `audio`."""
        self._begins = begins
        self._format = "webm" if "webm" in mime else "mp3" if "audio/mpeg" in mime else "mp4"
        self._offset, self._audio = offset, audio
        self._ready = threading.Condition()
        self._data: deque[bytes] = deque()
        self._closed = False
        self.failed = False
        self._thread = threading.Thread(target=self._run, name="browser-audio", daemon=True)
        self._thread.start()

    def feed(self, data: bytes) -> None:
        if not data:
            return  # would look like the end of the file
        with self._ready:
            self._data.append(data)
            self._ready.notify()

    def close(self) -> None:
        """No more bytes will come. What was received is still decoded."""
        with self._ready:
            self._closed = True
            self._ready.notify()

    def join(self) -> None:
        self._thread.join()

    def read(self, size: int) -> bytes:
        """Called by the decoder: at least one byte, or none at the end."""
        with self._ready:
            self._ready.wait_for(lambda: self._data or self._closed)
            if not self._data:
                return b""
            data = self._data.popleft()
            if len(data) > size:
                self._data.appendleft(data[size:])
                data = data[:size]
            return data

    def _run(self) -> None:
        import av  # slow to load, and already needed by faster-whisper

        resampler, expected, position = None, 0, 0

        def put(frame) -> None:
            nonlocal position
            for out in resampler.resample(frame):
                x = out.to_ndarray().reshape(-1)
                self._audio.put(position, x)
                position += len(x)

        try:
            with av.open(self, format=self._format) as file:
                stream = file.streams.audio[0]
                for frame in file.decode(stream):
                    if frame.time is None:
                        continue
                    at = round((frame.time + self._offset) * RATE)
                    if resampler is None or abs(at - expected) > JOINED:
                        if resampler:
                            put(None)  # the last ms, which it keeps until then
                        resampler = av.AudioResampler(format="flt", layout="mono", rate=RATE, threads=1)  # by itself it starts one for each core, and they live on until Python tidies up
                        position = expected = at
                        if self._begins:
                            self._begins(at)
                            self._begins = None
                    expected += frame.samples * RATE / frame.sample_rate
                    put(frame)
                if resampler:
                    put(None)
        except (av.error.FFmpegError, IndexError, OSError) as e:
            if not self._closed:
                self.failed = True
                log.warning("sound from the browser could not be decoded: %s", type(e).__name__)
