"""Plays the timeline a fixed time late, and knows which moment of it is being heard."""

import logging
import sys
import threading
import time
from collections import deque

import numpy as np

from ..texts import tr
from .devices import DeviceWatcher
from .source import CHANNELS, RATE
from .timeline import Timeline

if sys.platform == "win32":
    import pyaudiowpatch as pa

log = logging.getLogger(__name__)

BLOCK = 1920  # samples placed at a time, 40 ms
BUFFER = 5 * BLOCK  # samples per callback. 40 ms ran dry when we were held up for 60 ms, which happens; 200 ms survives 130 ms (measured)
SILENT = 0.002  # peak below which samples can be left out or repeated without being heard
QUIET_STEP = 480  # samples corrected at most in one silent block
SLOW_STEP = 5  # samples corrected at most in one block with sound: 0.26% faster or slower
GOOD = 0.010  # s of error left alone; the measured capture time of an app moves by some ms without any drift
BAD = 0.040  # s of error corrected even while there is sound
LOST = 0.500  # s of error after which playback jumps


class OutputClock:
    """When the samples given to the output are heard, and how much silence the output added because we were late.

    The time PortAudio reports is 0 to 10.4 ms too late, in a pattern that wanders over seconds (measured), so the earliest of the last
    seconds is used. Its underflow flag never fires with WASAPI, but every dropout makes all later samples later by whole periods, so a
    report that is later than the pattern allows shows one.
    """

    LOOK_BACK = 50  # callbacks, 10 s
    PERIOD, SPREAD, MARGIN = 0.010, 0.0104, 0.0011  # s

    def __init__(self):
        self._recent: deque[float] = deque(maxlen=self.LOOK_BACK)
        self._given = 0
        self._last = float("inf")
        self.dropouts, self.lost = 0, 0.0  # how many, and s of silence in all

    def heard_at(self, frames: int, reported: float) -> float:
        """Clock time at which the first of the next `frames` samples is heard."""
        offset = reported - self._given / RATE
        if self._recent:
            late = min(offset, self._last) - min(self._recent)  # twice in a row, in case one report is odd
            if late > self.SPREAD + self.MARGIN:
                lost = int((late + self.PERIOD - self.SPREAD) / self.PERIOD) * self.PERIOD
                settled = min(self._recent) + lost
                self._recent.clear()
                self._recent.append(settled)
                self.dropouts += 1
                self.lost += lost
        self._last = offset
        self._recent.append(offset)
        at = min(self._recent) + self._given / RATE
        self._given += frames
        return at


class Position:
    """Decides which samples each output block gets. Holds no audio device, so it can be tested without one."""

    def __init__(self, timeline: Timeline, delay: float):
        self._timeline, self.delay = timeline, delay
        self._next: int | None = None  # next timeline position to play
        self._error: float | None = None  # s we are behind where we should be, smoothed
        self.starved = self.jumps = self.corrected = 0
        self.peak = 0.0

    def block(self, frames: int, heard_at: float) -> tuple[np.ndarray, int | None]:
        """Samples for the block whose first sample is heard at clock time `heard_at`, and its timeline position."""
        silence = np.zeros((frames, CHANNELS), np.float32)
        t = self._timeline
        if self._next is None:
            begin = t.clock_at(t.start)
            if begin is None or heard_at < begin + self.delay:
                return silence, None
            self._next = self._due(heard_at)
        error = heard_at - self.delay - t.clock_at(self._next)
        if abs(error) > LOST:
            self._next, self._error = self._due(heard_at), None
            self.jumps += 1
            error = 0.0
        self._error = error if self._error is None else self._error + 0.05 * (error - self._error)
        first = self._next
        try:
            x = t.read(first, frames + QUIET_STEP)
        except IndexError:  # capture is stuck; stay here, and catch up or jump afterwards
            self.starved += 1
            return silence, None
        step = self._correction(x)
        self._next = first + frames + step
        self._error -= step / RATE
        self.corrected += abs(step)
        x = x[:frames] if step == 0 or abs(step) > SLOW_STEP else self._stretch(x, frames, step)
        self.peak = max(self.peak, float(np.abs(x).max()))
        return x, first

    @property
    def lateness(self) -> float:
        """How late the sound really is, in seconds: the delay asked for plus the error not yet corrected."""
        return self.delay + (self._error or 0.0)

    def _due(self, heard_at: float) -> int:
        """Timeline position that belongs to a clock time."""
        t, p = self._timeline, self._timeline.end
        for _ in range(3):  # the clock of a position changes only slightly along the timeline
            p = max(t.start, p + round((heard_at - self.delay - t.clock_at(p)) * RATE))
        return p

    def _correction(self, x: np.ndarray) -> int:
        """Samples to leave out (positive) or repeat (negative) in this block."""
        behind = round(self._error * RATE)
        if abs(self._error) < GOOD:
            return 0
        if float(np.abs(x).max()) < SILENT:
            return max(-QUIET_STEP, min(QUIET_STEP, behind))
        if abs(self._error) > BAD:
            return max(-SLOW_STEP, min(SLOW_STEP, behind))
        return 0

    @staticmethod
    def _stretch(x: np.ndarray, frames: int, step: int) -> np.ndarray:
        at = np.arange(frames) * ((frames + step) / frames)
        i = at.astype(int)
        part = (at - i).astype(np.float32)[:, None]
        return x[i] * (1 - part) + x[i + 1] * part


