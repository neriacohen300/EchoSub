"""The few calls to PulseAudio's own library that EchoSub needs on Linux. Every desktop has it, also those with PipeWire, but not always its programs `pactl` and `parec`.

`held.py` uses this file in a process of its own, so it may use the standard library only, and nothing of EchoSub. Every problem is an OSError.
"""

import ctypes
import threading
from collections.abc import Callable
from ctypes import CFUNCTYPE, POINTER, Structure, byref, c_char_p, c_int, c_size_t, c_uint8, c_uint32, c_uint64, c_void_p
from dataclasses import dataclass

PATIENCE = 5.0  # s for one answer
READY, FAILED, TERMINATED = 4, 5, 6  # states of a connection
STREAM_READY, STREAM_FAILED, STREAM_TERMINATED = 2, 3, 4
FLOAT32LE, NOTHING = 5, 0xFFFFFFFF
NO_AUTOSPAWN, ADJUST_LATENCY, DONT_MOVE = 1, 0x2000, 0x0200


class Format(Structure):
    _fields_ = [("format", c_int), ("rate", c_uint32), ("channels", c_uint8)]


class Map(Structure):
    _fields_ = [("channels", c_uint8), ("places", c_int * 32)]


class Volume(Structure):
    _fields_ = [("channels", c_uint8), ("values", c_uint32 * 32)]


class Buffering(Structure):
    _fields_ = [(n, c_uint32) for n in ("maxlength", "tlength", "prebuf", "minreq", "fragsize")]


class ServerInfo(Structure):  # the beginning, as in all of these
    _fields_ = [(n, c_char_p) for n in ("user", "host", "version", "name")] + [("format", Format), ("sink", c_char_p), ("source", c_char_p)]


class SinkInfo(Structure):
    _fields_ = [("name", c_char_p), ("index", c_uint32), ("description", c_char_p)]


class ModuleInfo(Structure):
    _fields_ = [("index", c_uint32), ("name", c_char_p), ("argument", c_char_p)]


class StreamInfo(Structure):
    _fields_ = [("index", c_uint32), ("name", c_char_p), ("module", c_uint32), ("client", c_uint32), ("sink", c_uint32), ("format", Format), ("map", Map), ("volume", Volume),
                ("buffer", c_uint64), ("latency", c_uint64), ("resampler", c_char_p), ("driver", c_char_p), ("mute", c_int), ("properties", c_void_p), ("corked", c_int)]


class ClientInfo(Structure):
    _fields_ = [("index", c_uint32), ("name", c_char_p), ("module", c_uint32), ("driver", c_char_p), ("properties", c_void_p)]


@dataclass(frozen=True)
class Sink:
    index: int
    name: str
    description: str


@dataclass(frozen=True)
class Stream:
    index: int
    sink: int
    level: float
    mute: bool
    corked: bool
    pid: int
    program: str


NOTICE = CFUNCTYPE(None, c_void_p, c_void_p)
ANSWER = CFUNCTYPE(None, c_void_p, c_void_p, c_void_p)
ITEM = CFUNCTYPE(None, c_void_p, c_void_p, c_int, c_void_p)
DONE = CFUNCTYPE(None, c_void_p, c_int, c_void_p)
NUMBER = CFUNCTYPE(None, c_void_p, c_uint32, c_void_p)
ARRIVED = CFUNCTYPE(None, c_void_p, c_size_t, c_void_p)

_library = None


