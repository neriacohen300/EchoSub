"""The few calls to the X window system that EchoSub needs on Linux. No other packages: the libraries come with every X11 desktop."""

import ctypes
import os
from ctypes import POINTER, Structure, byref, c_char, c_char_p, c_int, c_long, c_uint, c_ulong, c_void_p


class Attributes(Structure):
    _fields_ = [(n, c_int) for n in ("x", "y", "width", "height", "border", "depth")] + [("visual", c_void_p), ("root", c_ulong), ("kind", c_int), ("bit_gravity", c_int),
                ("win_gravity", c_int), ("backing_store", c_int), ("planes", c_ulong), ("pixel", c_ulong), ("save_under", c_int), ("colormap", c_ulong), ("installed", c_int),
                ("map_state", c_int), ("all_events", c_long), ("events", c_long), ("not_passed", c_long), ("override", c_int), ("screen", c_void_p)]


class SetAttributes(Structure):
    _fields_ = [("pixmap", c_ulong), ("pixel", c_ulong), ("border_pixmap", c_ulong), ("border_pixel", c_ulong), ("bit_gravity", c_int), ("win_gravity", c_int), ("backing", c_int),
                ("planes", c_ulong), ("backing_pixel", c_ulong), ("save_under", c_int), ("events", c_long), ("not_passed", c_long), ("override", c_int), ("colormap", c_ulong), ("cursor", c_ulong)]


class Changes(Structure):
    _fields_ = [(n, c_int) for n in ("x", "y", "width", "height", "border")] + [("sibling", c_ulong), ("mode", c_int)]


class Image(Structure):  # the beginning of XImage
    _fields_ = [("width", c_int), ("height", c_int), ("xoffset", c_int), ("format", c_int), ("data", c_void_p), ("byte_order", c_int), ("unit", c_int), ("bit_order", c_int), ("pad", c_int),
                ("depth", c_int), ("bytes_per_line", c_int), ("bits_per_pixel", c_int)]


class Shared(Structure):
    _fields_ = [("segment", c_ulong), ("id", c_int), ("address", c_void_p), ("read_only", c_int)]


class ErrorEvent(Structure):
    _fields_ = [("type", c_int), ("display", c_void_p), ("resource", c_ulong), ("serial", c_ulong), ("code", ctypes.c_ubyte), ("request", ctypes.c_ubyte), ("minor", ctypes.c_ubyte)]


class ClientMessage(Structure):
    _fields_ = [("type", c_int), ("serial", c_ulong), ("sent", c_int), ("display", c_void_p), ("window", c_ulong), ("message", c_ulong), ("format", c_int), ("data", c_long * 5),
                ("space", c_long * 12)]  # X always reads as much as its largest event


