"""Stands in for the speech model and the translator while another computer does the work. The sessions do not notice."""

import logging
import socket
import ssl
import threading
import time

import numpy as np

from ..languages import NAMES
from ..texts import tr
from ..transcribe.engine import EngineError, Word
from ..transcribe.whisper_engine import LATENCY
from . import find, wire
from .identity import FINGERPRINT, beginning, fingerprint, tidy

log = logging.getLogger(__name__)

CONNECT = 4.0  # s for one attempt
GIVE_UP = 12.0  # s without the other computer, then the session ends with a message. A short loss of the network only makes subtitles late
ANSWER = 180.0  # s; a model that is loaded for the first time takes long
LEAVING = 3.0  # s without a sign of life after Stop was pressed
LOOK = 0.5  # s between two looks at whether Stop was pressed


class Refused(EngineError):
    """The other computer is there, but does not work for us. Trying again does not help."""


class _Patient:
    """Receives like the connection itself, but waits in small steps, so that Stop can end the waiting."""

    def __init__(self, connection: ssl.SSLSocket, leaving: threading.Event):
        self._connection, self._leaving = connection, leaving

    def recv(self, count: int) -> bytes:
        begin = time.monotonic()
        while True:
            self._connection.settimeout(min(LOOK, wire.QUIET))
            try:
                return self._connection.recv(count)
            except TimeoutError:
                if time.monotonic() - begin >= (min(LEAVING, wire.QUIET) if self._leaving.is_set() else wire.QUIET):
                    raise
            finally:
                self._connection.settimeout(wire.QUIET)


