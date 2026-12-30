"""Shows a window late on Linux (X11): a copy that covers it exactly, lets clicks through, and is some seconds behind.

A program of its own, so that neither can hold up the other. It says the same things as the helper of Windows (mirror/) and understands the same:
    python -m echosub.modes.x11_picture --hwnd ID --delay S [--fps N]
Lines out: STATE filling | showing | minimized | closed, SIZE, STAT {json} every second, ERROR text, RESULT {json}. Lines in: "delay S". It ends with its input.
"""

import argparse
import ctypes
import json
import os
import sys
import threading
import time
from collections import deque
from ctypes import byref

import av
import numpy as np
from av.video.reformatter import VideoReformatter

from . import x11
from .x11 import composite, ext, fixes, x

SPARE = 1.0  # s of pictures kept beyond the delay
MEMORY_SHARE = 0.6  # of the free memory that may be used
SLOWEST = 10  # pictures a second; if even they do not fit into the memory, there is no delayed picture
BLACK = 20  # brightness of 255 up to which a picture counts as black


def say(kind: str, what) -> None:
    try:
        print(kind, what if isinstance(what, str) else json.dumps(what), flush=True)
    except BrokenPipeError:  # EchoSub is gone. Its end of the input is too, which ends this program
        sys.stdout = open(os.devnull, "w")


def free_memory() -> int:
    with open("/proc/meminfo") as f:
        return next(int(line.split()[1]) * 1024 for line in f if line.startswith("MemAvailable"))


class Source:
    """The window to copy. `look` tells where it is; `take` gives its picture, also while it is covered."""

    def __init__(self, d, window: int):
        self._d, self.window = d, window
        self.root = x.XDefaultRootWindow(d)
        self.top = x11.top_of(d, window, self.root)
        composite.XCompositeRedirectWindow(d, self.top, 0)  # so that its picture exists even without a compositing window manager
        self._pixmap, self._image, self._made_for, self._last = 0, None, None, None
        self.full_screen = False
        self.rect = (0, 0, 0, 0)  # what is seen of it on the desktop: left, top, width, height
        self._inside = (0, 0)  # where that begins within the frame

    def look(self) -> str:
        """showing, minimized or closed."""
        a = x11.attributes(self._d, self.window)
        if a is None:
            return "closed"
        self.top = x11.top_of(self._d, self.window, self.root)
        if a.map_state != x11.VISIBLE or (t := x11.attributes(self._d, self.top)) is None or t.map_state != x11.VISIBLE:
            self._forget()
            return "minimized"
        left, top = x11.place(self._d, self.window, self.root)
        edges = x11.read_property(self._d, self.window, "_GTK_FRAME_EXTENTS")  # shadows that a program draws itself
        l, r, o, u = edges if len(edges) == 4 else (0, 0, 0, 0)
        self.rect = left + l, top + o, max(1, a.width - l - r), max(1, a.height - o - u)
        self._inside = left + l - t.x, top + o - t.y
        self.full_screen = x.XInternAtom(self._d, b"_NET_WM_STATE_FULLSCREEN", 0) in x11.read_property(self._d, self.window, "_NET_WM_STATE")
        shape = (self.top, t.width, t.height, self.rect[2:])
        if shape != self._made_for:
            self._forget()
            self._pixmap = composite.XCompositeNameWindowPixmap(self._d, self.top)
            self._image = x11.SharedImage(self._d, t.visual, t.depth, *self.rect[2:])
            self._made_for = shape
        return "showing"

    def take(self) -> x11.SharedImage | None:
        """None if nothing changed since the last time, or it could not be read."""
        x11.errors_of(self._d).clear()
        if not ext.XShmGetImage(self._d, self._pixmap, self._image.image, *self._inside, ctypes.c_ulong(-1).value) or x11.errors_of(self._d):
            self._made_for = None  # it just changed; look again
            return None
        now = bytes(self._image.memory)
        if now == self._last:
            return None
        self._last = now
        return self._image

    def _forget(self) -> None:
        if self._pixmap:
            x.XFreePixmap(self._d, self._pixmap)
        if self._image:
            self._image.close()
        self._pixmap, self._image, self._made_for, self._last = 0, None, None, None


def within(rect: tuple[int, int, int, int], rooms: list[tuple[int, int, int, int]]) -> tuple[int, int, int, int]:
    """The smallest rectangle (left, top, width, height) around all that lies in one of the rooms, one for each screen. All of `rect` if nothing does."""
    parts = []
    for left, top, width, height in rooms:
        a, b, c, d = max(rect[0], left), max(rect[1], top), min(rect[0] + rect[2], left + width), min(rect[1] + rect[3], top + height)
        if c > a and d > b:
            parts.append((a, b, c, d))
    if not parts:
        return rect
    left, top, right, bottom = (f(p[i] for p in parts) for i, f in enumerate((min, min, max, max)))
    return left, top, right - left, bottom - top