x, composite, ext, fixes = (ctypes.CDLL(n) for n in ("libX11.so.6", "libXcomposite.so.1", "libXext.so.6", "libXfixes.so.3"))
libc = ctypes.CDLL(None, use_errno=True)
HANDLER = ctypes.CFUNCTYPE(c_int, c_void_p, POINTER(ErrorEvent))
for library, name, answer, *takes in (
        (x, "XOpenDisplay", c_void_p, c_char_p), (x, "XCloseDisplay", c_int, c_void_p), (x, "XGetSelectionOwner", c_ulong, c_void_p, c_ulong), (x, "XDefaultRootWindow", c_ulong, c_void_p), (x, "XInternAtom", c_ulong, c_void_p, c_char_p, c_int),
        (x, "XGetWindowAttributes", c_int, c_void_p, c_ulong, POINTER(Attributes)), (x, "XSync", c_int, c_void_p, c_int), (x, "XFlush", c_int, c_void_p), (x, "XFree", c_int, c_void_p),
        (x, "XGetWindowProperty", c_int, c_void_p, c_ulong, c_ulong, c_long, c_long, c_int, c_ulong, POINTER(c_ulong), POINTER(c_int), POINTER(c_ulong), POINTER(c_ulong), POINTER(c_void_p)),
        (x, "XTranslateCoordinates", c_int, c_void_p, c_ulong, c_ulong, c_int, c_int, POINTER(c_int), POINTER(c_int), POINTER(c_ulong)),
        (x, "XQueryTree", c_int, c_void_p, c_ulong, POINTER(c_ulong), POINTER(c_ulong), POINTER(POINTER(c_ulong)), POINTER(c_uint)),
        (x, "XCreateWindow", c_ulong, c_void_p, c_ulong, c_int, c_int, c_uint, c_uint, c_uint, c_int, c_uint, c_void_p, c_ulong, POINTER(SetAttributes)),
        (x, "XConfigureWindow", c_int, c_void_p, c_ulong, c_uint, POINTER(Changes)), (x, "XMapWindow", c_int, c_void_p, c_ulong), (x, "XUnmapWindow", c_int, c_void_p, c_ulong),
        (x, "XSendEvent", c_int, c_void_p, c_ulong, c_int, c_long, POINTER(ClientMessage)),
        (x, "XChangeProperty", c_int, c_void_p, c_ulong, c_ulong, c_ulong, c_int, c_int, c_void_p, c_int),
        (x, "XDestroyWindow", c_int, c_void_p, c_ulong), (x, "XCreateGC", c_void_p, c_void_p, c_ulong, c_ulong, c_void_p), (x, "XFreePixmap", c_int, c_void_p, c_ulong),
        (x, "XDefaultVisual", c_void_p, c_void_p, c_int), (x, "XDefaultDepth", c_int, c_void_p, c_int), (x, "XSetErrorHandler", c_void_p, HANDLER), (x, "XDestroyImage", c_int, c_void_p),
        (composite, "XCompositeRedirectWindow", None, c_void_p, c_ulong, c_int), (composite, "XCompositeNameWindowPixmap", c_ulong, c_void_p, c_ulong),
        (ext, "XShmCreateImage", POINTER(Image), c_void_p, c_void_p, c_uint, c_int, c_void_p, POINTER(Shared), c_uint, c_uint), (ext, "XShmAttach", c_int, c_void_p, POINTER(Shared)),
        (ext, "XShmDetach", c_int, c_void_p, POINTER(Shared)), (ext, "XShmGetImage", c_int, c_void_p, c_ulong, POINTER(Image), c_int, c_int, c_ulong),
        (ext, "XShmPutImage", c_int, c_void_p, c_ulong, c_void_p, POINTER(Image), c_int, c_int, c_int, c_int, c_uint, c_uint, c_int),
        (fixes, "XFixesCreateRegion", c_ulong, c_void_p, c_void_p, c_int), (fixes, "XFixesSetWindowShapeRegion", None, c_void_p, c_ulong, c_int, c_int, c_int, c_ulong),
        (fixes, "XFixesDestroyRegion", None, c_void_p, c_ulong), (libc, "shmat", c_void_p, c_int, c_void_p, c_int), (libc, "shmdt", c_int, c_void_p), (libc, "shmget", c_int, c_int, ctypes.c_size_t, c_int),
        (libc, "shmctl", c_int, c_int, c_int, c_void_p)):
    f = getattr(library, name)
    f.restype, f.argtypes = answer, takes

_errors: dict[int, list[int]] = {}  # by display, because every thread has its own


def errors_of(d) -> list[int]:
    """Codes of what X refused since the list was emptied. Windows can vanish between two calls."""
    return _errors.setdefault(getattr(d, "value", d), [])


_handler = HANDLER(lambda d, e: errors_of(d).append(e.contents.code) or 0)  # without one, Xlib would end the program
VISIBLE = 2


def connect() -> c_void_p:
    """Raises OSError if there is no X11 display."""
    display = x.XOpenDisplay(None)
    if not display:
        raise OSError("no X11 display")
    x.XSetErrorHandler(_handler)
    return c_void_p(display)


def attributes(d, window: int) -> Attributes | None:
    a = Attributes()
    errors_of(d).clear()
    return a if x.XGetWindowAttributes(d, window, byref(a)) and not errors_of(d) else None


def place(d, window: int, root: int) -> tuple[int, int]:
    left, top, child = c_int(), c_int(), c_ulong()
    x.XTranslateCoordinates(d, window, root, 0, 0, byref(left), byref(top), byref(child))
    return left.value, top.value