class Link:
    """The connection to the computer with this code. It is made when it is needed, and again after it was lost. Any thread may ask; one question at a time."""

    def __init__(self, code: str, address: str = "", certificate: str = "", name: str = ""):
        """`address` only if the computer cannot be found by itself. `certificate`: its whole fingerprint, once it is known."""
        self.code, self.address, self.certificate, self._own_name = tidy(code), address.strip(), certificate, name
        self.name, self.latency, self.slow = "", LATENCY["cuda"], False
        self._last: tuple[str, int] | None = None
        self._connection: ssl.SSLSocket | None = None
        self._lock = threading.Lock()
        self._told = False  # whoever tries for ever (patience 0) has it in the log only once that the other computer is gone
        self.leaving = threading.Event()  # Stop was pressed: finish what the other computer is doing, but do not wait for one that is gone

    def _places(self) -> list[tuple[str, int]]:
        if self.address:
            host, _, port = self.address.partition(":")
            return [(host, int(port) if port.isdigit() else wire.PORT)]
        found = [(a, p) for a, p, _ in find.look(self.code[:FINGERPRINT])]
        return found or ([self._last] if self._last else [])

    def _connect(self) -> None:
        if not self.code:
            raise Refused(tr("The code of the other computer is missing. It has 16 letters and numbers."))
        places = [self._last] if self._last else []
        for place in places or self._places():
            try:
                self._open(place)
                self._last = place
                return
            except OSError:
                self._last = None  # it may have another address by now
                raise
        raise wire.Lost("not found")

    def _open(self, place: tuple[str, int]) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        # No authority vouches for a computer at home. Its certificate is compared with the code instead, before anything is said.
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        plain = socket.create_connection(place, CONNECT)
        try:
            wire.keep_alive(plain)
            plain.sendall(wire.HELLO)
            safe = context.wrap_socket(plain)
        except BaseException:
            plain.close()
            raise
        try:
            own = safe.getpeercert(binary_form=True)
            if beginning(own) != self.code[:FINGERPRINT] or self.certificate not in ("", fingerprint(own)):
                raise Refused(tr("The computer that answered is not the one with this code. Compare the code with the one in EchoSub's window there. If it is right, "
                                 "an antivirus program may be looking into the connection."))
            wire.send(safe, {"version": wire.VERSION, "secret": self.code[FINGERPRINT:], "name": self._own_name})
            said, _ = wire.receive(safe)
            if said.get("error") == "version":
                raise Refused(tr("The two computers have different versions of EchoSub. Update both."))
            if said.get("error"):
                raise Refused(tr("The other computer does not accept this code. Compare it with the one in EchoSub's window there."))
            self._learn(said)
            self.name, self.certificate = str(said.get("name", ""))[:60], fingerprint(own)
            safe.settimeout(wire.QUIET)
            self._connection = safe
        except BaseException:
            safe.close()
            raise

    def _learn(self, said: dict) -> None:
        self.latency, self.slow = float(said.get("latency", self.latency)), bool(said.get("slow"))

    def _close(self) -> None:
        if self._connection:
            self._connection.close()
        self._connection = None

    def close(self) -> None:
        with self._lock:
            self._close()

    def ask(self, message: dict, audio: np.ndarray | None = None, patience: float = GIVE_UP) -> dict:
        """The answer. Raises EngineError if the connection stays lost for `patience` seconds, or if the other computer could not do it."""
        with self._lock:
            end = None
            while True:
                try:
                    if not self._connection:
                        self._connect()
                    wire.send(self._connection, message, audio)
                    asked, said = time.monotonic(), {"busy": True}
                    while said.get("busy"):
                        if time.monotonic() - asked > ANSWER:
                            raise wire.Lost("no answer")
                        said, _ = wire.receive(_Patient(self._connection, self.leaving))
                    self._told = False
                    break
                except EngineError:
                    self._close()
                    raise
                except OSError as e:
                    self._close()
                    end = end or time.monotonic() + patience
                    if time.monotonic() >= end or self.leaving.is_set():
                        if patience or not self._told:
                            log.warning("the other computer does not answer: %s", type(e).__name__)
                        self._told = True
                        raise EngineError(tr("The other computer does not answer. Is EchoSub open there, and are both in the same network?")) from e
                    self.leaving.wait(0.5)
        if said.get("error") == "missing":
            language = said.get("language")
            raise EngineError(tr("The other computer has no speech model for {language}. Choose that language in EchoSub there and press Start once.", language=NAMES.get(language, "?")))
        if said.get("error"):
            raise EngineError(tr("The other computer says: {problem}", problem=str(said.get("text", ""))[:300]))
        return said


class FarEngine:
    """Takes the place of WhisperEngine."""

    reduced, wanted, device = False, None, "far"

    def __init__(self, link: Link):
        self.link, self.names = link, ""

    @property
    def latency(self) -> float:
        return self.link.latency

    @property
    def slow(self) -> bool:
        return self.link.slow

    def prepare(self, language: str | None, target: str = "") -> None:
        self.link._learn(self.link.ask({"do": "prepare", "language": language, "target": target}))

    def free(self) -> None:
        self.link.close()

    def transcribe(self, audio: np.ndarray, language: str, context: str, goes_on: bool = False) -> list[Word]:
        said = self.link.ask({"do": "transcribe", "language": language, "context": context[-1000:], "names": self.names, "goes_on": goes_on}, audio)
        return [Word(str(text), float(start), float(end), float(probability), str(code)) for text, start, end, probability, code in said["words"]]

    def detect(self, audio: np.ndarray) -> dict[str, float]:
        return {code: float(p) for code, p in self.link.ask({"do": "detect"}, audio)["languages"].items() if code in NAMES}


class FarTranslator:
    """Takes the place of Translator."""

    quality = "best"

    def __init__(self, link: Link):
        self._link = link

    def load(self, source: str, target: str) -> None:
        self._link.ask({"do": "prepare", "language": source, "target": target})

    def free(self) -> None:
        pass  # the connection belongs to the engine

    def translate(self, text: str, source: str, target: str) -> str | None:
        return self._link.ask({"do": "translate", "text": text, "language": source, "target": target})["text"]