class DelayedPlayer:
    """Also the playback clock of the subtitles. Follows the default output unless `device_name` is given."""

    def __init__(self, timeline: Timeline, delay: float, device_name: str | None = None):
        self.position = Position(timeline, delay)
        self._device_name = device_name
        self._heard: tuple[float, float] | None = None  # (clock time, source time) of the same sample
        self._audio: "pa.PyAudio | None" = None
        self._stream = None
        self._again = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="delayed-output", daemon=True)
        self._watcher = None if device_name else DeviceWatcher(self._devices_changed, interval=1.0)
        self._default: str | None = None
        self._clock = OutputClock()
        self.dropouts, self.lost = 0, 0.0  # times the output ran dry, and s of silence that added
        self.reopened = 0
        self.playing = False
        self.last_error: str | None = None

    def start(self) -> None:
        self._thread.start()
        if self._watcher:
            self._watcher.start()

    def stop(self) -> None:
        self._stop.set()
        self._again.set()
        if self._watcher:
            self._watcher.stop()
        self._thread.join()

    def now(self) -> float | None:
        heard = self._heard
        return None if heard is None else heard[1] + min(1.0, time.perf_counter() - heard[0])

    def _devices_changed(self, devices) -> None:
        default = next((d.id for d in devices if d.is_default), None)
        if default != self._default:
            self._default = default
            self._again.set()

    def _run(self) -> None:
        """Opens the output, and opens it again when it is lost or the default output changes."""
        try:
            while not self._stop.is_set():
                self._again.clear()
                try:
                    self._open()
                    self.playing, self.last_error = True, None
                    while not self._again.wait(0.5) and self._stream.is_active():
                        pass
                except (OSError, ValueError, StopIteration) as e:
                    if self.last_error is None:
                        log.warning("delayed output could not be opened: %s", str(e) or "there is none")
                    self.last_error = tr("No sound output is available") if isinstance(e, StopIteration) else str(e)
                    self._stop.wait(0.5)
                self.playing = False
                self._close()
                self.reopened += not self._stop.is_set()
        finally:
            self._close()

    def _open(self) -> None:
        self._audio = pa.PyAudio()  # a new one each time, because it lists the outputs only once
        api = self._audio.get_host_api_info_by_type(pa.paWASAPI)
        if self._device_name:
            devices = (self._audio.get_device_info_by_index(i) for i in range(self._audio.get_device_count()))
            device = next(d for d in devices if d["hostApi"] == api["index"] and d["maxOutputChannels"] and self._device_name in d["name"])
        else:
            if api["defaultOutputDevice"] < 0:
                raise StopIteration
            device = self._audio.get_device_info_by_index(api["defaultOutputDevice"])
        device = self._at_our_rate(device)
        self._clock = OutputClock()
        self._stream = self._audio.open(format=pa.paFloat32, channels=CHANNELS, rate=RATE, output=True, frames_per_buffer=BUFFER,
                                        output_device_index=device["index"], stream_callback=self._fill)

    def _at_our_rate(self, device: dict) -> dict:
        """The same output, reached in a way that accepts 48 kHz. WASAPI only takes the output's own rate; DirectSound converts."""
        a = self._audio
        try:
            a.is_format_supported(RATE, output_device=device["index"], output_channels=CHANNELS, output_format=pa.paFloat32)
            return device
        except ValueError:
            other = a.get_host_api_info_by_type(pa.paDirectSound)["index"]
            devices = (a.get_device_info_by_index(i) for i in range(a.get_device_count()))
            return next(d for d in devices if d["hostApi"] == other and d["maxOutputChannels"] and d["name"][:30] == device["name"][:30])

    def _close(self) -> None:
        stream, audio, self._stream, self._audio = self._stream, self._audio, None, None
        try:
            if stream:
                stream.close()
        except OSError as e:
            log.warning("closing the delayed output failed: %s", e)
        if audio:
            audio.terminate()

    def _fill(self, _data, frames, info, _status):
        """Runs on the audio thread. An exception here would end the stream without a word."""
        try:
            c, before, lost = self._clock, self._clock.dropouts, self._clock.lost
            heard_at, parts = c.heard_at(frames, info["output_buffer_dac_time"]), []
            self.dropouts += c.dropouts - before
            self.lost += c.lost - lost
            for at in range(0, frames, BLOCK):
                x, position = self.position.block(min(BLOCK, frames - at), heard_at + at / RATE)
                if position is not None:
                    self._heard = (heard_at + at / RATE, position / RATE)
                parts.append(x)
            return np.concatenate(parts).astype(np.float32, copy=False).tobytes(), pa.paContinue
        except Exception:
            log.exception("delayed output failed")
            return bytes(frames * CHANNELS * 4), pa.paAbort
