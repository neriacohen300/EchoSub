"""Windows the user can choose from, and the program each belongs to."""

import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass

from ..audio.app_volume import exe_name

user = ctypes.WinDLL("user32")
dwm = ctypes.WinDLL("dwmapi")
EACH = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user.EnumWindows.argtypes = [EACH, wintypes.LPARAM]
user.EnumChildWindows.argtypes = [wintypes.HWND, EACH, wintypes.LPARAM]
for name in ("IsWindowVisible", "GetWindowTextLengthW"):
    getattr(user, name).argtypes = [wintypes.HWND]
user.GetWindowTextW.argtypes = user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

TOOL_WINDOW, CLOAKED = 0x80, 14
STORE_APP_FRAME = "applicationframehost.exe"  # draws the frame of Store apps; the app itself is a child window


@dataclass(frozen=True)
class Window:
    handle: int
    title: str
    exe: str
    pid: int


def _pid(handle: int) -> int:
    pid = wintypes.DWORD()
    user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    return pid.value


def _text(function, handle: int) -> str:
    text = ctypes.create_unicode_buffer(512)
    function(handle, text, 512)
    return text.value


def refuses_copies(handle: int) -> bool:
    """Whether its program asked Windows to keep the picture out of copies. They are then black, or stand still. Copy-protected video (DRM)
    is another matter: it does not show here, only as a black picture."""
    kind = wintypes.DWORD()
    return bool(user.GetWindowDisplayAffinity(handle, ctypes.byref(kind)) and kind.value)


def list_windows() -> list[Window]:
    """Ordinary windows with a title, front to back. Leaves out our own, hidden ones and those on other desktops."""
    handles: list[int] = []
    user.EnumWindows(EACH(lambda h, _: handles.append(h) or True), 0)
    found = []
    for h in handles:
        cloaked = wintypes.DWORD()
        dwm.DwmGetWindowAttribute(h, CLOAKED, ctypes.byref(cloaked), 4)
        if not user.IsWindowVisible(h) or cloaked.value or user.GetWindowLongW(h, -20) & TOOL_WINDOW or not user.GetWindowTextLengthW(h):
            continue
        pid = _pid(h)
        if pid == os.getpid() or _text(user.GetClassNameW, h) == "Progman":
            continue
        exe = exe_name(pid)
        if exe == STORE_APP_FRAME:
            children: list[int] = []
            user.EnumChildWindows(h, EACH(lambda c, _: children.append(c) or True), 0)
            pid = next((p for p in map(_pid, children) if p != pid), pid)
            exe = exe_name(pid)
        if exe and exe != STORE_APP_FRAME:
            found.append(Window(h, _text(user.GetWindowTextW, h), exe, pid))
    return found
