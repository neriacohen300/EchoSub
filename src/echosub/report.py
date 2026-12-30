"""What a problem report contains. Nothing is sent from here: the user reads it, changes it, and decides. Must not import Qt.

Left out on purpose: what was said, the names the user typed, the pairing code, which app is being listened to, and who the user is.
"""

import ctypes
import logging
import os
import platform
import re
import socket
import subprocess
import sys
from dataclasses import asdict, fields
from pathlib import Path

from . import __version__, catalog
from .config import Settings
from .far.identity import shown

log = logging.getLogger(__name__)

PAGE = "https://github.com/neriacohen300/EchoSub/issues/new"
LINES = 200  # of the log
PRIVATE = {"names", "pairing_code", "app", "screen", "output", "far_code", "far_address", "far_certificate"}  # settings of which only is said whether they are set
_CODE = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+[^\\/\"'<>|:*?\r\n]+|(?<![\w/])/home/[^/\"'<>|:*?\r\n]+", re.IGNORECASE)


def hide(text: str, settings: Settings) -> str:
    """Without what tells who the user is. Paths keep the part that says something about EchoSub."""
    text = _CODE.sub("[user folder]", text)
    code = settings.pairing_code
    for private, instead in (*((c, "[code]") for c in (settings.far_code, shown(settings.far_code), settings.far_certificate)), (settings.far_address, "[address]"),
                             *((os.environ.get(n), "[user]") for n in ("USERNAME", "USER", "LOGNAME")), (os.environ.get("COMPUTERNAME"), "[PC]"), (socket.gethostname(), "[PC]"), (code, "[code]"),
                             (f"{code[:4]}-{code[4:]}" if code else "", "[code]"), *((n, "[name]") for n in settings.names.split(", ")),
                             (settings.app, "[app]"), (settings.app.removesuffix(".exe"), "[app]")):
        if private and len(private) > 1:
            text = re.sub(rf"(?<!\w){re.escape(private)}(?!\w)", lambda _, i=instead: i, text, flags=re.IGNORECASE)
    return text


def _windows() -> str:
    if sys.platform != "win32":
        return platform.platform()
    build = sys.getwindowsversion().build
    return f"{11 if build >= 22000 else 10}, build {build}"  # Windows 11 calls itself 10


def _memory() -> str:
    if sys.platform != "win32":
        return f"{os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') / 2**30:.0f} GB"

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), *((n, ctypes.c_ulonglong) for n in "abcdefg")]

    status = Status(length=ctypes.sizeof(Status))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    return f"{status.a / 2**30:.0f} GB"


def _processor() -> str:
    if sys.platform != "win32":
        found = re.search(r"model name\s*: (.*)", Path("/proc/cpuinfo").read_text())
        return f"{found[1] if found else platform.machine()}, {os.cpu_count()} threads"
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            name = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    except OSError:
        name = platform.processor()
    return f"{name}, {os.cpu_count()} threads"


def _card() -> str:
    """The NVIDIA card with its memory and driver."""
    try:
        program, hidden = (Path(os.environ["SystemRoot"]) / "System32/nvidia-smi.exe", subprocess.CREATE_NO_WINDOW) if sys.platform == "win32" else ("nvidia-smi", 0)
        out = subprocess.run([program, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=5, creationflags=hidden)
        found = "; ".join(out.stdout.strip().splitlines()) if out.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        found = ""
    return (found or "none found") + ("" if catalog.has_graphics_card() else ", not usable by EchoSub")


def _settings(s: Settings) -> str:
    standard, out = asdict(Settings()), []
    for f in fields(Settings):
        value = getattr(s, f.name)
        if f.name in PRIVATE:
            out.append(f"{f.name}: {'set' if value else 'not set'}")
        elif value != standard[f.name]:
            out.append(f"{f.name}: {value}")
    return "\n".join(out)


def _log(folder: Path) -> str:
    try:
        lines = (folder / "echosub.log").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "no log"
    return "\n".join(lines[-LINES:])


def make(settings: Settings, models: Path, logs: Path, status: str = "", screens: str = "") -> str:
    """Takes up to some seconds, so do not call it from the thread of the windows."""
    try:
        here = ", ".join(sorted(p.name for p in models.iterdir() if p.is_dir() and p.name in catalog.WHAT)) or "none"
    except OSError:
        here = "none"
    facts = (("EchoSub", __version__), ("System", _windows()), ("Processor", _processor()), ("Memory", _memory()),
             ("NVIDIA card", _card()), ("Screens", screens), ("Models here", here), ("Status", status))
    text = "\n".join(f"{name}: {value}" for name, value in facts if value)
    return hide(f"{text}\n\nSettings that were changed\n{_settings(settings)}\n\nLatest messages of the log\n{_log(logs)}\n", settings)
