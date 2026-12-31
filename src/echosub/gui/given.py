"""Subtitles from a file in place of those EchoSub makes: choose or search one, and put it where it belongs."""

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QStringListModel, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDoubleSpinBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)

from .. import opensubtitles
from ..languages import NAMES
from ..modes import fit
from ..opensubtitles import Found, OpenSubtitles, Problem, SignInNeeded
from ..subtitles.export import short_stamp
from ..subtitles.given import Given
from ..subtitles.load import ENDINGS, Script, Unusable, decode, parse, read
from ..texts import aligned, tr
from .parts import Row, Tick
from .style import STYLE, dark_palette

log = logging.getLogger(__name__)

FILES = tr("Subtitles (*.srt *.vtt *.ass *.ssa *.sub);;All files (*)")
CREDIT = tr('Subtitles provided by <a href="https://opensubtitles.com">OpenSubtitles.com</a>')
STEP_LATER = 0.5  # s
MOST_LATER = 7200.0
REFRESH_MS = 300


def look(dialog: QDialog, title: str) -> None:
    dialog.setWindowTitle(title)
    dialog.setPalette(dark_palette())
    dialog.setStyleSheet(STYLE)


class SearchDialog(QDialog):
    """Asks OpenSubtitles on a thread of its own. `chosen` has the subtitles."""

    chosen = Signal(object)
    _answered = Signal(object)

    def __init__(self, service: OpenSubtitles, words: str, language: str, parent: QWidget | None = None):
        super().__init__(parent)
        look(self, tr("Search OpenSubtitles"))
        self._service, self._busy, self._wanted = service, False, None
        self.words = QLineEdit(words, placeholderText=tr("Name of the film, or of the series with S01E02"), accessibleName=tr("What to search for"))
        self.go = QPushButton(tr("Search"), objectName="start", default=True)
        self.go.clicked.connect(self.search)
        from .control import filled, language_items

        self.language = filled([(tr("Any language"), ""), *language_items(NAMES)], language)
        self.results = QListWidget(accessibleName=tr("Found subtitles"))
        self.results.itemActivated.connect(lambda _: self.fetch())
        self.results.currentRowChanged.connect(lambda _: self._enable())
        self.take = QPushButton(tr("Use these subtitles"), autoDefault=False)
        self.take.clicked.connect(self.fetch)
        self.message = QLabel(tr("Only what you type here is sent to OpenSubtitles.com, and only when you press Search."), objectName="note", wordWrap=True)
        self.user = QLineEdit(placeholderText=tr("User name"), accessibleName=tr("User name"))
        self.password = QLineEdit(placeholderText=tr("Password"), accessibleName=tr("Password"), echoMode=QLineEdit.EchoMode.Password)
        self.enter = QPushButton(tr("Sign in"), autoDefault=False)
        self.enter.clicked.connect(self.sign_in)
        self.account = QWidget()
        line = QHBoxLayout(self.account)
        line.setContentsMargins(0, 0, 0, 0)
        for part in (self.user, self.password, self.enter):
            line.addWidget(part)
        self.account.hide()
        credit = QLabel(CREDIT.replace("<a ", '<a style="color: #8ab4f8" '), objectName="note", openExternalLinks=True)
        top = QHBoxLayout()
        top.addWidget(self.words, 1)
        top.addWidget(self.language)
        top.addWidget(self.go)
        bottom = QHBoxLayout()
        bottom.addWidget(credit, 1)
        bottom.addWidget(self.take)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 20, 20, 16)
        box.setSpacing(10)
        box.addLayout(top)
        box.addWidget(self.results, 1)
        box.addWidget(self.message)
        box.addWidget(self.account)
        box.addLayout(bottom)
        self.resize(680, 480)
        self._answered.connect(self._take)
        self._enable()

    def _ask(self, work: Callable[[], object]) -> None:
        if self._busy:
            return
        self._busy = True
        self._enable()

        def run() -> None:
            try:
                answer = work()
            except Problem as e:
                answer = e
            except Exception:
                log.exception("OpenSubtitles")
                answer = Problem(tr("This did not work because of an internal error. Details are in the log."))
            try:
                self._answered.emit(answer)
            except RuntimeError:  # the window is gone
                pass

        threading.Thread(target=run, name="opensubtitles", daemon=True).start()

    def _enable(self) -> None:
        self.go.setEnabled(not self._busy)
        self.enter.setEnabled(not self._busy)
        self.take.setEnabled(not self._busy and self.results.currentRow() >= 0)

    def search(self) -> None:
        if words := self.words.text().strip():
            self.message.setText(tr("Searching…"))
            language = self.language.currentData()
            self._ask(lambda: self._service.search(words, language))

    def fetch(self) -> None:
        item = self.results.currentItem()
        if item and not self._busy:
            self._wanted = item.data(Qt.ItemDataRole.UserRole)
            self._get()

    def _get(self) -> None:
        found: Found = self._wanted
        self.message.setText(tr("Fetching the subtitles…"))

        def work() -> Script:
            cues = parse(decode(self._service.fetch(found)))
            if not cues:
                raise Problem(tr("There are no subtitles in this file that EchoSub can read."))
            return Script(found.name or found.title, cues, cues[0].language)

        self._ask(work)

    def sign_in(self) -> None:
        user, password = self.user.text().strip(), self.password.text()
        self.password.clear()
        if user and password:
            self.message.setText(tr("Signing in…"))
            self._ask(lambda: self._service.sign_in(user, password))

    def _take(self, answer) -> None:
        self._busy = False
        if isinstance(answer, SignInNeeded):
            self.message.setText(f"{answer} " + tr("EchoSub does not keep your password. You stay signed in until you close EchoSub, for a day at most."))
            self.account.show()
            self.user.setFocus()
        elif isinstance(answer, Problem):
            self.message.setText(str(answer))
        elif isinstance(answer, Script):
            self.chosen.emit(answer)
            self.accept()
        elif isinstance(answer, list):
            self._show(answer)
        else:  # signed in
            self.account.hide()
            self._enable()
            if self._wanted:
                return self._get()
        self._enable()

    def _show(self, found: list[Found]) -> None:
        self.results.clear()
        for f in found:
            extras = [NAMES.get(f.language.split("-")[0], f.language), *([tr("translated by a machine")] if f.machine else []), *([tr("also describes sounds")] if f.deaf else []),
                      tr("fetched {count} times", count=f"{f.downloads:,}")]
            item = QListWidgetItem(f"{f.title}\n{f.name}\n{', '.join(extras)}")
            item.setData(Qt.ItemDataRole.UserRole, f)
            self.results.addItem(item)
        self.message.setText(tr("Choose the one whose name is most like your video. EchoSub corrects its times.") if found else tr("Nothing was found. Try fewer words, or any language."))


