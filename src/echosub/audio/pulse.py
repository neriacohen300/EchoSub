"""Captures an output on Linux, through PulseAudio or PipeWire's stand-in for it.

Has the same names as the part of `capture_system_or_process_audio` that EchoSub uses on Windows, so `loopback` and `devices` need not know the
difference.
"""

import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from queue import Empty, Queue

import numpy as np

from . import held, libpulse
from .held import HELD

SAMPLE = 4  # bytes, float32
LATENCY = 0.020  # s
DEFAULT_EVERY = 1.0  # s between looks at which output is the default


class PartialReason(Enum):
    EOF = "eof"


@dataclass(frozen=True)
class Device:
    device_id: str
    name: str


@dataclass(frozen=True)
class OutputConverter:
    rate: int
    channels: int
    sample_format: str


class Block:
    def __init__(self, samples: np.ndarray):
        self._samples = samples

    def to_numpy(self) -> np.ndarray:
        return self._samples


@dataclass
class Outcome:
    blocks: list[Block] = field(default_factory=list)
    failure: str | None = None
    reason: PartialReason | None = None


def default_output_device_id() -> str:
    """Raises RuntimeError, as the library of Windows does."""
    try:
        return held.default_output()
    except OSError as e:
        raise RuntimeError(str(e)) from e


def output_devices() -> list[Device]:
    try:
        return [Device(s.name, s.description) for s in libpulse.service().sinks() if s.name != HELD]
    except OSError as e:
        raise RuntimeError(str(e)) from e


def default_output() -> str | None:
    return None


def device(device_id: str) -> str:
    return device_id


def process(pid: int, scope: str):
    """The app's sound is on the hidden output by then."""
    return HELD


class capture:
    """`target`: the name of an output, or None for the default one. If the default changes, the stream ends and the caller opens it again."""

    def __init__(self, target: str | None, output_converter: OutputConverter, silence_on_idle: bool, allow_reroute: bool):
        self._target, self._format = target, output_converter
        self._frame = SAMPLE * output_converter.channels
        self._arrived: Queue[bytes] = Queue()  # an empty one is the end
        self._rest = b""
        self._recorder: libpulse.Recorder | None = None
        self._left = threading.Event()

    def __enter__(self):
        output = self._target or default_output_device_id()
        try:
            if output not in [s.name for s in libpulse.service().sinks()]:  # PipeWire would record something else
                raise OSError("the output is not there")
            self._recorder = libpulse.Recorder(f"{output}.monitor", self._format.rate, self._format.channels, LATENCY, self._arrived.put)
        except OSError as e:
            raise RuntimeError(str(e)) from e
        if self._target is None:
            threading.Thread(target=self._watch, args=(output,), name="audio-default", daemon=True).start()
        return self

    def __exit__(self, *_):
        self._left.set()
        self._recorder.close()

    def _watch(self, output: str) -> None:
        while not self._left.wait(DEFAULT_EVERY):
            try:
                if default_output_device_id() != output:
                    return self._arrived.put(b"")
            except RuntimeError:  # the sound service restarts; the stream ends by itself then
                pass

    def read(self, frames: int, timeout_ms: int) -> Outcome:
        """What has arrived, at least `frames` unless the time is over."""
        until, parts, size = time.monotonic() + timeout_ms / 1000, [self._rest], len(self._rest)
        ended = False
        while size < frames * self._frame or not self._arrived.empty():
            try:
                data = self._arrived.get(timeout=max(0.0, until - time.monotonic()))
            except Empty:
                break
            if not data:
                ended = True
                break
            parts.append(data)
            size += len(data)
        whole = b"".join(parts)
        used = len(whole) // self._frame * self._frame
        self._rest = whole[used:]
        blocks = [Block(np.frombuffer(whole[:used], "<f4").reshape(-1, self._format.channels))] if used else []
        return Outcome(blocks, reason=PartialReason.EOF if ended else None)
