"""Shows the version, looks for a newer one when asked, and downloads it."""

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from .. import __version__, updates
from ..texts import tr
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
        self.text = QLabel(tr("Version {current}", current=__version__), objectName="note", wordWrap=True, openExternalLinks=True)
        self.button = QPushButton(tr("Check for updates"))
        self.button.setToolTip(tr("Asks github.com for the newest version. EchoSub never does this by itself."))
        self.button.clicked.connect(self._look)
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(self.text, 1)
        line.addWidget(self.button)
        self._timer = QTimer(self, interval=100)
        self._timer.timeout.connect(self._poll)

    def _look(self) -> None:
        self.button.setEnabled(False)
        self.text.setText(tr("Asking GitHub…"))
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
            self._result = tr("Looking for a new version failed. Details are in the log.")

    def _poll(self) -> None:
        if self._thread.is_alive():
            return
        self._timer.stop()
        self.button.setEnabled(True)
        found = self._result
        if found is None:
            self.text.setText(tr("Version {current} is the newest.", current=__version__))
        elif isinstance(found, str):
            self.text.setText(found)
        else:
            self.text.setText(tr("Version {version} is available.", version=found.version) + f' <a style="color:#7aa7ff" href="{updates.PAGE}">{tr("What is new")}</a>')
            if updates.installed():
                self._offer(found)

    def _offer(self, found: updates.Update) -> None:
        text = (tr("EchoSub {version} is available. You have {current}. The download is {size} from github.com.\n\nAfter it, EchoSub closes, installs the new version and opens again. Models and settings stay.", version=found.version, current=__version__, size=size(found.file.size)))
        if self._unsaved():
            text += tr("\n\nThe transcript is lost when EchoSub closes. To keep it, choose Not now and save it first.")
        if DownloadDialog([found.file], self._folder, text=text, go=tr("Update now"), parent=self.window()).exec():
            self.setup = found.file.path
            self._close()
