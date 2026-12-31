"""The computer that works: it answers the questions of others with the models that are loaded here. Each client has a thread; the graphics card takes their pieces in turn."""

import hmac
import ipaddress
import logging
import socket
import ssl
import sys
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager

from ..languages import NAMES
from ..transcribe.engine import EngineError
from ..transcribe.whisper_engine import MissingModel
from . import find, wire
from .identity import FINGERPRINT, Identity, beginning
from .shown import Shown

log = logging.getLogger(__name__)

MOST = 8  # clients at a time
GREETING = 10.0  # s in which a client has to say who it is
IDLE = 900.0  # s without a question, then the client has to connect again; EchoSub does that by itself
WRONG_CODE = 1.0  # s for every wrong code, of all clients together. Trying all secrets would take decades
TEXT = 5000  # letters
LOOK_AGAIN = 1.0  # s after which one who watches our subtitles gets an answer although nothing is new, as a sign that we are there


def _text(message: dict, name: str) -> str:
    value = message.get(name) or ""
    if not isinstance(value, str) or len(value) > TEXT:
        raise wire.Lost(f"{name} is not a text")
    return value


def _language(message: dict, name: str = "language") -> str:
    if (code := message.get(name)) not in NAMES:
        raise wire.Lost("an unknown language")
    return code


