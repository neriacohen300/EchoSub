"""Shows what was said, with times, to read, copy or save."""

from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QWidget

from ..languages import RIGHT_TO_LEFT
from ..subtitles import export
from ..subtitles.model import Cue
from ..subtitles.transcript import Recording, Transcript
from .style import MUTED, STYLE, dark_palette

REFRESH_MS = 500
KINDS = (("Subtitles (*.srt)", ".srt"), ("Web subtitles (*.vtt)", ".vtt"), ("Text (*.txt)", ".txt"))
NOTE = "Kept until you clear it or close EchoSub. Nothing is written to a file unless you save it."


class TranscriptWindow(QWidget):
    def __init__(self, transcript: Transcript):
        super().__init__()
        self._transcript = transcript
        self._shown: Recording | None = None
        self._version: tuple[int, ...] | None = None
        self._rows: list[Cue] = []
        self._folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        self.setWindowTitle("EchoSub transcript")
        self.setPalette(dark_palette())
        self.setStyleSheet(STYLE)
        self.resize(560, 640)
        self.choice = QComboBox(accessibleName="Recording")
        self.choice.currentIndexChanged.connect(self._chosen)
        self.text = QTextEdit(readOnly=True, accessibleName="Transcript")
        self.text.setPlaceholderText("What is said appears here once subtitles run.")
        self.text.document().setDocumentMargin(10)
        self.copy = QPushButton("Copy all")
        self.copy.clicked.connect(self._copy)
        self.save = QPushButton("Save as…")
        self.save.clicked.connect(self._save)
        self.clear = QPushButton("Clear")
        self.clear.clicked.connect(self._clear)
        self.note = QLabel(NOTE, objectName="note", wordWrap=True)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        for b in (self.copy, self.save, self.clear):
            buttons.addWidget(b)
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 16, 16, 16)
        box.setSpacing(10)
        box.addWidget(self.choice)
        box.addWidget(self.text, 1)
        box.addLayout(buttons)
        box.addWidget(self.note)
        self._timer = QTimer(self, interval=REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, event) -> None:
        self.refresh()
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def refresh(self) -> None:
        recordings = self._transcript.recordings
        if [self.choice.itemData(i) for i in range(self.choice.count())] != [id(r) for r in recordings]:
            newest = self._shown is None or self.choice.currentIndex() == self.choice.count() - 1
            self.choice.blockSignals(True)
            self.choice.clear()
            for r in recordings:
                self.choice.addItem(f"{r.title}, {r.began:%H:%M}", id(r))
            at = next((i for i, r in enumerate(recordings) if r is self._shown and not newest), len(recordings) - 1)
            self.choice.setCurrentIndex(at)
            self.choice.blockSignals(False)
            self._shown = recordings[at] if recordings else None
            self._version = None
        self.choice.setVisible(len(recordings) > 1)
        version = self._shown.version if self._shown else ()
        if version != self._version:
            self._version = version
            self._show_rows(self._shown.cues() if self._shown else [])
        for b in (self.copy, self.save, self.clear):
            b.setEnabled(bool(self._rows))

    def _chosen(self, at: int) -> None:
        self._shown, self._version = self._transcript.recordings[at], None
        self.refresh()

    def _show_rows(self, rows: list[Cue]) -> None:
        """Replaces only what changed, near the end, so that a selection further up and the place being read stay."""
        same = next((i for i, (a, b) in enumerate(zip(self._rows, rows)) if a != b), min(len(self._rows), len(rows)))
        bar = self.text.verticalScrollBar()
        at, follow = bar.value(), bar.value() >= bar.maximum() - 4
        document = self.text.document()
        cursor = QTextCursor(document)
        cursor.beginEditBlock()
        if same < len(self._rows):
            cursor.setPosition(document.findBlockByNumber(same).position())
            cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        else:
            cursor.movePosition(QTextCursor.MoveOperation.End)
        for i, c in enumerate(rows[same:], same):
            if i and cursor.position() != cursor.block().position():
                cursor.insertBlock()
            self._write(cursor, c)
        if same == len(rows) and same and not cursor.block().text():
            cursor.deletePreviousChar()  # the empty line that removing left behind
        cursor.endEditBlock()
        self._rows = rows
        bar.setValue(bar.maximum() if follow else at)

    @staticmethod
    def _write(cursor: QTextCursor, c: Cue) -> None:
        row = QTextBlockFormat()
        row.setLayoutDirection(Qt.LayoutDirection.RightToLeft if c.language in RIGHT_TO_LEFT else Qt.LayoutDirection.LeftToRight)
        row.setBottomMargin(6)
        cursor.setBlockFormat(row)
        quiet, plain = QTextCharFormat(), QTextCharFormat()
        quiet.setForeground(MUTED)
        cursor.insertText(f"{export.short_stamp(c.start)}\u2003", quiet)
        if c.original:
            # Marks that give the line its own direction; without them its full stop lands on the wrong side
            cursor.insertText(f"\u2068{c.original}\u2069\u2028", quiet)
        cursor.insertText(export.one_line(c), plain)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(export.txt(self._shown.cues()))
        self._say("Copied.")

    def _save(self) -> None:
        shown = self._shown
        name = f"EchoSub {shown.began:%Y-%m-%d %H.%M}.srt"
        chosen, kind = QFileDialog.getSaveFileName(self, "Save transcript", str(Path(self._folder) / name), ";;".join(k for k, _ in KINDS))
        if not chosen:
            return
        path = Path(chosen)
        if path.suffix.lower() not in export.FORMATS:
            path = path.with_name(path.name + dict(KINDS).get(kind, ".srt"))
        self.save_to(path, shown)

    def save_to(self, path: Path, recording: Recording) -> None:
        self._folder = str(path.parent)
        try:
            export.save(recording.cues(), path)
        except OSError as e:
            QMessageBox.warning(self, "EchoSub", f"The transcript could not be saved to\n{path}\n\n{e.strerror or e}")
            return
        self._say(f"Saved as {path.name}.")

    def _clear(self) -> None:
        question = "Clear the whole transcript? What was not saved is lost."
        if QMessageBox.question(self, "EchoSub", question) == QMessageBox.StandardButton.Yes:
            self._transcript.clear()
            self.refresh()

    def _say(self, text: str) -> None:
        self.note.setText(text)
        QTimer.singleShot(5000, self.note, lambda: self.note.setText(NOTE))
