"""Takes one app's sound off the real output on Linux while it is delayed, and always puts it back.

A hidden output (a null sink) is made, and the app's streams are moved to it. EchoSub records there and plays the sound later on the real output.
So no volume has to be changed. If we crash, a separate guard moves the streams back and removes the hidden output; whatever is left stays in a
file for the next start.

The guard runs this file on its own, so it may use the standard library and `libpulse.py` only:  held.py guard PID FILE
"""

import json
import logging
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

try:
    from . import libpulse
except ImportError:  # the guard
    import libpulse

log = logging.getLogger(__name__)

HELD = "echosub_held"  # name of the hidden output


@dataclass(frozen=True)
class MixerEntry:
    """One stream of an app. `exe` is the name of its program."""

    id: str
    pid: int
    exe: str
    level: float
    playing: bool
    output: str


def mixer() -> list[MixerEntry]:
    """Raises OSError."""
    pulse = libpulse.service()
    outputs = {s.index: s.name for s in pulse.sinks()}
    return [MixerEntry(str(s.index), s.pid, s.program, 0.0 if s.mute else s.level, not s.corked, outputs.get(s.sink, "")) for s in pulse.streams()]


def _move(stream: str, output: str) -> None:
    pulse = libpulse.service()
    outputs = {s.name: s.index for s in pulse.sinks()}
    if output not in outputs:
        raise OSError(f"there is no output {output}")
    pulse.move(int(stream), outputs[output])


def default_output() -> str:
    """Never the hidden one, which becomes the default if the sound service was started anew and the real outputs came back later. Raises OSError."""
    pulse = libpulse.service()
    chosen, outputs = pulse.default_sink(), [s.name for s in pulse.sinks() if s.name != HELD]
    return chosen if chosen in outputs or not outputs else outputs[0]


def apps_with_sound() -> dict[str, bool]:
    """Program names of apps with a stream, and whether they are playing now. Leaves out ourselves."""
    found: dict[str, bool] = {}
    for e in mixer():
        if e.exe and e.pid != os.getpid():
            found[e.exe] = found.get(e.exe, False) or e.playing
    return found


def _write(marker: Path, homes: dict[str, str]) -> None:
    temporary = marker.with_suffix(".tmp")
    temporary.write_text(json.dumps(homes), encoding="utf-8")
    temporary.replace(marker)


def pending(marker: Path) -> dict[str, str]:
    """Streams that were moved, and the outputs they came from. Empty for the default one, which may be another when they go back."""
    try:
        saved = json.loads(marker.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in saved.items()}
    except (OSError, ValueError, AttributeError):
        return {}


def restore(marker: Path) -> dict[str, str]:
    """Moves everything back and removes the hidden output. Does nothing without a file. Returns what is left to do. Raises OSError."""
    if not marker.exists():
        return {}
    pulse = libpulse.service()
    homes, outputs = pending(marker), {s.name for s in pulse.sinks()}
    if HELD in outputs:
        for e in mixer():
            if e.output == HELD:
                home = homes.get(e.id)
                try:
                    _move(e.id, home if home in outputs else default_output())
                except OSError as problem:  # it may have ended just now; the rest moves when the output goes
                    log.warning("a stream could not be moved back: %s", problem)
        for number, words in pulse.modules():
            if f"sink_name={HELD}" in words:
                pulse.unload(number)
    marker.unlink(missing_ok=True)
    return {}


class HeldApp:
    """Keeps one app's streams on the hidden output from `start` to `stop`. `keep` must be called regularly, because apps open new streams."""

    def __init__(self, marker: Path, is_app):
        self._marker = marker
        self._is_app = lambda e: e.pid != os.getpid() and is_app(e)  # never our own delayed sound
        self._homes: dict[str, str] = {}
        self._guard: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.original = 1.0  # streams keep their own volume when they are moved
        self.pid: int | None = None

    def start(self) -> None:
        """Raises LookupError if the app has no stream."""
        restore(self._marker)
        mine = [e for e in mixer() if self._is_app(e)]
        if not mine:
            raise LookupError("the app has not played anything yet")
        self.pid = next((e for e in mine if e.playing), mine[0]).pid
        _write(self._marker, {})  # file and guard exist before anything is changed
        self._guard = subprocess.Popen([sys.executable, __file__, "guard", str(os.getpid()), str(self._marker)], start_new_session=True)
        self.keep()

    def keep(self) -> None:
        with self._lock:
            pulse = libpulse.service()
            if HELD not in {s.name for s in pulse.sinks()}:  # at the start, or the sound service was started anew and forgot it; streams have new numbers then
                self._homes = {}
                pulse.load("module-null-sink", f"sink_name={HELD} rate=48000 channels=2 sink_properties=device.description=EchoSub")
            away = [e for e in mixer() if self._is_app(e) and e.output != HELD]
            if away:
                usual = default_output()
                self._homes |= {e.id: "" if e.output == usual else e.output for e in away}
                _write(self._marker, self._homes)
            for e in away:
                self.pid = e.pid
                try:
                    _move(e.id, HELD)
                except OSError as problem:  # some streams end within a moment
                    log.warning("a stream could not be held: %s", problem)

    def stop(self) -> bool:
        """True if everything is back."""
        with self._lock:
            done = False
            for _ in range(10):
                try:
                    done = not restore(self._marker)
                    break
                except OSError as e:
                    log.warning("giving the sound back failed, trying again: %s", e)
                    time.sleep(0.3)
        if done and self._guard:
            self._guard.terminate()
            self._guard.wait()
            self._guard = None
        return done


def unchanged(_original: float, sink):
    """In the place of the Amplifier of Windows: a held app was never turned down."""
    return sink


def _run_guard(pid: int, marker: Path) -> None:
    parent = os.getppid()
    while parent == pid and os.getppid() == pid:
        time.sleep(0.2)
    for _ in range(20):
        try:
            restore(marker)
            return
        except OSError:
            time.sleep(0.5)


if __name__ == "__main__" and sys.argv[1] == "guard":
    _run_guard(int(sys.argv[2]), Path(sys.argv[3]))