class Server:
    """Answers from `start` until `stop`. `changed` is called from any thread when a client comes or goes."""

    def __init__(self, engine, translator, identity: Identity, name: str, address: str = "0.0.0.0", port: int = wire.PORT, changed: Callable[[], None] = lambda: None,
                 shown: Shown | None = None):
        self._shown = shown or Shown()
        self._engine, self._translator, self._identity, self._name, self._changed = engine, translator, identity, name, changed
        self._address, self.port = address, port
        self._context = identity.context()
        self._lock, self._wrong, self._stopped = threading.Lock(), threading.Lock(), threading.Event()
        self._listening: list[socket.socket] = []
        self._listeners: list[threading.Thread] = []
        self._clients: dict[int, tuple[socket.socket, str]] = {}  # connection and name, by thread; a name is empty until the code was right
        self.last_work = 0.0

    @property
    def clients(self) -> list[str]:
        with self._lock:
            return [name for _, name in self._clients.values() if name]

    def start(self) -> None:
        """Raises OSError if the port is taken."""
        calls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        questions = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._listening = [calls, questions]
        try:
            if sys.platform != "win32":  # or Linux keeps the port for a minute after clients were connected. On Windows this would let two programs share it
                calls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            calls.bind((self._address, self.port))
            calls.listen(MOST)
            self.port = calls.getsockname()[1]
            questions.bind((self._address, self.port))
        except OSError:
            self.stop()
            raise
        self._listeners = [threading.Thread(target=work, args=(s,), name="server", daemon=True) for work, s in ((self._accept, calls), (self._found, questions))]
        for listener in self._listeners:
            listener.start()
        log.info("this computer works for others, port %d", self.port)

    def stop(self) -> None:
        self._stopped.set()
        with self._lock:
            open_now = [*self._listening, *(c for c, _ in self._clients.values())]
            self._listening = []
        for s in open_now:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()
        for listener in self._listeners:
            listener.join(1.0)  # Linux keeps the port while someone still listens, and a new start may follow at once

    def _found(self, questions: socket.socket) -> None:
        answer = find.answer(self._name, self.port, beginning(self._identity.certificate))
        while not self._stopped.is_set():
            try:
                data, who = questions.recvfrom(256)
                if data == find.QUESTION and not ipaddress.ip_address(who[0]).is_global:
                    questions.sendto(answer, who)
            except OSError:
                if not self._stopped.is_set():
                    time.sleep(0.2)  # Windows reports here that an earlier answer did not arrive

    def _accept(self, calls: socket.socket) -> None:
        while not self._stopped.is_set():
            try:
                connection, who = calls.accept()
            except OSError:
                if not self._stopped.is_set():
                    time.sleep(0.2)
                continue
            with self._lock:
                full = len(self._clients) >= MOST
            if full or ipaddress.ip_address(who[0]).is_global:  # only the home network
                connection.close()
                continue
            threading.Thread(target=self._serve, args=(connection,), name="server for a client", daemon=True).start()

    def _serve(self, connection: socket.socket) -> None:
        me, greeted = threading.get_ident(), False
        with self._lock:
            self._clients[me] = connection, ""
        try:
            connection.settimeout(GREETING)
            wire.keep_alive(connection)
            if wire.exactly(connection, len(wire.HELLO)) != wire.HELLO:
                return
            with self._context.wrap_socket(connection, server_side=True) as safe:
                with self._lock:
                    self._clients[me] = safe, ""
                if not (name := self._greet(safe)):
                    return
                greeted = True
                with self._lock:
                    self._clients[me] = safe, name
                log.info("a computer connected")
                self._changed()
                safe.settimeout(IDLE)
                while not self._stopped.is_set():
                    message, audio = wire.receive(safe)
                    if message.get("do") != "watch":
                        self.last_work = time.monotonic()
                    with self._signs_of_life(safe):
                        answer = self._answer(message, audio)
                    wire.send(safe, answer)
        except (OSError, ssl.SSLError) as e:
            if greeted and not self._stopped.is_set():
                log.info("a computer left: %s", type(e).__name__)
        except Exception:
            log.exception("a client's question failed")
        finally:
            connection.close()
            with self._lock:
                self._clients.pop(me, None)
            if greeted:
                self._changed()

    @contextmanager
    def _signs_of_life(self, connection):
        """Loading a model can take a minute, and the client has to know that we are still there."""
        done = threading.Event()

        def beat():
            try:
                while not done.wait(wire.BEAT):
                    wire.send(connection, {"busy": True})
            except OSError:
                pass  # the answer will notice it too

        thread = threading.Thread(target=beat, name="signs of life", daemon=True)
        thread.start()
        try:
            yield
        finally:
            done.set()
            thread.join()  # before the answer, or two threads would write at once

    def _greet(self, connection) -> str:
        """The client's name, if it knows the code."""
        message, _ = wire.receive(connection)
        if message.get("version") != wire.VERSION:
            wire.send(connection, {"error": "version", "newer": isinstance(message.get("version"), int) and message["version"] > wire.VERSION})
            return ""
        if not hmac.compare_digest(_text(message, "secret").encode(), self._identity.code[FINGERPRINT:].encode()):
            with self._wrong:
                time.sleep(WRONG_CODE)
            log.warning("a computer came with a wrong code")
            wire.send(connection, {"error": "code"})
            return ""
        wire.send(connection, {"name": self._name, **self._speed(None)})
        return _text(message, "name")[:60] or "?"

    def _speed(self, language: str | None) -> dict:
        return {"latency": self._engine.latency_of(language), "slow": self._engine.slow}

    def _answer(self, message: dict, audio) -> dict:
        try:
            match message.get("do"):
                case "hello":
                    return {}
                case "prepare":
                    language = _language(message) if message.get("language") else None
                    self._engine.prepare(language)
                    if message.get("target") and language:
                        self._translator.load(language, _language(message, "target"))
                    return self._speed(language)
                case "detect":
                    return {"languages": self._engine.detect(audio)}
                case "transcribe":
                    words = self._engine.transcribe(audio, _language(message), _text(message, "context"), _text(message, "names"),
                                                    goes_on=message.get("goes_on") is True)
                    return {"words": [[w.text, w.start, w.end, w.probability, w.language] for w in words]}
                case "watch":
                    return self._shown.wait(message.get("seen"), LOOK_AGAIN)
                case "translate":
                    return {"text": self._translator.translate(_text(message, "text"), _language(message), _language(message, "target"))}
        except MissingModel as e:
            return {"error": "missing", "language": e.language}
        except EngineError as e:
            return {"error": "engine", "text": str(e)}
        raise wire.Lost("an unknown question")
