"""What the window and the sessions need of all this: letting other computers use this one, and using another one. Must not import Qt."""

import logging
import socket
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from .. import catalog
from ..config import Settings
from ..subtitles.model import Cue
from ..texts import tr
from . import identity
from .client import FarEngine, FarTranslator, Link
from .server import Server
from .shown import Shown

log = logging.getLogger(__name__)


def own(s: Settings) -> Settings:
    """The settings for work done here, also if our own sessions let another computer work."""
    return replace(s, device="auto") if s.device == "far" else s


class Computers:
    """`folder` holds the models, `file` keeps the identity of this computer. `save` keeps the settings."""

    def __init__(self, settings: Settings, save: Callable[[], None], engine, translator, folder: Path, file: Path):
        self._settings, self._save, self._engine, self._translator, self._folder, self._file = settings, save, engine, translator, folder, file
        self._server: Server | None = None
        self._link: Link | None = None
        self._shown = Shown()

    # Others use this computer

    @property
    def serving(self) -> bool:
        return self._server is not None

    @property
    def clients(self) -> list[str]:
        return self._server.clients if self._server else []

    @property
    def last_work(self) -> float:
        return self._server.last_work if self._server else 0.0

    def code(self) -> str:
        return identity.shown(identity.load(self._file).code)

    def serve(self, on: bool) -> str:
        """Starts or ends it. Returns what went wrong, or nothing."""
        if self._server:
            self._server.stop()
            self._server = None
        if not on:
            return ""
        server = Server(self._engine, self._translator, identity.load(self._file), socket.gethostname(), shown=self._shown)
        try:
            server.start()
        except OSError as e:
            log.warning("this computer cannot work for others: %s", e)
            return tr("Another program uses port {port}, which EchoSub needs for this.", port=server.port)
        self._server = server
        return ""

    def show(self, lines: list[Cue], running: bool) -> None:
        """The subtitles on our screen. Others see them only if the user wants that."""
        if self._server:
            self._shown.put(lines, running, self._settings.share)

    def new_code(self) -> str:
        """Computers that knew the old one do not get in any more. Returns what went wrong, or nothing."""
        identity.renew(self._file)
        return self.serve(True) if self._server else ""

    # This computer uses another one

    @property
    def link(self) -> Link:
        s = self._settings
        if not self._link or (self._link.code, self._link.address) != (identity.tidy(s.far_code), s.far_address.strip()):
            if self._link:
                self._link.close()
            self._link = Link(s.far_code, s.far_address, s.far_certificate, socket.gethostname())
        return self._link

    def leave(self) -> None:
        """The session is ending."""
        if self._link:
            self._link.leaving.set()

    def models(self, names: str) -> tuple[FarEngine, FarTranslator]:
        """For a session, in place of our own."""
        self.link.leaving.clear()
        engine = FarEngine(self.link)
        engine.names = names
        return engine, FarTranslator(self.link)

    def watched(self) -> Link:
        """For a session that shows the subtitles of the other computer."""
        self.link.leaving.clear()
        return self.link

    def try_it(self) -> str:
        """The other computer's name. Takes seconds; raises EngineError if it cannot be used."""
        link = self.link
        link.ask({"do": "hello"}, patience=0)
        self.remember()
        return link.name

    def remember(self) -> None:
        """The whole certificate, so that from now on nothing but this computer is accepted."""
        if self._link and self._link.certificate != self._settings.far_certificate:
            self._settings.far_certificate = self._link.certificate
            self._save()

    def stop(self) -> None:
        self.serve(False)
        if self._link:
            self._link.close()
