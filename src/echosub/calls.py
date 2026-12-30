"""How a second start of EchoSub speaks to the one that runs: `EchoSub --press start`, or no word at all, which brings the window to the front.

The first one listens at a pipe (Windows) or a socket in the user's own data folder (Linux). Only the names in KEYS are understood. Must not import Qt.
"""

import hashlib
import logging
import sys
import threading
import time
from collections.abc import Callable
from multiprocessing.connection import Client, Listener
from pathlib import Path

log = logging.getLogger(__name__)

KEYS = {"start": "key_start", "hide": "key_hide", "smaller": "key_smaller", "larger": "key_larger", "show": "show"}
PATIENCE = 2.0  # s
LONGEST = 32  # bytes


def _where(folder: Path) -> str:
    if sys.platform == "win32":
        return r"\\.\pipe\EchoSub-" + hashlib.sha256(str(folder).lower().encode()).hexdigest()[:16]
    return str(folder / "calls")


def call(folder: Path, word: str) -> bool:
    """False if no EchoSub is running."""
    try:
        with Client(_where(folder)) as c:
            c.send_bytes(word.encode())
            return True
    except OSError:
        return False


class Listening:
    """`called(name)` comes from this object's own thread. Only for the one EchoSub that holds the lock, so an old socket can be removed. Raises OSError."""

    def __init__(self, folder: Path, called: Callable[[str], None]):
        self._folder, self._called, self._over = folder, called, False
        if sys.platform != "win32":
            Path(_where(folder)).unlink(missing_ok=True)
        self._listener = Listener(_where(folder))
        self._thread = threading.Thread(target=self._run, name="calls", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            try:
                with self._listener.accept() as caller:
                    word = caller.recv_bytes(LONGEST).decode("ascii", "replace") if caller.poll(PATIENCE) else ""
            except (OSError, EOFError):  # a caller that went away or said too much
                word = ""
                time.sleep(0.1)  # if it goes on like that, it must not keep the processor busy
            if self._over:
                return
            if name := KEYS.get(word):
                try:
                    self._called(name)
                except Exception:
                    log.exception("a call from outside failed")

    def stop(self) -> None:
        self._over = True
        call(self._folder, "")  # so that it stops waiting
        self._thread.join(PATIENCE)
        self._listener.close()
