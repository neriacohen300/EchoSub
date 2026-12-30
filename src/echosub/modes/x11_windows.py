"""Windows the user can choose from on Linux (X11), and the program each belongs to."""

import os
from dataclasses import dataclass

from . import x11


@dataclass(frozen=True)
class Window:
    handle: int
    title: str
    exe: str
    pid: int


_display = None


def list_windows() -> list[Window]:
    """Ordinary windows with a title, front to back. Leaves out our own."""
    global _display
    _display = _display or x11.connect()
    d, found = _display, []
    x11.x.XSync(d, 0)
    for w in reversed(x11.read_property(d, x11.x.XDefaultRootWindow(d), "_NET_CLIENT_LIST_STACKING") or []):
        kind = x11.read_property(d, w, "_NET_WM_WINDOW_TYPE")
        if kind and x11.x.XInternAtom(d, b"_NET_WM_WINDOW_TYPE_NORMAL", 0) not in kind:
            continue
        title = (x11.read_property(d, w, "_NET_WM_NAME") or x11.read_property(d, w, "WM_NAME") or b"")
        pid = (x11.read_property(d, w, "_NET_WM_PID") or [0])[0]
        if title and pid and pid != os.getpid() and (exe := x11.program_of(pid)):
            found.append(Window(w, bytes(title).decode("utf-8", "replace"), exe, pid))
    return found


def refuses_copies(_handle: int) -> bool:
    return False