def library():
    global _library
    if _library is None:
        p = ctypes.CDLL("libpulse.so.0")
        for name, answer, *takes in (
                ("pa_threaded_mainloop_new", c_void_p), ("pa_threaded_mainloop_start", c_int, c_void_p), ("pa_threaded_mainloop_stop", None, c_void_p),
                ("pa_threaded_mainloop_free", None, c_void_p), ("pa_threaded_mainloop_lock", None, c_void_p), ("pa_threaded_mainloop_unlock", None, c_void_p),
                ("pa_threaded_mainloop_get_api", c_void_p, c_void_p), ("pa_context_new", c_void_p, c_void_p, c_char_p), ("pa_context_connect", c_int, c_void_p, c_char_p, c_int, c_void_p),
                ("pa_context_disconnect", None, c_void_p), ("pa_context_unref", None, c_void_p), ("pa_context_get_state", c_int, c_void_p), ("pa_context_errno", c_int, c_void_p),
                ("pa_context_set_state_callback", None, c_void_p, NOTICE, c_void_p), ("pa_strerror", c_char_p, c_int), ("pa_operation_unref", None, c_void_p),
                ("pa_operation_cancel", None, c_void_p), ("pa_proplist_gets", c_char_p, c_void_p, c_char_p),
                ("pa_context_get_server_info", c_void_p, c_void_p, ANSWER, c_void_p), ("pa_context_get_sink_info_list", c_void_p, c_void_p, ITEM, c_void_p),
                ("pa_context_get_sink_input_info_list", c_void_p, c_void_p, ITEM, c_void_p), ("pa_context_get_module_info_list", c_void_p, c_void_p, ITEM, c_void_p),
                ("pa_context_get_client_info_list", c_void_p, c_void_p, ITEM, c_void_p),
                ("pa_context_move_sink_input_by_index", c_void_p, c_void_p, c_uint32, c_uint32, DONE, c_void_p),
                ("pa_context_load_module", c_void_p, c_void_p, c_char_p, c_char_p, NUMBER, c_void_p), ("pa_context_unload_module", c_void_p, c_void_p, c_uint32, DONE, c_void_p),
                ("pa_stream_new", c_void_p, c_void_p, c_char_p, POINTER(Format), c_void_p), ("pa_stream_unref", None, c_void_p), ("pa_stream_disconnect", c_int, c_void_p),
                ("pa_stream_get_state", c_int, c_void_p), ("pa_stream_set_state_callback", None, c_void_p, NOTICE, c_void_p),
                ("pa_stream_set_read_callback", None, c_void_p, ARRIVED, c_void_p), ("pa_stream_connect_record", c_int, c_void_p, c_char_p, POINTER(Buffering), c_int),
                ("pa_stream_peek", c_int, c_void_p, POINTER(c_void_p), POINTER(c_size_t)), ("pa_stream_drop", c_int, c_void_p)):
            f = getattr(p, name)
            f.restype, f.argtypes = answer, takes
        _library = p
    return _library


def _text(value: bytes | None) -> str:
    return (value or b"").decode("utf-8", "replace")


