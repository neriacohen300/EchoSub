"""Shows the version, looks for a newer one when asked, and downloads it."""

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from .. import __version__, updates
from ..transcribe.download import DownloadError
from .download import DownloadDialog, size

log = logging.getLogger(__name__)


class UpdateRow(QWidget):
    """After a download, `setup` is the installer to run once EchoSub has ended, and `close` is called. `unsaved()`: is there a transcript to lose?"""

    def __init__(self, folder: Path, close: Callable[[], object], unsaved: Callable[[], bool] = lambda: False):
        super().__init__()
        self._folder, self._close, self._unsaved = folder, close, unsaved
        self._thread: threading.Thread | None = None
        self._result: updates.Update | str | None = None  # a newer version, what went wrong, or neither
        self.setup: Path | None = None
        self.text = QLabel(f"Version {__version__}", objectName="note", wordWrap=True, openExternalLinks=True)
        self.button = QPushButton("Check for updates")
        self.button.setToolTip("Asks github.com for the newest version. EchoSub never does this by itself.")
        self.button.clicked.connect(self._look)
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(self.text, 1)
        line.addWidget(self.button)
        self._timer = QTimer(self, interval=100)
        self._timer.timeout.connect(self._poll)

    def _look(self) -> None:
        self.button.setEnabled(False)
        self.text.setText("Asking GitHub…")
        self._thread = threading.Thread(target=self._ask, name="updates", daemon=True)
        self._thread.start()
        self._timer.start()

    def _ask(self) -> None:
        try:
            self._result = updates.newest(self._folder)
        except DownloadError as e:
            self._result = str(e)
        except Exception:
            log.exception("looking for updates failed")
            self._result = "Looking for a new version failed. Details are in the log."

    def _poll(self) -> None:
        if self._thread.is_alive():
            return
        self._timer.stop()
        self.button.setEnabled(True)
        found = self._result
        if found is None:
            self.text.setText(f"Version {__version__} is the newest.")
        elif isinstance(found, str):
            self.text.setText(found)
        else:
            self.text.setText(f'Version {found.version} is available. <a style="color:#7aa7ff" href="{updates.PAGE}">What is new</a>')
            if updates.installed():
                self._offer(found)

    def _offer(self, found: updates.Update) -> None:
        text = (f"EchoSub {found.version} is available. You have {__version__}. The download is {size(found.file.size)} from github.com."
                "\n\nAfter it, EchoSub closes, installs the new version and opens again. Models and settings stay.")
        if self._unsaved():
            text += "\n\nThe transcript is lost when EchoSub closes. To keep it, choose Not now and save it first."
        if DownloadDialog([found.file], self._folder, text=text, go="Update now", parent=self.window()).exec():
            self.setup = found.file.path
            self._close()
