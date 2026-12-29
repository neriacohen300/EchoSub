"""Shows what was said, with times, to read, search, copy or save."""

from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QTextEdit, QVBoxLayout, QWidget

from ..languages import RIGHT_TO_LEFT
from ..subtitles import export
from ..subtitles.model import Cue
from ..subtitles.transcript import Recording, Transcript, dated_name
from .style import MUTED

REFRESH_MS = 500
KINDS = (("Subtitles (*.srt)", ".srt"), ("Web subtitles (*.vtt)", ".vtt"), ("Text (*.txt)", ".txt"))
MEDIA = "Video and sound (*.mp4 *.mkv *.webm *.mov *.avi *.wmv *.m4v *.ts *.mpg *.mp3 *.m4a *.wav *.flac *.ogg *.opus *.aac *.wma);;All files (*)"
NOTE = "Kept until you clear it or close EchoSub. Nothing is written to a file unless you save it."


def file_name(recording: Recording) -> str:
    if recording.file:  # so that players find the subtitles of a video
        return recording.file.stem
    return dated_name(recording)


class TranscriptPage(QWidget):
    files_chosen = Signal(list)  # subtitles are wanted for these paths
    stop_file = Signal()

    def __init__(self, transcript: Transcript):
        super().__init__()
        self._transcript = transcript
        self._shown: Recording | None = None
        self._version: tuple[int, ...] | None = None
        self._rows: list[Cue] = []
        self._folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        self.choice = QComboBox(accessibleName="Recording")
        self.choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)  # titles of videos can be long
        self.choice.setMinimumContentsLength(20)
        self.choice.currentIndexChanged.connect(self._chosen)
        self.search = QLineEdit(placeholderText="Search (Ctrl+F)", accessibleName="Search the transcript", clearButtonEnabled=True)
        self.search.textChanged.connect(lambda: self._find(from_start=True))
        self.search.returnPressed.connect(self._find)
        QShortcut(QKeySequence.StandardKey.Find, self, activated=self._to_search)
        self.found = QLabel(objectName="note")
        self.text = QTextEdit(readOnly=True, accessibleName="Transcript")
        self.text.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sideways = self.text.horizontalScrollBar()
        sideways.rangeChanged.connect(lambda: sideways.setMaximum(0))  # Qt takes the indent of Hebrew lines for extra width
        self.text.setPlaceholderText("What is said appears here once subtitles run.")
        self.text.document().setDocumentMargin(10)
        self.from_file = QPushButton("Subtitles for files…", toolTip="Makes subtitles for video or sound files on this PC, without playing them. You can also drop files on this window")
        self.from_file.clicked.connect(self._ask_file)
        self.progress = QProgressBar(maximum=100, textVisible=False, accessibleName="Progress of the file")
        self.progress_text = QLabel(wordWrap=True)
        self.stop = QPushButton("Stop")
        self.stop.clicked.connect(self.stop_file)
        self.copy = QPushButton("Copy all")
        self.copy.clicked.connect(self._copy)
        self.save = QPushButton("Save as…")
        self.save.clicked.connect(self._save)
        self.save_beside = QPushButton("Save beside files", toolTip="Saves the subtitles of each file as SRT in the folder of that file, where most players find them. Nothing is replaced")
        self.save_beside.clicked.connect(self._save_beside)
        self._beside: dict[int, tuple[Recording, tuple[int, ...]]] = {}  # by id of the recording: what was saved in this way
        self.clear = QPushButton("Clear")
        self.clear.clicked.connect(self._clear)
        self._usual = NOTE
        self.note = QLabel(NOTE, objectName="note", wordWrap=True)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        for b in (self.copy, self.save, self.save_beside, self.clear):
            buttons.addWidget(b)
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 16, 16, 16)
        box.setSpacing(10)
        above = QHBoxLayout()
        above.setSpacing(8)
        above.addWidget(self.progress_text, 1)
        above.addWidget(self.stop)
        above.addWidget(self.from_file)
        box.addLayout(above)
        box.addWidget(self.progress)
        self.show_progress(None)
        box.addWidget(self.choice)
        looking = QHBoxLayout()
        looking.setSpacing(8)
        looking.addWidget(self.search, 1)
        looking.addWidget(self.found)
        box.addLayout(looking)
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
                self.choice.addItem(self._label(r), id(r))
            at = next((i for i, r in enumerate(recordings) if r is self._shown and not newest), len(recordings) - 1)
            self.choice.setCurrentIndex(at)
            self.choice.blockSignals(False)
            self._shown = recordings[at] if recordings else None
            self._version = None
        for i, r in enumerate(recordings):  # the title of a video can come later
            if self.choice.itemText(i) != self._label(r):
                self.choice.setItemText(i, self._label(r))
        self.choice.setVisible(len(recordings) > 1)
        version = self._shown.version if self._shown else ()
        if version != self._version:
            self._version = version
            self._show_rows(self._shown.cues() if self._shown else [])
        for b in (self.copy, self.save, self.clear):
            b.setEnabled(bool(self._rows))
        of_files = [r for r in recordings if r.file]
        self.save_beside.setVisible(bool(of_files))
        self.save_beside.setEnabled(self.progress.isHidden() and any(self._not_beside(r) for r in of_files))

    @staticmethod
    def _label(r: Recording) -> str:
        return f"{r.began:%H:%M}\u2003\u2068{r.title}\u2069"

    def _ask_file(self) -> None:
        chosen, _ = QFileDialog.getOpenFileNames(self, "Subtitles for files", self._folder, MEDIA)
        if chosen:
            self.files_chosen.emit([Path(c) for c in chosen])

    def show_progress(self, share: float | None, text: str = "") -> None:
        """`share`: from 0 to 1, or None if no file is being read. The text may stay after it."""
        self.progress.setVisible(share is not None)
        self.stop.setVisible(share is not None)
        self.from_file.setVisible(share is None)
        self.progress.setValue(round(100 * (share or 0)))
        self.progress_text.setText(text)

    def _to_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def _find(self, from_start: bool = False) -> None:
        """Marks the next place, and goes on from the top after the last one."""
        wanted = self.search.text().strip()
        cursor = self.text.textCursor()
        if from_start or not wanted:
            cursor.setPosition(cursor.selectionStart())
            self.text.setTextCursor(cursor)
        there = bool(wanted) and self.text.find(wanted)
        if wanted and not there:
            self.text.moveCursor(QTextCursor.MoveOperation.Start)
            there = self.text.find(wanted)
        count = self.text.toPlainText().casefold().count(wanted.casefold()) if wanted else 0
        self.found.setText("" if not wanted else f"{count} found" if there else "Not found")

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

    def _write(self, cursor: QTextCursor, c: Cue) -> None:
        stamp, row = f"{export.short_stamp(c.start)}\u2003", QTextBlockFormat()
        behind_stamp = self.text.fontMetrics().horizontalAdvance(stamp)
        to_left = c.language in RIGHT_TO_LEFT
        (row.setRightMargin if to_left else row.setLeftMargin)(behind_stamp)
        row.setTextIndent(-behind_stamp)
        row.setLayoutDirection(Qt.LayoutDirection.RightToLeft if to_left else Qt.LayoutDirection.LeftToRight)
        row.setBottomMargin(6)
        cursor.setBlockFormat(row)
        quiet, plain = QTextCharFormat(), QTextCharFormat()
        quiet.setForeground(MUTED)
        cursor.insertText(stamp, quiet)
        if c.original:
            # Marks that give the line its own direction; without them its full stop lands on the wrong side
            cursor.insertText(f"\u2068{c.original}\u2069\u2028", quiet)
        cursor.insertText(export.one_line(c), plain)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(export.txt(self._shown.cues()))
        self._say("Copied.")

    def _save(self) -> None:
        shown = self._shown
        name = file_name(shown) + ".srt"
        chosen, kind = QFileDialog.getSaveFileName(self, "Save transcript", str((shown.file.parent if shown.file else Path(self._folder)) / name), ";;".join(k for k, _ in KINDS))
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

    def _not_beside(self, r: Recording) -> bool:
        return id(r) not in self._beside or self._beside[id(r)][1] != r.version

    def _save_beside(self) -> None:
        saved, failed = [], []
        for r in self._transcript.recordings:
            if r.file and self._not_beside(r) and (cues := r.cues()):
                path, n = r.file.with_suffix(".srt"), 2
                while path.exists():
                    path, n = r.file.with_name(f"{r.file.stem} ({n}).srt"), n + 1
                try:
                    export.save(cues, path)
                    self._beside[id(r)] = r, r.version
                    saved.append(path.name)
                except OSError as e:
                    failed.append(f"{path}: {e.strerror or e}")
        self.refresh()
        if saved:
            self._say(f"Saved as {saved[0]}." if len(saved) == 1 else f"Saved {len(saved)} files, each beside its video or recording.")
        if failed:
            QMessageBox.warning(self, "EchoSub", "These could not be saved:\n\n" + "\n".join(failed))

    def _clear(self) -> None:
        question = "Clear the whole transcript? What was not saved is lost."
        if QMessageBox.question(self, "EchoSub", question) == QMessageBox.StandardButton.Yes:
            self._transcript.clear()
            self.refresh()

    def _say(self, text: str) -> None:
        self.note.setText(text)
        QTimer.singleShot(5000, self.note, lambda: self.note.setText(self._usual))

    def explain(self, text: str = NOTE) -> None:
        """What is below the transcript when there is nothing else to say."""
        if text != self._usual:
            self._usual = text
            self.note.setText(text)
