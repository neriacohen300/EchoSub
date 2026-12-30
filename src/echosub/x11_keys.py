"""Shortcut keys on Linux (X11), with the names and the class of `hotkeys`. Must not import Qt.

X gives such a key to one program only. Under Wayland no program may ask for keys at all; there the desktop's own settings can call
`EchoSub --press start` (see `calls`).
"""

import logging
import os
import queue
import select
import threading
from collections.abc import Callable
from ctypes import POINTER, Structure, Union, byref, c_int, c_long, c_uint, c_ulong, c_void_p

from .hotkeys import KEYS, MODIFIERS, parse
from .modes import x11
from .modes.x11 import x

log = logging.getLogger(__name__)

STATES = {MODIFIERS["Shift"]: 1, MODIFIERS["Ctrl"]: 4, MODIFIERS["Alt"]: 8}  # what X calls them
LOCKS = (0, 2, 16, 18)  # with and without Caps Lock and Num Lock, which must not matter
PRESS, RELEASE = 2, 3
_SYMBOLS = {"Space": 0x20, "Page Up": 0xFF55, "Page Down": 0xFF56, "End": 0xFF57, "Home": 0xFF50, "Left": 0xFF51, "Up": 0xFF52, "Right": 0xFF53, "Down": 0xFF54, "Insert": 0xFF63,
            **{f"F{n}": 0xFFBD + n for n in range(1, 25)}}
SYMBOLS = {code: _SYMBOLS.get(name) or ord(name.lower()) for name, code in KEYS.items()}  # code as in `hotkeys`: X's name of the key


class KeyEvent(Structure):
    _fields_ = [("type", c_int), ("serial", c_ulong), ("sent", c_int), ("display", c_void_p), ("window", c_ulong), ("root", c_ulong), ("child", c_ulong), ("time", c_ulong),
                ("x", c_int), ("y", c_int), ("x_root", c_int), ("y_root", c_int), ("state", c_uint), ("keycode", c_uint), ("same_screen", c_int)]


class Event(Union):
    _fields_ = [("type", c_int), ("key", KeyEvent), ("room", c_long * 24)]


for name, answer, *takes in (("XKeysymToKeycode", c_uint, c_void_p, c_ulong), ("XGrabKey", c_int, c_void_p, c_int, c_uint, c_ulong, c_int, c_int, c_int),
                             ("XUngrabKey", c_int, c_void_p, c_int, c_uint, c_ulong), ("XNextEvent", c_int, c_void_p, POINTER(Event)), ("XPending", c_int, c_void_p),
                             ("XConnectionNumber", c_int, c_void_p), ("XCloseDisplay", c_int, c_void_p), ("XkbSetDetectableAutoRepeat", c_int, c_void_p, c_int, POINTER(c_int)),
                             ("XkbKeycodeToKeysym", c_ulong, c_void_p, c_uint, c_int, c_int)):
    f = getattr(x, name)
    f.restype, f.argtypes = answer, takes


def code_of(keysym: int, keycode: int) -> int:
    """The code of `hotkeys.KEYS` for a key that was pressed in a window; 0 if it has none. With a Hebrew keyboard the letter's Latin key counts."""
    codes = {symbol: code for code, symbol in SYMBOLS.items()}
    if (found := codes.get(_lower(keysym))) is not None:
        return found
    try:
        d = x11.connect()
    except OSError:
        return 0
    try:
        return next((codes[s] for group in range(4) if (s := _lower(x.XkbKeycodeToKeysym(d, keycode, group, 0))) in codes), 0)
    finally:
        x.XCloseDisplay(d)


def _lower(keysym: int) -> int:
    return keysym + 32 if 0x41 <= keysym <= 0x5A else keysym


class Hotkeys:
    """`pressed(name)` is called from this object's own thread. Raises OSError without an X11 display."""

    def __init__(self, pressed: Callable[[str], None]):
        self._pressed, self._d = pressed, x11.connect()
        self._root = x.XDefaultRootWindow(self._d)
        x.XkbSetDetectableAutoRepeat(self._d, 1, None)  # a key that is held sends presses, but no releases in between
        self._orders: queue.SimpleQueue = queue.SimpleQueue()
        self._wake, self._woken = os.pipe()[::-1]
        self._names: dict[tuple[int, int], str] = {}  # by X's key and modifiers
        self._held: set[int] = set()
        self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
        self._thread.start()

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
        os.write(self._wake, b"!")
        try:
            return answer.get(timeout=5)
        except queue.Empty:
            log.error("the shortcut keys did not answer")
            return set(keys or ())

    def _run(self) -> None:
        event, wire = Event(), x.XConnectionNumber(self._d)
        while True:
            while x.XPending(self._d):
                x.XNextEvent(self._d, byref(event))
                self._happened(event)
            ready, _, _ = select.select([wire, self._woken], [], [])
            if self._woken in ready:
                os.read(self._woken, 1)
                keys, answer = self._orders.get()
                answer.put(self._register(keys or {}))
                if keys is None:
                    x.XCloseDisplay(self._d)
                    return

    def _happened(self, event: Event) -> None:
        key = event.key
        if event.type == RELEASE:
            self._held.discard(key.keycode)
        elif event.type == PRESS and key.keycode not in self._held:
            self._held.add(key.keycode)
            if name := self._names.get((key.keycode, key.state & 13)):
                try:
                    self._pressed(name)
                except Exception:
                    log.exception("a shortcut key failed")

    def _register(self, keys: dict[str, str]) -> set[str]:
        for code, state in self._names:
            for lock in LOCKS:
                x.XUngrabKey(self._d, code, state | lock, self._root)
        self._names, taken = {}, set()
        self._held.clear()
        for name, text in keys.items():
            if not (found := parse(text)):
                continue
            code = x.XKeysymToKeycode(self._d, SYMBOLS[found[1]])
            state = sum(s for m, s in STATES.items() if found[0] & m)
            console = 0xFFBE <= SYMBOLS[found[1]] <= 0xFFC9 and state & STATES[MODIFIERS["Ctrl"]] and state & STATES[MODIFIERS["Alt"]]  # Ctrl+Alt+F1 to F12
            refused = not code or bool(console) or (code, state) in self._names  # X takes the keys that change the console for itself, and says nothing
            if not refused:
                x.XSync(self._d, 0)
                x11.errors_of(self._d).clear()
                for lock in LOCKS:
                    x.XGrabKey(self._d, code, state | lock, self._root, 0, 1, 1)
                x.XSync(self._d, 0)
                if refused := bool(x11.errors_of(self._d)):
                    for lock in LOCKS:
                        x.XUngrabKey(self._d, code, state | lock, self._root)
            if refused:
                log.warning("the shortcut key for %s is not available", name)
                taken.add(name)
            else:
                self._names[code, state] = name
        x.XSync(self._d, 0)
        return taken
