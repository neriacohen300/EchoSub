"""One window's picture and sound, both held back, with subtitles on time.

A copy of the window covers the original. Clicks and keys go to the original, and what they do is seen and heard after the delay.
"""

import logging
import sys
from pathlib import Path

from ..texts import tr
from ..transcribe.engine import Engine
from .delayed import DelayedSession, SessionEnded
from .picture import DelayedPicture

if sys.platform == "win32":
    from .windows import Window, refuses_copies
else:
    from .x11_windows import Window, refuses_copies

log = logging.getLogger(__name__)

SOUND_TO_PICTURE = 0.033 if sys.platform == "win32" else -0.05  # s added to the picture's delay so that both arrive together. Measured: one app's sound is
# captured about that much after it was played , which our own time stamps cannot show
RESTARTS = 3
BLACK_AFTER = 4.0  # s of black picture before we mention protected video


class MirrorSession(DelayedSession):
    def __init__(self, engine: Engine, language: str | None, name: str, window: Window, delay: float, marker: Path, output: str | None = None,
                 is_app=None, picture=DelayedPicture, picture_later: float = 0.0, translate=None, tv=None, given=None):
        super().__init__(engine, language, name, is_app or (lambda e: e.exe == window.exe), delay, marker, output, translate, tv, given)
        self._window, self._make = window, picture
        self.picture = None
        self.picture_later = picture_later  # s; may be changed while running. The helper keeps a spare second, so stay well below that
        self.restarts = 0
        self._refused = False

    def _before(self) -> None:
        """Before any volume is changed, so that nothing has happened yet if the picture cannot be shown."""
        self._open()

    def _open(self) -> None:
        try:
            self.picture = self._make(self._window.handle, self._delay)
        except OSError as e:
            log.error("the delayed picture could not start: %s", e)
            raise SessionEnded(tr("The part of EchoSub that delays the picture is missing. It has to be built first; see README.md.")) from e

    def _tick(self) -> None:
        p = self.picture
        if p.state == "closed":
            raise SessionEnded(tr("The window was closed."))
        if not p.running:
            if p.error and "memory" in p.error:
                raise SessionEnded(tr("There is not enough free memory for this delay. Close some programs or choose a shorter delay."))
            if self.restarts == RESTARTS:
                raise SessionEnded(tr("The delayed picture keeps stopping. Live subtitles still work."))
            self.restarts += 1
            log.warning("the delayed picture stopped, starting it again")
            p.stop()
            self._open()
        self._refused = refuses_copies(self._window.handle)
        self.picture.follow(self.player.position.lateness + SOUND_TO_PICTURE + self.picture_later)

    def _after(self) -> None:
        if self.picture:
            self.picture.stop()

    def status(self) -> str:
        p = self.picture
        if p and not self.failed and self.player.now() is not None:
            if p.state == "minimized":
                return tr("{name} is minimized. Open its window to see the delayed picture", name=self._name)
            if self._refused:
                return tr("{name} does not allow copies of this window, so its picture cannot be delayed", name=self._name)
            if p.black_for > BLACK_AFTER:
                return tr("The picture is black. The app may protect this video from being copied")
        return super().status()