class GivenDialog(QDialog):
    """Stays open beside the video. `fitting(script, video)` makes a Fit, or None if a model is missing. `translator()` gets the model that compares two
    languages, and is false if it is not wanted. `running()`: do subtitles run? `about()`: the name of what is watched, to search for."""

    changed = Signal()

    def __init__(self, given: Given, service: OpenSubtitles, fitting, translator: Callable[[str], bool], running: Callable[[], bool], about: Callable[[], str], language: str, parent: QWidget | None = None):
        super().__init__(parent)
        look(self, tr("Subtitles from a file"))
        self._given, self._service, self._fitting, self._translator, self._running, self._about, self._language = given, service, fitting, translator, running, about, language
        self._fit, self._video, self.search = None, None, None
        self.name = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        self.open_file = QPushButton(tr("Open a file…"), autoDefault=False)
        self.open_file.clicked.connect(self._choose)
        self.online = QPushButton(tr("Search OpenSubtitles…"), autoDefault=False)
        self.online.clicked.connect(self._search)
        self.remove = QPushButton(tr("Remove"), autoDefault=False)
        self.remove.clicked.connect(lambda: self.use(None))
        self.state = QLabel(objectName="note", wordWrap=True)
        self.get_model = QPushButton(tr("Download the translator…"), autoDefault=False)
        self.get_model.clicked.connect(self._get_model)
        self.get_model.hide()
        self.listen = Tick(checked=given.listen)
        self.listen.toggled.connect(self._listen_changed)
        self.later = QDoubleSpinBox(minimum=-MOST_LATER, maximum=MOST_LATER, singleStep=STEP_LATER, decimals=1, value=given.later, suffix=tr(" s"))
        self.later.valueChanged.connect(self._later_changed)
        self.model = QStringListModel()
        self.lines = QListView(accessibleName=tr("Lines of the file"), uniformItemSizes=True)
        self.lines.setModel(self.model)
        self.lines.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.here = QPushButton(tr("I hear this line now"), autoDefault=False)
        self.here.clicked.connect(self._here)
        self.lines.doubleClicked.connect(lambda _: self._here())
        self.fit = QPushButton(tr("Fit to a video file…"), autoDefault=False, toolTip=tr("Listens to a few short places of a video on this computer, and saves the subtitles beside it with the right times, for any player."))
        self.fit.clicked.connect(self._fit_or_stop)
        self.message = QLabel(objectName="note", wordWrap=True)
        top, bottom = QHBoxLayout(), QHBoxLayout()
        for part in (self.open_file, self.online, self.remove):
            top.addWidget(part)
        top.addStretch(1)
        bottom.addWidget(self.here)
        bottom.addStretch(1)
        bottom.addWidget(self.fit)
        self._parts = QWidget()
        inner = QVBoxLayout(self._parts)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        inner.addWidget(self.state)
        inner.addWidget(self.get_model, 0, Qt.AlignmentFlag.AlignLeading)
        inner.addWidget(Row(tr("Find the right place by &listening"), self.listen, tr("Compares the words that are spoken with the file. Off: the file counts from the beginning of the video, or from the line you choose below.")))
        inner.addWidget(Row(tr("Show them &later by"), self.later, tr("Negative: earlier")))
        inner.addWidget(self.lines, 1)
        inner.addLayout(bottom)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 20, 20, 16)
        box.setSpacing(10)
        box.addWidget(self.name)
        box.addLayout(top)
        box.addWidget(self._parts, 1)
        box.addWidget(self.message)
        self.resize(560, 560)
        self._timer = QTimer(self, interval=REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self._show()

    def use(self, script: Script | None) -> None:
        self._given.use(script)
        self.message.clear()
        self._show()
        self.changed.emit()

    def _show(self) -> None:
        script = self._given.script
        self.name.setText(script.title if script else tr("No file is chosen. EchoSub shows what it hears."))
        self.remove.setEnabled(script is not None)
        self._parts.setVisible(script is not None)
        self.model.setStringList([f"{short_stamp(c.start)}   {c.text.replace(chr(10), ' / ')}" for c in script.cues] if script else [])
        self.later.blockSignals(True)
        self.later.setValue(self._given.later)
        self.later.blockSignals(False)
        self.refresh()

    def read(self, path: Path) -> None:
        try:
            self.use(read(path))
        except Unusable:
            self.message.setText(tr("There are no subtitles in this file that EchoSub can read."))
        except OSError as e:
            self.message.setText(tr("The file could not be opened: {problem}", problem=e.strerror or ""))

    def _choose(self) -> None:
        name, _ = QFileDialog.getOpenFileName(self, tr("Open subtitles"), "", FILES)
        if name:
            self.read(Path(name))

    def _search(self) -> None:
        if not opensubtitles.available():
            QDesktopServices.openUrl(QUrl(opensubtitles.SITE))
            self.message.setText(tr("OpenSubtitles opens in your browser. Fetch a file there, then open it here."))
            return
        self.search = SearchDialog(self._service, opensubtitles.readable(self._about()), self._language, self)
        self.search.chosen.connect(self.use)
        self.search.open()

    def _listen_changed(self, on: bool) -> None:
        self._given.set_listen(on)
        self.refresh()

    def _later_changed(self, seconds: float) -> None:
        self._given.later = seconds

    def _here(self) -> None:
        script, row = self._given.script, self.lines.currentIndex().row()
        if not script or not 0 <= row < len(script.cues):
            return
        watched = self._given.watched
        if not self._running() or watched is None or watched.now is None:
            self.message.setText(tr("Press Start and play the video first."))
            return
        self.listen.setChecked(False)  # or a place found by listening would replace the one the user knows
        self.later.setValue(0.0)
        watched.put(script.cues[row])
        self.message.setText(tr("The file now runs from this line."))

    def _get_model(self) -> None:
        if self._translator(self._given.untranslated):
            self._given.use_again()
        self.refresh()

    def refresh(self) -> None:
        given, script = self._given, self._given.script
        if self._fit:
            self._look_at_fit()
        self.get_model.setVisible(bool(script and given.untranslated))
        if not script:
            return
        follower = given.watched.follower if self._running() and given.watched else None
        now = given.watched.now if follower else None
        place = follower.place(now) if follower and now is not None else None
        if place:
            text = tr("The place was found. The subtitles come from the file.") if given.listen else tr("The subtitles come from the file.")
            line = follower.line(now - given.later)
            if line is not None and not self.lines.underMouse() and line != self.lines.currentIndex().row():
                self.lines.setCurrentIndex(self.model.index(line))
                self.lines.scrollTo(self.model.index(line), QAbstractItemView.ScrollHint.PositionAtCenter)
        elif given.untranslated:
            text = tr("People speak {language}, but the file is in {other}. To compare them, EchoSub needs a translator.", language=NAMES.get(given.untranslated, given.untranslated), other=NAMES.get(script.language, script.language or "?"))
        elif not self._running():
            text = tr("Press Start and play the video.")
        elif given.listen:
            text = tr("Listening for words of the file. Until the place is found, EchoSub shows what it hears.")
        else:
            text = tr("Choose the line you hear, and press the button below at that moment.")
        self.state.setText(aligned(text))

    def _fit_or_stop(self) -> None:
        if self._fit:
            threading.Thread(target=self._fit.stop, name="stop-fit").start()
            self._fit = None
            self.message.setText(tr("Stopped."))
            self.fit.setText(tr("Fit to a video file…"))
            return
        if self._running():
            self.message.setText(tr("Stop the subtitles that run now first. Both need the speech model."))
            return
        from .transcript import MEDIA

        name, _ = QFileDialog.getOpenFileName(self, tr("Choose the video"), "", MEDIA)
        if name:
            self.fit_to(Path(name))

    def fit_to(self, video: Path) -> None:
        if made := self._fitting(self._given.script, video):
            self._fit = made
            self._fit.start()
            self.fit.setText(tr("Stop"))

    @property
    def fitting(self) -> bool:
        return self._fit is not None

    def _look_at_fit(self) -> None:
        work = self._fit
        if not work.finished and not work.error:
            self.message.setText(tr("Listening to {name}: {share}", name=work.video.name, share=f"{work.share:.0%}"))
            return
        self._fit = None
        self.fit.setText(tr("Fit to a video file…"))
        if work.error:
            self.message.setText(work.error)
            return
        path = fit.beside(work.video, work.script.language)
        try:
            work.save(path)
            self.message.setText(tr("Saved beside the video as {name}", name=path.name))
        except OSError as e:
            self.message.setText(tr("The file could not be saved: {strerror}", strerror=e.strerror))

    def closeEvent(self, event) -> None:
        if self._fit:
            work, self._fit = self._fit, None
            threading.Thread(target=work.stop, name="stop-fit").start()
            self.fit.setText(tr("Fit to a video file…"))
        super().closeEvent(event)