class Cover:
    """The copy: directly above the original, so whatever lies over the original also lies over the copy. The mouse does not notice it.

    Normally the window manager knows nothing of it, and we keep it in its place. GNOME, and Wayland, draw such windows over everything, also over the subtitles;
    there it is a window without a border that belongs to the original one, and the desktop itself keeps it above that one."""

    def __init__(self, d, root: int, original: int, managed: bool):
        self._d, self._root, self._managed = d, root, managed
        self._visual, self._depth = x.XDefaultVisual(d, 0), x.XDefaultDepth(d, 0)
        how = x11.SetAttributes(pixel=0, border_pixel=0, override=not managed)
        self.window = x.XCreateWindow(d, root, 0, 0, 1, 1, 0, self._depth, 1, self._visual, 1 << 1 | 1 << 3 | 1 << 9, byref(how))  # black, no border
        if managed:
            atoms = [x.XInternAtom(d, f"_NET_WM_STATE_{s}".encode(), 0) for s in ("SKIP_TASKBAR", "SKIP_PAGER")]
            for name, kind, values in (("WM_TRANSIENT_FOR", "WINDOW", [original]), ("_NET_WM_STATE", "ATOM", atoms), ("_NET_WM_NAME", "UTF8_STRING", b"EchoSub: the same window, later"),
                                       ("_NET_WM_WINDOW_TYPE", "ATOM", [x.XInternAtom(d, b"_NET_WM_WINDOW_TYPE_NORMAL", 0)]),  # GNOME lets no other kind fill the screen
                                       ("_MOTIF_WM_HINTS", "_MOTIF_WM_HINTS", [2, 0, 0, 0, 0]),  # no border and title
                                       ("WM_HINTS", "WM_HINTS", [1, 0, 0, 0, 0, 0, 0, 0, 0]), ("_NET_WM_USER_TIME", "CARDINAL", [0]),  # never the keyboard
                                       ("WM_NORMAL_HINTS", "WM_SIZE_HINTS", [1 | 4, *[0] * 17])):  # the place is ours to choose
                x11.write_property(d, self.window, name, kind, values)
        nothing = fixes.XFixesCreateRegion(d, None, 0)
        fixes.XFixesSetWindowShapeRegion(d, self.window, 2, 0, 0, nothing)  # 2: where it takes the mouse
        fixes.XFixesDestroyRegion(d, nothing)
        self._gc = x.XCreateGC(d, self.window, 0, None)
        self._rect, self._image, self._up, self._full_screen, self._part = None, None, False, False, (0, 0)
        self._colors = VideoReformatter()
        self.raised = 0

    def _on_the_desktop(self, rect: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        """The part of it that the desktop lets a window have. A window that reaches beyond would be pushed back."""
        rooms = x11.read_property(self._d, self._root, "_GTK_WORKAREAS_D0") or x11.read_property(self._d, self._root, "_NET_WORKAREA")[:4]
        return within(rect, [tuple(rooms[i : i + 4]) for i in range(0, len(rooms) - 3, 4)])

    def follow(self, source: Source) -> None:
        if self._managed and self._up and source.full_screen != self._full_screen:
            self._full_screen, self._rect = source.full_screen, None
            x11.set_state(self._d, self.window, self._root, "_NET_WM_STATE_FULLSCREEN", source.full_screen)
        if source.rect != self._rect:
            left, top, width, height = source.rect
            seen = self._on_the_desktop(source.rect) if self._managed and not source.full_screen else source.rect
            self._part = seen[0] - left, seen[1] - top
            x.XConfigureWindow(self._d, self.window, 0b1111, byref(x11.Changes(*seen)))
            if self._image is None or (self._image.width, self._image.height) != (width, height):
                if self._image:
                    self._image.close()
                self._image = x11.SharedImage(self._d, self._visual, self._depth, width, height)
            self._rect = source.rect
        if not self._up:
            x.XMapWindow(self._d, self.window)
            self._up = True
        if self._managed:
            return
        order = x11.stacking(self._d, self._root)
        if source.top in order and (order.index(source.top) + 1 >= len(order) or order[order.index(source.top) + 1] != self.window):
            x.XConfigureWindow(self._d, self.window, 0b1100000, byref(x11.Changes(sibling=source.top, mode=0)))
            self.raised += 1

    def hide(self) -> None:
        if self._up:
            x.XUnmapWindow(self._d, self.window)
            self._up = False

    def draw(self, picture: av.VideoFrame) -> None:
        i = self._image
        out = self._colors.reformat(picture, i.width, i.height, "bgra").planes[0]
        rows = np.frombuffer(out, np.uint8).reshape(i.height, out.line_size)[:, : i.width * 4]
        np.frombuffer(i.memory, np.uint8).reshape(i.height, i.stride)[:, : i.width * 4] = rows
        ext.XShmPutImage(self._d, self.window, self._gc, i.image, *self._part, 0, 0, i.width - self._part[0], i.height - self._part[1], 0)
        x.XSync(self._d, 0)

    def close(self) -> None:
        x.XDestroyWindow(self._d, self.window)
        x.XSync(self._d, 0)


def kept(image: x11.SharedImage, colors: VideoReformatter) -> av.VideoFrame:
    """The picture in a form that needs 1.5 bytes for a pixel."""
    frame = av.VideoFrame(image.width, image.height, "bgra")
    plane = frame.planes[0]
    if plane.line_size == image.stride:
        plane.update(image.memory)
    else:
        rows = np.frombuffer(image.memory, np.uint8).reshape(image.height, image.stride)
        np.frombuffer(plane, np.uint8).reshape(image.height, plane.line_size)[:, : image.width * 4] = rows[:, : image.width * 4]
    return colors.reformat(frame, format="yuv420p")


def run(window: int, delay: float, fps: int) -> int:
    d = x11.connect()
    source, orders, ended, wished = Source(d, window), {"delay": delay}, threading.Event(), fps

    def listen():
        for line in sys.stdin:
            word, _, value = line.partition(" ")
            if word == "delay":
                orders["delay"] = float(value)
        ended.set()

    threading.Thread(target=listen, daemon=True).start()
    managed = bool(os.environ.get("WAYLAND_DISPLAY")) or "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "")
    cover, colors = Cover(d, source.root, window, managed), VideoReformatter()
    held: deque[tuple[float, av.VideoFrame]] = deque()
    state, before, black_since, size = "", None, None, None
    shown = taken = late = 0
    counted, worst, next_report, next_tick = [0, 0], 0.0, time.perf_counter() + 1, time.perf_counter()
    current = None
    say("STATE", state := "filling")
    try:
        while not ended.is_set():
            began = time.perf_counter()
            now_state = source.look()
            if now_state == "closed":
                say("STATE", "closed")
                break
            if now_state == "showing":
                if (*source.rect[2:], orders["delay"]) != size:
                    size = *source.rect[2:], orders["delay"]
                    ours = sum(p.width * p.height * 1.5 for _, p in held)  # these make room for the new ones
                    need, free = int(size[0] * size[1] * 1.5 * (size[2] + SPARE)), int((free_memory() + ours) * MEMORY_SHARE)
                    if need * SLOWEST > free:
                        say("ERROR", "not enough free memory")
                        return 1
                    fps = min(wished, free // need)
                    say("SIZE", f"{size[0]} {size[1]} {need * fps >> 20}")
                cover.follow(source)
                if image := source.take():
                    picture = kept(image, colors)
                    held.append((began, picture))
                    taken += 1
                    dark = np.frombuffer(picture.planes[0], np.uint8)[::97].max() <= BLACK
                    black_since = (black_since or began) if dark else None
                due = None
                while held and held[0][0] + orders["delay"] <= time.perf_counter() + 0.5 / fps:
                    due = held.popleft()
                if due or (current and shown % (fps // 2 or 1) == 0):
                    late = max(late, time.perf_counter() - (due or current)[0] - orders["delay"]) if due else late
                    current = due or current
                    cover.draw(current[1])
                if current:
                    shown += 1
            else:
                cover.hide()
            x.XFlush(d)
            wanted = "minimized" if now_state == "minimized" else "showing" if current else "filling"
            if wanted != state:
                say("STATE", state := wanted)
            worst = max(worst, time.perf_counter() - began)
            if began >= next_report:
                say("STAT", {"taken": taken - counted[0], "held": len(held), "work_ms": round(worst * 1000, 1), "late_ms": round(late * 1000, 1), "fps": fps, "raised": cover.raised,
                             "black_s": round(began - black_since, 1) if black_since else 0.0})
                counted, worst, late, next_report = [taken, shown], 0.0, 0.0, began + 1
            next_tick = max(next_tick + 1 / fps, time.perf_counter() - 1 / fps)
            ended.wait(max(0.0, next_tick - time.perf_counter()))
    finally:
        cover.close()
    say("RESULT", {"taken": taken, "raised": cover.raised})
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--hwnd", type=int, required=True)
    p.add_argument("--delay", type=float, required=True)
    p.add_argument("--fps", type=int, default=30)
    a = p.parse_args()
    try:
        return run(a.hwnd, a.delay, a.fps)
    except (OSError, MemoryError) as e:
        say("ERROR", str(e) or "not enough free memory")
        return 1


if __name__ == "__main__":
    sys.exit(main())
