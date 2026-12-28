"""Keys that work while another program is in front. Must not import Qt.

Windows gives such a key to one program only, and to the first one that asks. It sends the presses to the thread that asked, so there is one for it.
"""

import ctypes
import logging
import queue
import threading
from collections.abc import Callable
from ctypes import wintypes

log = logging.getLogger(__name__)

MODIFIERS = {"Ctrl": 2, "Alt": 1, "Shift": 4}  # in the order in which they are written
NAMED = {"Space": 0x20, "Page Up": 0x21, "Page Down": 0x22, "End": 0x23, "Home": 0x24, "Left": 0x25, "Up": 0x26, "Right": 0x27, "Down": 0x28, "Insert": 0x2D}
KEYS = {**{f"F{n}": 0x6F + n for n in range(1, 25)}, **{chr(c): c for c in (*range(0x30, 0x3A), *range(0x41, 0x5B))}, **NAMED}
NO_REPEAT = 0x4000
WM_HOTKEY, WM_APP = 0x0312, 0x8000


def parse(text: str) -> tuple[int, int] | None:
    """Modifiers and key code of keys written such as "Ctrl+Shift+F9". None if they are not such keys, or would get in the way of typing."""
    *held, key = text.split("+")
    if key not in KEYS or len(set(held)) != len(held) or not set(held) <= set(MODIFIERS) or not {"Ctrl", "Alt"} & set(held):
        return None
    if KEYS[key] < KEYS["F1"] and len(held) < 2 or text == "Alt+F4":  # Ctrl+C or closing a window would stop working everywhere
        return None
    return sum(MODIFIERS[m] for m in held), KEYS[key]


def written(ctrl: bool, alt: bool, shift: bool, code: int) -> str:
    """The other way round. Empty if they cannot be used."""
    key = next((name for name, c in KEYS.items() if c == code), "")
    text = "+".join([name for name, held in zip(MODIFIERS, (ctrl, alt, shift)) if held] + [key])
    return text if parse(text) else ""


class Hotkeys:
    """`pressed(name)` is called from this object's own thread."""

    def __init__(self, pressed: Callable[[str], None]):
        self._pressed = pressed
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._orders: queue.SimpleQueue = queue.SimpleQueue()
        self._names: dict[int, str] = {}
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(5)

    def use(self, keys: dict[str, str]) -> set[str]:
        """Replaces all keys, by name; an empty text is no key. Returns the names whose keys another program, or another name here, has already."""
        return self._order(keys) or set()

    def stop(self) -> None:
        if self._thread.is_alive():
            self._order(None)
            self._thread.join(5)

    def _order(self, keys: dict[str, str] | None) -> set[str] | None:
        answer: queue.SimpleQueue = queue.SimpleQueue()
        self._orders.put((keys, answer))
        self._user32.PostThreadMessageW(self._thread.native_id, WM_APP, 0, 0)
        try:
            return answer.get(timeout=5)
        except queue.Empty:
            log.error("the shortcut keys did not answer")
            return set(keys or ())

    def _run(self) -> None:
        message = wintypes.MSG()
        self._user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # gives this thread its queue, without which messages would be lost
        self._ready.set()
        while self._user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == WM_HOTKEY and (name := self._names.get(message.wParam)):
                try:
                    self._pressed(name)
                except Exception:
                    log.exception("a shortcut key failed")
            elif message.message == WM_APP:
                keys, answer = self._orders.get()
                answer.put(self._register(keys or {}))
                if keys is None:
                    return

    def _register(self, keys: dict[str, str]) -> set[str]:
        for i in self._names:
            self._user32.UnregisterHotKey(None, i)
        self._names, taken = {}, set()
        for i, (name, text) in enumerate(keys.items(), 1):
            if not (found := parse(text)):
                continue
            if self._user32.RegisterHotKey(None, i, found[0] | NO_REPEAT, found[1]):
                self._names[i] = name
            else:
                log.warning("the shortcut key for %s is not available: error %d", name, ctypes.get_last_error())
                taken.add(name)
        return taken
