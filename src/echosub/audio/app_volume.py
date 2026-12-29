"""Turns one app down in the Windows Volume Mixer while its sound is delayed, and always puts it back.

Windows remembers an app's level even after the app or the PC restarts. So the original levels are written to a file before anything is
changed, a separate guard process restores them if we crash, and whatever could not be restored stays in the file for later.

The guard runs this file on its own, so it may use the standard library only:  app_volume.py guard PID FILE
"""

import ctypes
import json
import logging
import os
import subprocess
import sys
import threading
import time
from ctypes import POINTER, byref, c_float, c_int, c_long, c_uint, c_void_p, c_wchar_p
from dataclasses import dataclass
from pathlib import Path

from ..texts import tr

log = logging.getLogger(__name__)

QUIET = 0.001  # -60 dB: inaudible, but still captured almost perfectly (spike S2)

ole = ctypes.WinDLL("ole32")
ole.CoTaskMemFree.argtypes = [c_void_p]
k32 = ctypes.WinDLL("kernel32")
k32.OpenProcess.restype = c_void_p
k32.WaitForSingleObject.argtypes = [c_void_p, c_uint]
k32.CloseHandle.argtypes = [c_void_p]
k32.QueryFullProcessImageNameW.argtypes = [c_void_p, c_uint, c_wchar_p, c_void_p]


@dataclass(frozen=True)
class MixerEntry:
    """One app on one output. `id` names app and output, and is what Windows remembers the level by."""

    id: str
    pid: int
    exe: str
    level: float
    playing: bool


def _guid(text):
    g = (ctypes.c_byte * 16)()
    ole.CLSIDFromString(c_wchar_p(text), g)
    return g


def _call(obj, slot, types, *args, ok=(0,)):
    table = ctypes.cast(ctypes.cast(obj, POINTER(c_void_p))[0], POINTER(c_void_p))
    hr = ctypes.WINFUNCTYPE(c_long, c_void_p, *types)(table[slot])(obj, *args)
    if hr not in ok:
        raise OSError(f"Windows audio call {slot} failed: {hr & 0xFFFFFFFF:#x}")


class _Objects:
    """Windows objects to be released together, whatever happens in between."""

    def __init__(self):
        self._all = []

    def new(self) -> c_void_p:
        self._all.append(c_void_p())
        return self._all[-1]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        for o in reversed(self._all):
            if o:
                _call(o, 2, [], ok=range(0, 1 << 31))


def exe_name(pid: int) -> str:
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    name, n = ctypes.create_unicode_buffer(1024), c_uint(1024)
    k32.QueryFullProcessImageNameW(h, 0, name, byref(n))
    k32.CloseHandle(h)
    return name.value.rsplit("\\", 1)[-1].lower()


def mixer(change=None) -> list[MixerEntry]:
    """All entries on all active outputs, as they were found. `change(entry)` may return a new level to set. Raises OSError."""
    ole.CoInitializeEx(None, 0)  # harmless if this thread already did it
    found = []
    with _Objects() as top:
        enum, devices, count = top.new(), top.new(), c_uint()
        hr = ole.CoCreateInstance(_guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), None, 23,
                                  _guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}"), byref(enum))
        if hr:
            raise OSError(f"Windows audio is not available: {hr & 0xFFFFFFFF:#x}")
        _call(enum, 3, [c_int, c_uint, c_void_p], 0, 1, byref(devices))
        _call(devices, 3, [c_void_p], byref(count))
        for i in range(count.value):
            with _Objects() as o:
                device, manager, entries, n = o.new(), o.new(), o.new(), c_int()
                _call(devices, 4, [c_uint, c_void_p], i, byref(device))
                _call(device, 3, [c_void_p, c_uint, c_void_p, c_void_p],
                      _guid("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}"), 23, None, byref(manager))
                _call(manager, 5, [c_void_p], byref(entries))
                _call(entries, 3, [c_void_p], byref(n))
                for j in range(n.value):
                    found.append(_entry(entries, j, change))
    return found


def _entry(entries, j, change) -> MixerEntry:
    with _Objects() as o:
        control, control2, volume = o.new(), o.new(), o.new()
        pid, name, level, state = c_uint(), c_void_p(), c_float(), c_int()
        _call(entries, 4, [c_int, c_void_p], j, byref(control))
        _call(control, 0, [c_void_p, c_void_p], _guid("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}"), byref(control2))
        _call(control, 0, [c_void_p, c_void_p], _guid("{87CE5498-68D6-44E5-9215-6DA47EF883D8}"), byref(volume))
        _call(control2, 14, [c_void_p], byref(pid), ok=(0, 0x0889000D))
        _call(control2, 12, [c_void_p], byref(name))
        identity = ctypes.wstring_at(name.value)
        ole.CoTaskMemFree(name)
        _call(control2, 3, [c_void_p], byref(state))
        _call(volume, 4, [c_void_p], byref(level))
        entry = MixerEntry(identity, pid.value, exe_name(pid.value), level.value, state.value == 1)
        new = change(entry) if change else None
        if new is not None:
            _call(volume, 3, [c_float, c_void_p], new, None)
        return entry