def read_property(d, window: int, name: str) -> list[int] | bytes:
    """Numbers, or text as bytes. Empty if there is none."""
    kind, size, count, left, data = c_ulong(), c_int(), c_ulong(), c_ulong(), c_void_p()
    if x.XGetWindowProperty(d, window, x.XInternAtom(d, name.encode(), 0), 0, 4096, 0, 0, byref(kind), byref(size), byref(count), byref(left), byref(data)) or not data:
        return b""
    try:
        return ctypes.string_at(data, count.value) if size.value == 8 else list(ctypes.cast(data, POINTER(c_ulong))[: count.value]) if size.value == 32 else b""
    finally:
        x.XFree(data)


def write_property(d, window: int, name: str, kind: str, values: list[int] | bytes) -> None:
    data = values if isinstance(values, bytes) else (c_ulong * len(values))(*values)
    x.XChangeProperty(d, window, x.XInternAtom(d, name.encode(), 0), x.XInternAtom(d, kind.encode(), 0), 8 if isinstance(values, bytes) else 32, 0, data, len(values))


def set_state(d, window: int, root: int, state: str, on: bool) -> None:
    """Asks the window manager for a state of a window that is already visible."""
    message = ClientMessage(33, 0, 1, d, window, x.XInternAtom(d, b"_NET_WM_STATE", 0), 32, (c_long * 5)(on, x.XInternAtom(d, state.encode(), 0), 0, 1, 0))
    x.XSendEvent(d, root, 0, 1 << 19 | 1 << 20, byref(message))


def activate(d, window: int) -> None:
    """Asks the desktop to show this window and give it the keyboard, as a taskbar asks (2), at no certain time (0)."""
    message = ClientMessage(33, 0, 1, d, window, x.XInternAtom(d, b"_NET_ACTIVE_WINDOW", 0), 32, (c_long * 5)(2, 0, 0, 0, 0))
    x.XSendEvent(d, x.XDefaultRootWindow(d), 0, 1 << 19 | 1 << 20, byref(message))
    x.XSync(d, 0)


def top_of(d, window: int, root: int) -> int:
    """The window manager's frame around a window, which is what lies on the desktop; the window itself if there is none."""
    while True:
        r, parent, children, n = c_ulong(), c_ulong(), POINTER(c_ulong)(), c_uint()
        if not x.XQueryTree(d, window, byref(r), byref(parent), byref(children), byref(n)):
            return window
        if children:
            x.XFree(children)
        if parent.value in (0, root):
            return window
        window = parent.value


def stacking(d, root: int) -> list[int]:
    """All windows on the desktop, from the lowest to the highest."""
    r, parent, children, n = c_ulong(), c_ulong(), POINTER(c_ulong)(), c_uint()
    if not x.XQueryTree(d, root, byref(r), byref(parent), byref(children), byref(n)) or not children:
        return []
    out = list(children[: n.value])
    x.XFree(children)
    return out


class SharedImage:
    """A picture in memory that X and we both see, 4 bytes for a pixel."""

    def __init__(self, d, visual, depth: int, width: int, height: int):
        self._d, self.info = d, Shared()
        self.image = ext.XShmCreateImage(d, visual, depth, 2, None, byref(self.info), width, height)
        if not self.image or self.image.contents.bits_per_pixel != 32:
            raise OSError("this kind of screen is not supported")
        self.stride, self.width, self.height = self.image.contents.bytes_per_line, width, height
        self.info.id = libc.shmget(0, self.stride * height, 0o1600)
        if self.info.id < 0:
            raise OSError("not enough shared memory")
        self.info.address = self.image.contents.data = libc.shmat(self.info.id, None, 0)
        errors_of(d).clear()
        ext.XShmAttach(d, byref(self.info))
        x.XSync(d, 0)
        libc.shmctl(self.info.id, 0, None)  # it goes away with the last one who uses it
        if errors_of(d):
            raise OSError("X did not take the shared memory")
        self.memory = (c_char * (self.stride * height)).from_address(self.info.address)

    def close(self) -> None:
        ext.XShmDetach(self._d, byref(self.info))
        x.XSync(self._d, 0)
        self.image.contents.data = None
        x.XFree(self.image)
        libc.shmdt(self.info.address)


def program_of(pid: int) -> str:
    try:
        return os.path.basename(os.readlink(f"/proc/{pid}/exe")).removesuffix(" (deleted)").lower()
    except OSError:
        return ""
