"""Asks before downloading the speech models, and shows how far the download is."""

import logging
import threading
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from ..texts import tr
from ..transcribe.download import DownloadError, File, arrived, fetch
from .style import STYLE, dark_palette

log = logging.getLogger(__name__)


def size(count: float) -> str:
    return f"{count / 1e9:.1f} GB" if count >= 1e8 else f"{max(0.1, count / 1e6):.1f} MB"


class DownloadDialog(QDialog):
    """`exec()` is true once every file is there. Nothing is contacted before the user presses Download."""

    def __init__(self, files: list[File], folder: Path, get=fetch, what: str = tr("its speech models"), parent=None,
                 text: str = "", go: str = tr("Download")):
        super().__init__(parent)
        self._files, self._get = files, get
        self._total, self._done = sum(f.size for f in files), sum(map(arrived, files))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._result: bool | str | None = None  # finished, stopped (False), or what went wrong
        self.setWindowTitle("EchoSub")
        self.setPalette(dark_palette())
        self.setStyleSheet(STYLE)
        left = self._total - self._done
        hosts = tr(" and ").join(dict.fromkeys(urlsplit(f.url).hostname for f in files))
        self.text = QLabel(text or tr("EchoSub needs {what}. This is downloaded once: {size} from {hosts}.\n\nAfter that, EchoSub works without the internet, and what you listen to never leaves this PC.", what=what, size=size(left), hosts=hosts), wordWrap=True)
        self.place = QLabel(tr("They are saved in {folder}", folder=folder), objectName="note", wordWrap=True)
        self.place.setVisible(not text)
        self.bar = QProgressBar(maximum=1000)
        self.bar.hide()
        self.status = QLabel(wordWrap=True, objectName="status")
        self.status.hide()
        self.go = QPushButton(go, objectName="start", default=True)
        self.go.clicked.connect(self._begin)
        self.cancel = QPushButton(tr("Not now"))
        self.cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.go, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        for widget in (self.text, self.place, self.status, self.bar):
            layout.addWidget(widget)
        layout.addLayout(buttons)
        self.setMinimumWidth(420)
        self._timer = QTimer(self, interval=100)
        self._timer.timeout.connect(self.refresh)

    def _begin(self) -> None:
        self._stop.clear()
        self._result = None
        self._thread = threading.Thread(target=self._run, name="download", daemon=True)
        self._thread.start()
        self.go.setEnabled(False)
        self.go.setText(tr("Downloading…"))
        self.cancel.setText(tr("Stop"))
        self.bar.show()
        self.status.show()
        self._timer.start()
        self.refresh()

    def _run(self) -> None:
        try:
            self._result = self._get(self._files, self._progress, self._stop.is_set)
        except DownloadError as e:
            self._result = str(e)
        except Exception:
            log.exception("the download stopped unexpectedly")
            self._result = tr("The download stopped because of an internal error. Details are in the log.")

    def _progress(self, done: int) -> None:
        self._done = done

    def refresh(self) -> None:
        self.bar.setValue(int(1000 * self._done / self._total))
        failed = isinstance(self._result, str)
        checking = self._result is None and self._done >= self._total
        self.status.setText(self._result if failed else tr("Checking the files…") if checking else tr("{done} of {total}", done=size(self._done), total=size(self._total)))
        if self.status.property("failed") != failed:
            self.status.setProperty("failed", failed)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)
        if self._result is True:
            self._timer.stop()
            self.accept()
        elif failed:
            self._timer.stop()
            self.go.setEnabled(True)
            self.go.setText(tr("Try again"))
            self.cancel.setText(tr("Not now"))

    def reject(self) -> None:
        """What has arrived is kept, so the next start goes on from there."""
        self._stop.set()
        self._timer.stop()
        if self._thread:
            self.hide()
            self._thread.join(25)  # on a dead connection, one read takes 20 s
        super().reject()
