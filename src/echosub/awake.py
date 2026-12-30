"""Keeps the computer from falling asleep while EchoSub works and nobody touches it: for another computer, or on a long file. The screen may still go dark,
except while it shows the subtitles of another computer: then no sound or video keeps it on. Where sound plays, Windows stays awake by itself. Must not import Qt."""

import logging
import os
import shutil
import signal
import subprocess
import sys

log = logging.getLogger(__name__)

WHY = "EchoSub is making subtitles"
CONTINUOUS, SYSTEM, DISPLAY = 0x80000000, 1, 2


class Awake:
    """Always call `keep` from the same thread: Windows forgets the wish when the thread that said it ends."""

    def __init__(self):
        self._on, self._screen, self._holding = False, False, None

    def keep(self, on: bool, screen: bool = False) -> None:
        """`screen`: it must not go dark either."""
        on = on or screen
        if (on, screen) == (self._on, self._screen):
            return
        self._on, self._screen = on, screen
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.kernel32.SetThreadExecutionState(CONTINUOUS | (SYSTEM if on else 0) | (DISPLAY if screen else 0))
        elif self._holding:
            try:
                os.killpg(self._holding.pid, signal.SIGTERM)
                self._holding.wait(2)
            except (OSError, subprocess.TimeoutExpired):
                pass
            self._holding = None
        if on and sys.platform != "win32":
            self._hold(screen)
        log.info("the computer %s", "stays awake, and its screen on" if screen else "stays awake" if on else "may sleep again")

    def _hold(self, screen: bool) -> None:
        """The desktops of Linux have no common way. Each of these programs holds the wish as long as the program it starts runs, which ends with us, also in a crash."""
        until_we_end = ["tail", f"--pid={os.getpid()}", "-f", "/dev/null"]
        for program in (["gnome-session-inhibit", "--inhibit", "suspend:idle" if screen else "suspend", "--reason", WHY], ["kde-inhibit", "--power", *(["--screenSaver"] if screen else [])],
                        ["systemd-inhibit", "--what=idle:sleep", "--who=EchoSub", f"--why={WHY}"]):
            if shutil.which(program[0]):
                env = {k: v for k, v in os.environ.items() if not k.startswith("LD_")}
                try:
                    self._holding = subprocess.Popen([*program, *until_we_end], start_new_session=True, env=env, stdin=subprocess.DEVNULL,
                                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return
                except OSError as e:
                    log.warning("%s does not work: %s", program[0], e)
        log.warning("nothing here can keep the computer awake")
