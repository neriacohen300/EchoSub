"""Lets the user describe a problem and gather what helps to find its cause. The user sees everything and sends it themselves."""

import logging
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QStandardPaths, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from .. import report
from ..texts import tr
from .style import STYLE, dark_palette

log = logging.getLogger(__name__)


def screens() -> str:
    return ", ".join(f"{s.size().width()} x {s.size().height()} at {s.devicePixelRatio():.0%}" for s in QGuiApplication.screens())


class ReportDialog(QDialog):
    """`make()` gives the technical details; it runs on a thread of its own."""

    def __init__(self, make: Callable[[], str], parent: QWidget | None = None):
        super().__init__(parent)
        self._make, self._details = make, None
        self.setWindowTitle(tr("Report a problem"))
        self.setPalette(dark_palette())
        self.setStyleSheet(STYLE)
        self.what = QPlainTextEdit(placeholderText=tr("For example: subtitles stopped after some minutes of a YouTube video."), accessibleName=tr("What went wrong"),
                                   tabChangesFocus=True)
        self.what.setMinimumHeight(50)
        self.what.setMaximumHeight(90)
        self.details = QPlainTextEdit(tr("Collecting…"), accessibleName=tr("Technical details"), tabChangesFocus=True, readOnly=True)
        self.details.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.details.setMinimumHeight(80)
        self.message = QLabel(objectName="note", wordWrap=True)
        self.copy = QPushButton(tr("Copy"), autoDefault=False)
        self.copy.clicked.connect(self._copy)
        self.save = QPushButton(tr("Save as file…"), autoDefault=False)
        self.save.clicked.connect(self._save)
        self.github = QPushButton(tr("Copy and open GitHub"), objectName="start", autoDefault=False)
        self.github.clicked.connect(self._open)
        buttons = QHBoxLayout()
        buttons.addWidget(self.copy)
        buttons.addWidget(self.save)
        buttons.addWidget(self.github, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(10)
        layout.addWidget(QLabel(tr("What went wrong, and what were you doing?")))
        layout.addWidget(self.what)
        layout.addWidget(QLabel(tr("These technical details help to find the cause. Read them, and change or delete what you do not want to share.")))
        layout.addWidget(self.details, 1)
        layout.addWidget(QLabel(tr("EchoSub sends nothing by itself. It left out what was said, the names you typed, your code and your user name. "
                                "What you post on GitHub can be read by everyone, and needs a GitHub account."), objectName="note", wordWrap=True))
        layout.addWidget(self.message)
        layout.addLayout(buttons)
        room = self.screen().availableGeometry()
        self.resize(min(660, room.width() - 40), min(600, room.height() - 60))  # its title bar and edges need room too
        self._ready(False)
        self._thread = threading.Thread(target=self._collect, name="report", daemon=True)
        self._thread.start()
        self._timer = QTimer(self, interval=100)
        self._timer.timeout.connect(self._look)
        self._timer.start()

    def _collect(self) -> None:
        try:
            self._details = self._make()
        except Exception:
            log.exception("collecting a report failed")
            self._details = tr("The details could not be collected. Please describe your PC and what happened.")

    def _look(self) -> None:
        if self._details is not None:
            self._timer.stop()
            self.details.setPlainText(self._details)
            self.details.setReadOnly(False)
            self._ready(True)

    def _ready(self, ready: bool) -> None:
        for button in (self.copy, self.save, self.github):
            button.setEnabled(ready)

    def text(self) -> str:
        """As GitHub shows it well; readable as plain text too."""
        return f"{self.what.toPlainText().strip() or '(no description)'}\n\n```text\n{self.details.toPlainText().strip()}\n```\n"

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.text())
        self.message.setText(tr("Copied."))

    def _save(self) -> None:
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        name, _ = QFileDialog.getSaveFileName(self, tr("Save the report"), str(Path(folder) / f"EchoSub report {datetime.now():%Y-%m-%d %H.%M}.txt"), tr("Text (*.txt)"))
        if not name:
            return
        try:
            Path(name).write_text(self.text(), encoding="utf-8")
            self.message.setText(tr("Saved as {name}", name=name))
        except OSError as e:
            self.message.setText(tr("The file could not be saved: {strerror}", strerror=e.strerror))

    def _open(self) -> None:
        self._copy()
        QDesktopServices.openUrl(QUrl(report.PAGE))
        self.message.setText(tr("Copied. Paste it into the page that opens in your browser. Nothing is public before you submit it there."))
