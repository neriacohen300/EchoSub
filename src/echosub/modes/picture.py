"""Starts and talks to the native program that shows the delayed copy of a window (mirror/)."""

import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]  # of the package
HELPER = Path(__file__).resolve().parents[3] / "mirror/target/release/echosub_mirror.exe"


class DelayedPicture:
    def __init__(self, window: int, delay: float, *extra: str, helper: Path = HELPER):
        """Raises OSError if the program cannot be started."""
        self.state = "filling"  # filling, showing, minimized, closed
        self.error: str | None = None
        self.stats: dict = {}  # newest once-a-second report
        self.result: dict | None = None
        if sys.platform == "win32":
            program, how = [str(helper)], {"creationflags": subprocess.CREATE_NO_WINDOW}
        else:
            program, how = [sys.executable, "-m", "echosub.modes.x11_picture"], {"env": {**os.environ, "PYTHONPATH": str(ROOT)}}
        self._process = subprocess.Popen([*program, "--hwnd", str(window), "--delay", str(delay), *extra], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, text=True, encoding="utf-8", **how)
        self._reader = threading.Thread(target=self._read, name="delayed-picture", daemon=True)
        self._reader.start()

    def _read(self) -> None:
        for line in self._process.stdout:
            kind, _, rest = line.strip().partition(" ")
            if kind == "STATE":
                self.state = rest
            elif kind == "STAT":
                self.stats = json.loads(rest)
            elif kind == "RESULT":
                self.result = json.loads(rest)
            elif kind == "ERROR":
                self.error = rest
                log.error("delayed picture: %s", rest)
            elif kind == "SIZE":
                log.info("delayed picture: %s (width, height, MB at most)", rest)

    @property
    def running(self) -> bool:
        return self._process.poll() is None

    @property
    def black_for(self) -> float:
        """Seconds the captured picture has been completely black."""
        return float(self.stats.get("black_s", 0.0))

    def follow(self, delay: float) -> None:
        """How late the sound really is; the picture keeps to it."""
        try:
            self._process.stdin.write(f"delay {delay:.5f}\n")
            self._process.stdin.flush()
        except (OSError, ValueError):
            pass  # it has ended; `running` says so

    def stop(self) -> None:
        try:
            self._process.stdin.close()
        except OSError:
            pass
        try:
            self._process.wait(5)
        except subprocess.TimeoutExpired:
            log.warning("the delayed picture did not end by itself")
            self._process.kill()
            self._process.wait()
        self._reader.join()