class Connection:
    """To the sound service of this user. Its callbacks come from the library's own thread. May be used from several threads, one call at a time."""

    def __init__(self, name: str = "EchoSub"):
        self._p, self._one = library(), threading.Lock()
        self._changed, self.lost = threading.Event(), threading.Event()
        self._loop = self._p.pa_threaded_mainloop_new()
        self._context = self._p.pa_context_new(self._p.pa_threaded_mainloop_get_api(self._loop), name.encode())
        self._notice = NOTICE(lambda _c, _u: self._state_changed())
        self._p.pa_context_set_state_callback(self._context, self._notice, None)
        self._closed = False
        try:
            if self._p.pa_context_connect(self._context, None, NO_AUTOSPAWN, None) < 0 or self._p.pa_threaded_mainloop_start(self._loop) < 0:
                raise OSError(f"the sound service could not be reached: {self._problem()}")
            if not self._changed.wait(PATIENCE) or self.lost.is_set():
                raise OSError(f"the sound service could not be reached: {self._problem()}")
        except OSError:
            self.close()
            raise

    def _state_changed(self) -> None:
        state = self._p.pa_context_get_state(self._context)
        if state in (FAILED, TERMINATED):
            self.lost.set()
        if state in (READY, FAILED, TERMINATED):
            self._changed.set()

    def _problem(self) -> str:
        return _text(self._p.pa_strerror(self._p.pa_context_errno(self._context)))

    def locked(self):
        return _Lock(self._p, self._loop)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with self.locked():
            self._p.pa_context_set_state_callback(self._context, ctypes.cast(None, NOTICE), None)
            self._p.pa_context_disconnect(self._context)
            self._p.pa_context_unref(self._context)
        self._p.pa_threaded_mainloop_stop(self._loop)
        self._p.pa_threaded_mainloop_free(self._loop)

    def _ask(self, begin: Callable[[threading.Event], tuple]) -> None:
        """`begin` starts one question and returns it with what must live until the answer has come."""
        with self._one:
            answered = threading.Event()
            with self.locked():
                question, _alive = begin(answered)
                if not question:
                    raise OSError(self._problem())
            until = PATIENCE
            while not answered.wait(0.1):
                until -= 0.1
                if until <= 0 or self.lost.is_set():
                    with self.locked():
                        self._p.pa_operation_cancel(question)
                        self._p.pa_operation_unref(question)
                    raise OSError("the sound service does not answer")
            with self.locked():
                self._p.pa_operation_unref(question)

    def _list(self, name: str, kind, read) -> list:
        found, wrong = [], []

        def begin(answered):
            def one(_c, info, end, _u):
                if end:
                    wrong.extend([1] if end < 0 else [])
                    answered.set()
                else:
                    found.append(read(ctypes.cast(info, POINTER(kind)).contents))

            back = ITEM(one)
            return getattr(self._p, name)(self._context, back, None), back

        self._ask(begin)
        if wrong:
            raise OSError(self._problem())
        return found

    def _do(self, name: str, *words, number: bool = False) -> int:
        answer = []

        def begin(answered):
            back = (NUMBER if number else DONE)(lambda _c, value, _u: (answer.append(value), answered.set()) and None)
            return getattr(self._p, name)(self._context, *words, back, None), back

        self._ask(begin)
        if answer[0] == (NOTHING if number else 0):
            raise OSError(f"{name}: {self._problem()}")
        return answer[0]

    def default_sink(self) -> str:
        found = []

        def begin(answered):
            back = ANSWER(lambda _c, info, _u: (found.append(_text(ctypes.cast(info, POINTER(ServerInfo)).contents.sink) if info else ""), answered.set()) and None)
            return self._p.pa_context_get_server_info(self._context, back, None), back

        self._ask(begin)
        return found[0]

    def sinks(self) -> list[Sink]:
        return self._list("pa_context_get_sink_info_list", SinkInfo, lambda s: Sink(s.index, _text(s.name), _text(s.description) or _text(s.name)))

    def modules(self) -> list[tuple[int, str]]:
        """Number and arguments."""
        return self._list("pa_context_get_module_info_list", ModuleInfo, lambda m: (m.index, _text(m.argument)))

    def _program(self, properties) -> tuple[int, str, str]:
        """Process number, name of the program's file, and the name it gives itself; 0 and empty where nothing is said."""
        pid, binary, name = (_text(self._p.pa_proplist_gets(properties, key)) for key in (b"application.process.id", b"application.process.binary", b"application.name"))
        return int(pid) if pid.isdigit() else 0, binary.lower(), name.lower()

    def streams(self) -> list[Stream]:
        """Programs that speak to PipeWire directly (mpv, everything that uses ALSA) say who they are only once, not with each of their streams."""
        clients = {}

        def read(s: StreamInfo):
            return s.client, self._program(s.properties), (s.index, s.sink, max(s.volume.values[: s.volume.channels], default=65536) / 65536, bool(s.mute), bool(s.corked))

        found = self._list("pa_context_get_sink_input_info_list", StreamInfo, read)
        if any(not pid or not binary for _, (pid, binary, _), _ in found):
            clients = dict(self._list("pa_context_get_client_info_list", ClientInfo, lambda c: (c.index, self._program(c.properties))))
        streams = []
        for client, own, rest in found:
            pid, binary, name = (a or b for a, b in zip(own, clients.get(client, (0, "", ""))))
            streams.append(Stream(*rest, pid, binary or name))
        return streams

    def move(self, stream: int, sink: int) -> None:
        self._do("pa_context_move_sink_input_by_index", stream, sink)

    def load(self, module: str, words: str) -> int:
        return self._do("pa_context_load_module", module.encode(), words.encode(), number=True)

    def unload(self, module: int) -> None:
        self._do("pa_context_unload_module", module)


