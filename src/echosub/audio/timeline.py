"""Rolling audio buffer addressed by position on the source timeline.

Capture delivers nothing while nothing plays, so pauses must be filled with silence. Arrival time alone cannot tell a
pause from data that is merely late. So when a block is late it is held back: if following blocks catch up, it was late
and nothing is added; if they stay equally late, that much time really passed without audio, and silence is added.
Audio lost while our reader was stuck shows up the same way and is replaced by silence too. A backlog arrives faster than real time, so a pause is only concluded after enough real time as well.
"""

import threading
from bisect import bisect_right
from collections import deque

import numpy as np

from .source import CHANNELS, RATE, AudioBlock

TOLERANCE = 0.012  # s; lateness below this is normal. Windows sometimes delivers one app's sound a packet (10 ms) later for a while
HOLD = 0.150  # s of late audio, arriving no faster than real time, needed to call it a pause
HELD_IDLE = 0.100  # s without data after which held audio is settled
IDLE_AFTER = 0.300  # s without audio before silence is added while waiting
IDLE_MARGIN = 0.150  # s the timeline then stays behind the clock
REST = 1.0  # s of complete silence that count as a pause of the player. Quiet places of a film are hardly ever completely silent
MOST_RESTS = 200  # kept one by one
DRIFT_STEP = 0.0005  # s per second; follows slow differences between the audio and PC clocks


class Timeline:
    """One writer thread calls `add`; any thread may read."""

    def __init__(self, seconds: float = 60.0):
        self._size = int(seconds * RATE)
        self._ring = np.zeros((self._size, CHANNELS), np.float32)
        self._lock = threading.Lock()
        self._end = 0
        # The clock time of position p is base + p / RATE. Each entry (position, base) holds from that position on.
        self._anchors: list[tuple[int, float]] = []
        self._base = 0.0
        # Audio not yet placed: (samples, arrival time, arrival time minus all audio received so far).
        self._held: deque[tuple[np.ndarray, float, float]] = deque()
        self._held_frames = 0
        self._received = 0
        self._window_late = float("inf")
        self._window_frames = 0
        self.silence_frames = 0
        self.pauses = 0
        self._sounded = 0  # position after the last sample that is not complete silence
        self._rested = 0  # samples of silence before those in `_rests`
        self._rests: list[tuple[int, int]] = []  # complete silence of at least REST, which nearly always is a paused player

    @property
    def start(self) -> int:
        """Oldest position still in memory."""
        return max(0, self._end - self._size)

    @property
    def end(self) -> int:
        """Position after the newest sample."""
        return self._end

    def played(self, position: float) -> float:
        """`position` without the time in which nothing was played at all. It stands still during a pause."""
        with self._lock:
            out = position - self._rested
            for start, end in self._rests:
                out -= max(0.0, min(position, end) - start)
            if self._end - self._sounded >= REST * RATE:
                out -= max(0.0, position - self._sounded)
            return out

    def read(self, position: int, frames: int) -> np.ndarray:
        """Copy of `frames` samples from `position`. Raises IndexError if any of them is not in memory."""
        with self._lock:
            if frames < 0 or position < self.start or position + frames > self._end:
                raise IndexError(f"{position}+{frames} is outside {self.start}..{self._end}")
            at = position % self._size
            first = min(frames, self._size - at)
            return np.concatenate((self._ring[at : at + first], self._ring[: frames - first]))

    def clock_at(self, position: int) -> float | None:
        """Performance counter time at which the sample at `position` was captured. None before the first block."""
        with self._lock:
            if not self._anchors:
                return None
            i = bisect_right(self._anchors, position, key=lambda a: a[0])
            return self._anchors[max(0, i - 1)][1] + position / RATE

    def add(self, block: AudioBlock) -> None:
        n = len(block.samples)
        if not self._anchors:
            self._rebase(block.arrived - n / RATE)
        if n == 0:
            self._idle(block.arrived)
            return
        self._received += n
        self._held.append((block.samples, block.arrived, block.arrived - self._received / RATE))
        self._held_frames += n
        self._settle(block.arrived, final=False)

    def _idle(self, now: float) -> None:
        if self._held:
            if now - self._held[-1][1] > HELD_IDLE:
                self._settle(now, final=True)
            return
        behind = now - self._base - self._end / RATE
        if behind > IDLE_AFTER:
            self._write_silence(behind - IDLE_MARGIN)

    def _settle(self, now: float, final: bool) -> None:
        """Place held audio as far as it is certain, or all of it if `final`.

        A block was really captured no later than the least late of itself and everything after it. So the next block
        is placed by the minimum over all held blocks, and so is every block up to the one with that minimum.
        """
        while self._held:
            least = min(range(len(self._held)), key=lambda i: self._held[i][2])
            late = self._held[least][2] - self._base - self.silence_frames / RATE
            if late > TOLERANCE:
                waited = now - self._held[0][1]
                if not final and (waited < HOLD or self._held_frames < HOLD * RATE):
                    return
                self._write_silence(late)
                self.pauses += 1
                late = 0.0
            for i in range(least + 1):
                samples = self._held.popleft()[0]
                self._held_frames -= len(samples)
                self._write(samples, late if i == least else TOLERANCE)

    def _rebase(self, base: float) -> None:
        with self._lock:
            self._base = base
            self._anchors.append((self._end, base))
            oldest = bisect_right(self._anchors, self.start, key=lambda a: a[0]) - 1
            if oldest > 0:
                del self._anchors[:oldest]

    def _write(self, x: np.ndarray, late: float) -> None:
        if late < 0:  # arrived earlier than thought possible: the estimate was too late
            self._rebase(self._base + late)
            late = 0.0
        sounds = bool(x.any())
        with self._lock:
            n = len(x)
            if sounds:
                if self._end - self._sounded >= REST * RATE and self._sounded:
                    self._rests.append((self._sounded, self._end))
                    if len(self._rests) > MOST_RESTS:  # nobody asks for positions that old
                        start, end = self._rests.pop(0)
                        self._rested += end - start
                self._sounded = self._end + n
            kept = x[-self._size :]
            at = (self._end + n - len(kept)) % self._size
            first = min(len(kept), self._size - at)
            self._ring[at : at + first] = kept[:first]
            self._ring[: len(kept) - first] = kept[first:]
            self._end += n
        # Follow slow clock drift: once a second, move towards the least late block of that second.
        self._window_late = min(self._window_late, late)
        self._window_frames += n
        if self._window_frames >= RATE:
            if self._window_late > 0:
                self._rebase(self._base + min(self._window_late, DRIFT_STEP))
            self._window_late, self._window_frames = float("inf"), 0

    def _write_silence(self, seconds: float) -> None:
        n = round(seconds * RATE)
        with self._lock:
            clear = min(n, self._size)  # after sleep the gap can be hours; only the buffer needs clearing
            at = (self._end + n - clear) % self._size
            first = min(clear, self._size - at)
            self._ring[at : at + first] = 0
            self._ring[: clear - first] = 0
            self._end += n
        self.silence_frames += n
