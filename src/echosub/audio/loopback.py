"""Captures what an output device, or one app, is playing."""

import logging
import sys
import threading
import time
from collections.abc import Callable
from enum import Enum

import numpy as np

if sys.platform == "win32":
    import capture_system_or_process_audio as cspa
else:
    from . import pulse as cspa

from .source import CHANNELS, RATE, AudioBlock, Sink

log = logging.getLogger(__name__)

NOTHING = np.zeros((0, CHANNELS), np.float32)
READ_FRAMES, READ_TIMEOUT_MS = 480, 50
RETRY_FIRST, RETRY_LONGEST = 0.25, 5.0  # s
STORED = 0.040  # s of audio the library keeps for us; if we return later than this, older audio is lost (spike S6)


class State(Enum):
    STOPPED = "stopped"
    CAPTURING = "capturing"
    RECONNECTING = "reconnecting"


class LoopbackSource:
    """AudioSource for the default output (followed when the user changes it), one fixed output, or one app.

    If the device disappears, it keeps trying to reopen it and the timeline continues with silence.
    """

    def __init__(self, device_id: str | None = None, pid: int | Callable[[], int | None] | None = None):
        """`pid` may be a function, asked again on every reconnect, because an app can continue in a new process."""
        if device_id and pid:
            raise ValueError("choose a device or an app, not both")
        self._device_id, self._pid = device_id, pid
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.state = State.STOPPED
        self.last_error: str | None = None
        self.reconnects = 0
        self.stalls = 0  # times the reader was held up long enough to lose audio

    def start(self, sink: Sink) -> None:
        if self._thread:
            raise RuntimeError("already started")
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(sink,), name="audio-capture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join()
            self._thread = None

    def _open(self):
        if self._pid:
            pid = self._pid() if callable(self._pid) else self._pid
            if not pid:
                raise RuntimeError("the app is not running")
            target = cspa.process(pid, scope="tree")
        elif self._device_id:
            target = cspa.device(self._device_id)
        else:
            target = cspa.default_output()
        # The converter gives every device the same format. Silence is filled by the timeline: the library's own filling
        # loses about 30 ms per pause (spike S2).
        converter = cspa.OutputConverter(rate=RATE, channels=CHANNELS, sample_format="f32")
        follow_default = not self._pid and not self._device_id
        return cspa.capture(target, output_converter=converter, silence_on_idle=False, allow_reroute=follow_default)

    def _run(self, sink: Sink) -> None:
        wait = RETRY_FIRST
        try:
            while not self._stop.is_set():
                stream = None
                try:
                    stream = self._open()
                    stream.__enter__()
                except (RuntimeError, OSError, ValueError) as e:
                    stream = None
                    self._lost(e)
                if stream is not None:
                    self.state = State.CAPTURING
                    try:
                        if self._deliver(stream, sink):
                            wait = RETRY_FIRST
                    finally:
                        try:
                            stream.__exit__(None, None, None)
                        except (RuntimeError, OSError) as e:
                            log.warning("closing capture failed: %s", e)
                self._wait(wait, sink)
                wait = min(wait * 2, RETRY_LONGEST)
        finally:
            self.state = State.STOPPED

    def _deliver(self, stream, sink: Sink) -> bool:
        """Pass blocks on until stopped or the stream fails. True if any audio arrived."""
        any_audio = False
        returned = time.perf_counter()
        while not self._stop.is_set():
            if time.perf_counter() - returned > STORED:
                self.stalls += 1
            try:
                outcome = stream.read(frames=READ_FRAMES, timeout_ms=READ_TIMEOUT_MS)
                arrived = returned = time.perf_counter()
                parts = [np.array(b.to_numpy(), np.float32) for b in outcome.blocks]
            except (RuntimeError, OSError) as e:
                self._lost(e)
                return any_audio
            if parts:
                any_audio = True
                sink(AudioBlock(parts[0] if len(parts) == 1 else np.concatenate(parts), arrived))
            else:
                sink(AudioBlock(NOTHING, arrived))
            if outcome.failure or outcome.reason is cspa.PartialReason.EOF:
                self._lost(outcome.failure or "stream ended")
                return any_audio
        return any_audio

    def _lost(self, reason) -> None:
        self.state = State.RECONNECTING
        self.reconnects += 1
        if str(reason) != self.last_error:  # the same error on every retry is logged once
            log.warning("capture lost: %s", reason)
        self.last_error = str(reason)

    def _wait(self, seconds: float, sink: Sink) -> None:
        until = time.perf_counter() + seconds
        while time.perf_counter() < until and not self._stop.wait(0.05):
            sink(AudioBlock(NOTHING, time.perf_counter()))