def apps_with_sound() -> dict[str, bool]:
    """Program file names of apps that have played something, and whether they are playing now. Leaves out Windows and ourselves."""
    found: dict[str, bool] = {}
    for e in mixer():
        if e.exe and e.pid != os.getpid():
            found[e.exe] = found.get(e.exe, False) or e.playing
    return found


def is_quiet(level: float) -> bool:
    return abs(level - QUIET) < 1e-5


def _write(marker: Path, levels: dict[str, float]) -> None:
    temporary = marker.with_suffix(".tmp")
    temporary.write_text(json.dumps(levels), encoding="utf-8")
    temporary.replace(marker)


def pending(marker: Path) -> dict[str, float]:
    """Original levels that still have to be restored."""
    try:
        return {str(k): min(1.0, max(0.0, float(v))) for k, v in json.loads(marker.read_text(encoding="utf-8")).items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError) as e:
        log.error("the file with original volumes is damaged: %s", e)
        return {}


def restore(marker: Path) -> dict[str, float]:
    """Put back every level that is still ours. Returns those whose app or output is not there now; they stay in the file."""
    left = pending(marker)
    if not left:
        return {}
    seen = set()

    def back(e: MixerEntry):
        if e.id in left:
            seen.add(e.id)
            return left[e.id] if is_quiet(e.level) else None  # someone chose another level meanwhile: keep theirs

    mixer(back)
    left = {k: v for k, v in left.items() if k not in seen}
    if left:
        _write(marker, left)
    else:
        marker.unlink(missing_ok=True)
    return left


class QuietedApp:
    """Keeps one app at 0.1% from `start` to `stop`. `keep` must be called regularly: apps get new entries, and users move sliders."""

    def __init__(self, marker: Path, is_app):
        self._marker = marker
        self._is_app = lambda e: e.pid != os.getpid() and is_app(e)  # never our own delayed sound
        self._levels: dict[str, float] = {}
        self._guard: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.original = 0.0  # the level the user had chosen for this app
        self.pid: int | None = None
        self.raised = 0

    def start(self) -> None:
        """Raises LookupError if the app is not in the mixer, ValueError if it is already nearly silent."""
        restore(self._marker)
        mine = [e for e in mixer() if self._is_app(e)]
        if not mine:
            raise LookupError(tr("the app has not played anything yet"))
        source = next((e for e in mine if e.playing), mine[0])
        if source.level < 0.05:
            raise ValueError(tr("the app is turned down in the Volume Mixer"))
        self.original, self.pid = source.level, source.pid
        self._levels = {**pending(self._marker), **{e.id: e.level for e in mine}}
        _write(self._marker, self._levels)  # file and guard exist before anything is changed
        self._guard = subprocess.Popen([sys.executable, __file__, "guard", str(os.getpid()), str(self._marker)],
                                       creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)
        self.keep()
        self.raised = 0

    def keep(self) -> None:
        def quiet(e: MixerEntry):
            if not self._is_app(e):
                return None
            if e.playing:
                self.pid = e.pid
            if is_quiet(e.level):
                return None
            if e.id not in self._levels:  # for example after the output changed
                self._levels[e.id] = e.level
                _write(self._marker, self._levels)
            self.raised += 1
            return QUIET

        with self._lock:
            mixer(quiet)

    def stop(self) -> bool:
        """True if every level is back."""
        with self._lock:
            left = None
            for _ in range(10):  # Windows can refuse while an output is being removed
                try:
                    left = restore(self._marker)
                    break
                except OSError as e:
                    log.warning("restoring the volume failed, trying again: %s", e)
                    time.sleep(0.3)
        if left is None:
            return False  # the guard goes on to try when this program ends
        if self._guard:
            self._guard.terminate()
            self._guard = None
        return not left


def _run_guard(pid: int, marker: Path) -> None:
    h = k32.OpenProcess(0x00100000, False, pid)
    if h:
        k32.WaitForSingleObject(h, 0xFFFFFFFF)
    for _ in range(20):
        try:
            restore(marker)
            return
        except OSError:
            time.sleep(0.5)


if __name__ == "__main__" and sys.argv[1] == "guard":
    _run_guard(int(sys.argv[2]), Path(sys.argv[3]))