_service: Connection | None = None
_making = threading.Lock()


def service() -> Connection:
    """One connection for all questions of this process; a new one if the sound service was started anew."""
    global _service
    with _making:
        if _service is None or _service.lost.is_set():
            _service = Connection()  # a lost one is only forgotten, because another thread may still be in it
        return _service


class _Lock:
    def __init__(self, p, loop):
        self._p, self._loop = p, loop

    def __enter__(self):
        self._p.pa_threaded_mainloop_lock(self._loop)

    def __exit__(self, *_):
        self._p.pa_threaded_mainloop_unlock(self._loop)


class Recorder:
    """Gives what one source hears to `arrived`, in the library's thread, and b"" when it ends by itself. Raises OSError."""

    def __init__(self, source: str, rate: int, channels: int, latency: float, arrived: Callable[[bytes], None]):
        self._c = Connection()
        p, self._stopping, self._ready = self._c._p, False, threading.Event()
        self._arrived, piece = arrived, int(rate * latency) * channels * 4
        self._backs = NOTICE(lambda _s, _u: self._state_changed()), ARRIVED(lambda _s, _n, _u: self._read()), NOTICE(lambda _c, _u: self._end())
        with self._c.locked():
            self._stream = p.pa_stream_new(self._c._context, b"Subtitles", byref(Format(FLOAT32LE, rate, channels)), None)
            wrong = not self._stream
            if not wrong:
                p.pa_stream_set_state_callback(self._stream, self._backs[0], None)
                p.pa_stream_set_read_callback(self._stream, self._backs[1], None)
                p.pa_context_set_state_callback(self._c._context, self._backs[2], None)
                wrong = p.pa_stream_connect_record(self._stream, source.encode(), byref(Buffering(NOTHING, NOTHING, NOTHING, NOTHING, piece)), ADJUST_LATENCY | DONT_MOVE) < 0
        if wrong or not self._ready.wait(PATIENCE) or p.pa_stream_get_state(self._stream) != STREAM_READY:
            problem = self._c._problem()
            self.close()
            raise OSError(f"the output could not be recorded: {problem}")

    def _state_changed(self) -> None:
        state = self._c._p.pa_stream_get_state(self._stream)
        if state in (STREAM_FAILED, STREAM_TERMINATED):
            self._end()
        if state in (STREAM_READY, STREAM_FAILED, STREAM_TERMINATED):
            self._ready.set()

    def _end(self) -> None:
        if not self._stopping and self._c._p.pa_context_get_state(self._c._context) != READY or self._stream and self._c._p.pa_stream_get_state(self._stream) in (STREAM_FAILED, STREAM_TERMINATED):
            self._arrived(b"")

    def _read(self) -> None:
        p, data, size = self._c._p, c_void_p(), c_size_t()
        while p.pa_stream_peek(self._stream, byref(data), byref(size)) == 0 and size.value:
            # Without data it is a hole: the same length of silence
            self._arrived(ctypes.string_at(data, size.value) if data.value else bytes(size.value))
            p.pa_stream_drop(self._stream)

    def close(self) -> None:
        self._stopping = True
        with self._c.locked():
            if self._stream:
                p = self._c._p
                p.pa_stream_set_state_callback(self._stream, ctypes.cast(None, NOTICE), None)
                p.pa_stream_set_read_callback(self._stream, ctypes.cast(None, ARRIVED), None)
                p.pa_stream_disconnect(self._stream)
                p.pa_stream_unref(self._stream)
                self._stream = None
        self._c.close()
