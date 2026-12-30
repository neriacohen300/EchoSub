"""Plays the timeline a fixed time late on Linux, through PulseAudio's own small library (also there with PipeWire)."""

import ctypes
import ctypes.util
import logging
import threading
import time

import numpy as np

from .devices import list_outputs
from .held import HELD
from .playback import BLOCK, DelayedPlayer
from .source import CHANNELS, RATE

log = logging.getLogger(__name__)

PLAYBACK, FLOAT32LE = 1, 5
FRAME = CHANNELS * 4
AHEAD = 0.100  # s of sound that the output holds; enough to survive being held up for a moment


class Format(ctypes.Structure):
    _fields_ = [("format", ctypes.c_int), ("rate", ctypes.c_uint32), ("channels", ctypes.c_uint8)]


class Buffering(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint32) for n in ("maxlength", "tlength", "prebuf", "minreq", "fragsize")]


class Output:
    """One stream to an output. Raises OSError."""

    def __init__(self, name: str):
        self._pulse = ctypes.CDLL(ctypes.util.find_library("pulse-simple") or "libpulse-simple.so.0")
        self._pulse.pa_simple_new.restype = ctypes.c_void_p
        self._pulse.pa_simple_get_latency.restype = ctypes.c_uint64
        nothing, problem = 0xFFFFFFFF, ctypes.c_int()
        size = Buffering(nothing, int(AHEAD * RATE) * FRAME, nothing, nothing, nothing)
        self._stream = self._pulse.pa_simple_new(None, b"EchoSub", PLAYBACK, name.encode(), b"Delayed sound", ctypes.byref(Format(FLOAT32LE, RATE, CHANNELS)), None,
                                                 ctypes.byref(size), ctypes.byref(problem))
        if not self._stream:
            raise OSError(f"the output could not be opened: {problem.value}")

    def _call(self, name: str, *more) -> int:
        problem = ctypes.c_int()
        answer = getattr(self._pulse, name)(ctypes.c_void_p(self._stream), *more, ctypes.byref(problem))
        if problem.value:
            raise OSError(f"{name}: {problem.value}")
        return answer

    def latency(self) -> float:
        """Seconds until a sample that is written now is heard."""
        return self._call("pa_simple_get_latency") / 1e6

    def write(self, data: bytes) -> None:
        """Waits until there is room."""
        self._call("pa_simple_write", data, ctypes.c_size_t(len(data)))

    def close(self) -> None:
        self._pulse.pa_simple_free(ctypes.c_void_p(self._stream))


class PulsePlayer(DelayedPlayer):
    def _open(self) -> None:
        name = self._device_name or next(d.id for d in list_outputs() if d.is_default and d.id != HELD)
        self._stream = Writer(Output(name), self._write_one)

    def _write_one(self, output: Output) -> None:
        heard_at = time.perf_counter() + output.latency()
        x, position = self.position.block(BLOCK, heard_at)
        if position is not None:
            self._heard = (heard_at, position / RATE)
        output.write(x.astype(np.float32, copy=False).tobytes())

    def _close(self) -> None:
        stream, self._stream = self._stream, None
        if stream:
            stream.close()


class Writer:
    """Fills an output from its own thread, with the same questions as a stream on Windows."""

    def __init__(self, output: Output, write_one):
        self._output, self._write_one, self._stop = output, write_one, threading.Event()
        self._thread = threading.Thread(target=self._run, name="delayed-writer", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                self._write_one(self._output)
        except OSError as e:
            log.warning("the delayed output was lost: %s", e)
        except Exception:
            log.exception("delayed output failed")
        finally:
            self._output.close()

    def is_active(self) -> bool:
        return self._thread.is_alive()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(2)
