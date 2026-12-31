"""The guide a new user sees at the first start: what is spoken, what the subtitles are for, the model, and the browser extension.

Every choice goes into the control window at once, so closing the guide early loses nothing. It downloads nothing without the usual question.
"""

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QRadioButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from .. import catalog
from ..bridge.pairing import shown
from ..bridge.server import BridgeServer
from ..config import MODES, Settings
from ..texts import tr
from .download import size
from .style import STYLE, dark_palette

log = logging.getLogger(__name__)

USES = (
    ("browser", tr("YouTube in Brave or Chrome"), tr("Subtitles are on time. A video only waits a moment at its start. Needs a small browser extension, which this guide helps you add.")),
    ("live", tr("Everything that plays on this PC"), tr("Also games and calls. Nothing is delayed, so subtitles appear some seconds after the speech.")),
    ("delayed", tr("Podcasts, radio and other sound"), tr("You hear one app about 10 seconds late, with subtitles on time. Its video is not delayed.")),
    ("mirror", tr("Video in another app or website"), tr("You see and hear one window about 10 seconds late, with subtitles on time. Protected video, such as Netflix, stays black.")),
)
USES = tuple(u for u in USES if u[0] in MODES)
BEGIN = {
    "watch": tr("Press Start in EchoSub's window."),
    "browser": tr("Press Start in EchoSub's window. Then open a video on YouTube, and reload the page if it was already open."),
    "live": tr("Press Start in EchoSub's window. Then play anything."),
    "delayed": tr("Play something in the app you want. Then choose it under App in EchoSub's window and press Start."),
    "mirror": tr("Open the video. Then choose its window under Window in EchoSub's window and press Start."),
}
ADDRESS = "chrome://extensions"  # Brave understands it too


class Choices(QWidget):
    """Radio buttons, each with an explanation under it."""

    def __init__(self, items, chosen: str, changed: Callable[[str], None]):
        super().__init__()
        self.buttons: dict[str, QRadioButton] = {}
        self._group = QButtonGroup(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        for value, title, text in items:
            button = QRadioButton(title, checked=value == chosen, accessibleDescription=text)
            button.toggled.connect(lambda on, v=value: on and changed(v))
            note = QLabel(text, objectName="note", wordWrap=True)
            note.setContentsMargins(26, 0, 0, 10)
            self._group.addButton(button)
            self.buttons[value] = button
            layout.addWidget(button)
            layout.addWidget(note)


class GuideDialog(QDialog):
    """`choose(name, value)` changes a setting. `lists` are the languages to choose from: spoken, and to translate to. `needs()` gives what has still to be
    downloaded, in words and in bytes. `ready(None)` asks for it and downloads it. `extension` is the folder to load in the browser."""

    def __init__(self, settings: Settings, choose: Callable[[str, str], None], lists, needs: Callable[[], tuple[str, int]],
                 ready: Callable[[str | None], bool], extension: Path, serve=BridgeServer, parent: QWidget | None = None):
        super().__init__(parent)
        self._settings, self._choose, self._needs, self._ready, self._serve = settings, choose, needs, ready, serve
        self._server = None
        self._heard = ""  # from the extension: "yes", or "wrong" with another code. Set by the server's threads
        self.setWindowTitle(tr("Set up EchoSub"))
        self.setPalette(dark_palette())
        self.setStyleSheet(STYLE)
        self.pages = QStackedWidget()
        self._language_page(*lists)
        self._page(tr("What do you want subtitles for?"), tr("You can change this at any time on the Home page."),
                   uses := Choices(USES, settings.mode, self._use))
        self.uses = uses
        self._model_page()
        self._extension_page(extension)
        self.last = QLabel(wordWrap=True)
        self._page(tr("You are ready"), "", self.last, QLabel(tr("Subtitles appear at the bottom of the screen. Under Settings you can move them, change their design, and "
                                                         "open this guide again."), objectName="note", wordWrap=True))
        self.back = QPushButton(tr("Back"), autoDefault=False)
        self.back.clicked.connect(lambda: self._go(-1))
        self.next = QPushButton(tr("Next"), objectName="start", default=True)
        self.next.clicked.connect(lambda: self._go(1))
        self.step = QLabel(objectName="note")
        buttons = QHBoxLayout()
        buttons.addWidget(self.step, 1)
        buttons.addWidget(self.back)
        buttons.addWidget(self.next)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(12)
        layout.addWidget(self.pages, 1)
        layout.addLayout(buttons)
        self.setMinimumWidth(540)
        self._timer = QTimer(self, interval=200)
        self._timer.timeout.connect(self._look)
        self.finished.connect(self._disconnect)
        self._show(0)

    def _use(self, mode: str) -> None:
        self._choose("mode", mode)
        self._show_step()  # the extension's page comes or goes

    def _page(self, title: str, text: str, *widgets: QWidget) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        heading = QLabel(title, wordWrap=True)
        heading.setStyleSheet("font-size: 15pt; font-weight: 600;")
        layout.addWidget(heading)
        if text:
            layout.addWidget(QLabel(text, wordWrap=True))
        for widget in widgets:
            layout.addWidget(widget)
        layout.addStretch(1)
        self.pages.addWidget(page)
        return page

    def _language_page(self, spoken, targets) -> None:
        def box(name, items) -> QComboBox:
            b = QComboBox(maxVisibleItems=18)
            for text, code in items:
                b.addItem(text, code)
            b.setCurrentIndex(b.findData(getattr(self._settings, name)))
            b.currentIndexChanged.connect(lambda _: self._choose(name, b.currentData()))
            return b

        self.language, self.target = box("language", spoken), box("translate_to", targets)
        form = QWidget()
        rows = QFormLayout(form)
        rows.setContentsMargins(0, 6, 0, 6)
        rows.setVerticalSpacing(12)
        rows.addRow(tr("&Spoken language"), self.language)
        rows.addRow(tr("&Translate to"), self.target)
        self._page(tr("Welcome to EchoSub"), tr("EchoSub shows subtitles for what plays on this PC. Everything is made on this PC, and what you listen to never leaves it."
                   "\n\nWhat do you mostly listen to?"), form,
                   QLabel(tr("Choosing the language is quicker and more reliable. Automatic suits you if it changes. Hebrew uses the model of ivrit.ai."),
                          objectName="note", wordWrap=True))

    def _model_page(self) -> None:
        self.found, self.still = QLabel(wordWrap=True), QLabel(wordWrap=True)
        self.fetch = QPushButton(tr("Download…"), autoDefault=False)
        self.fetch.clicked.connect(self._download)
        self.models: Choices | None = None
        self._model_place = QWidget()
        QVBoxLayout(self._model_place).setContentsMargins(0, 0, 0, 0)
        self.model_page = self._page(tr("What makes the subtitles"), "", self.found, self._model_place, self.still, self.fetch)

    def _fill_models(self) -> None:
        """What suits this PC and the language chosen before."""
        s = self._settings
        card, hebrew = catalog.device(s) == "cuda", s.language == "he"
        if card:
            self.found.setText(tr("EchoSub uses your NVIDIA graphics card."))
        else:
            late = tr("10 to 15") if hebrew else tr("5 to 8")
            self.found.setText(
                tr("EchoSub uses the processor, because the settings say so. Live subtitles then come about {late} seconds after the speech, and later on a slow PC.", late=late)
                if catalog.has_graphics_card() else
                tr("EchoSub uses the processor, because it found no NVIDIA graphics card. Live subtitles then come about {late} seconds after the speech, and later on a slow PC.", late=late))
        name, current = ("hebrew_model", s.hebrew_model) if hebrew else ("model", s.model)
        items = [("auto", tr("Recommended for this PC"), tr("The best balance of accuracy and speed in our tests."))]
        if card:
            items.append(("ivrit-large" if hebrew else "whisper-large", tr("Full size"), tr("A much larger download, three times slower, and hardly more accurate in our tests.")))
        elif not hebrew:
            items.append(("whisper-base", tr("Quickest"), tr("For slow PCs. A smaller download, but more mistakes.")))
        if current not in [i[0] for i in items]:
            items.append((current, tr("Keep the model I chose"), tr("It was chosen in EchoSub's window.")))

        def changed(value: str) -> None:
            self._choose(name, value)
            self._show_needs()

        old, self.models = self.models, Choices(items, current, changed)
        if old:
            old.setParent(None)
            old.deleteLater()
        self._model_place.layout().addWidget(self.models)
        self._show_needs()

    def _show_needs(self) -> None:
        what, count = self._needs()
        self.fetch.setVisible(bool(what))
        text = tr("Still to download, once: {what} ({size}).", what=what, size=size(count)) if what else tr("Everything it needs is already on this PC.")
        if self._settings.language == "auto":
            text += tr(" If EchoSub hears Hebrew, it may ask for its Hebrew model then.")
        self.still.setText(text)

    def _download(self) -> None:
        self._ready(None)
        self._show_needs()

    def _extension_page(self, folder: Path) -> None:
        def line(text: str, name: str) -> QWidget:
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(18, 0, 0, 4)
            field = QLineEdit(text, readOnly=True, accessibleName=name)
            field.setCursorPosition(0)
            copy = QPushButton(tr("Copy"), autoDefault=False, accessibleName=tr("Copy {name}", name=name))
            copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(field.text()))
            layout.addWidget(field, 1)
            layout.addWidget(copy)
            return row

        def words(text: str) -> QLabel:
            return QLabel(text, wordWrap=True)

        self.connection = QLabel(objectName="status", wordWrap=True)
        self.extension_page = self._page(
            tr("Add the browser extension"), tr("It gives EchoSub the sound YouTube has already loaded. It works on youtube.com, and on other sites only if you allow it there. It sends to nobody but EchoSub on this PC."),
            words(tr("1.  In Brave or Chrome, open a new tab and go to this address:")), line(ADDRESS, tr("the address")),
            words(tr("2.  Turn on Developer mode. Press Load unpacked and choose this folder:")), line(str(folder), tr("the folder")),
            words(tr("3.  Click the EchoSub icon in the browser, perhaps behind the puzzle-piece button. Type this code and press Enter:")),
            line(shown(self._settings.pairing_code), tr("the code")), self.connection)

    def _connect(self) -> None:
        """Listens for the extension while its page is open, so that the user sees at once whether it works."""
        self._heard = ""

        def hear(_message=None) -> dict:
            self._heard = "yes"
            return {}  # asks for no sound

        def refused() -> None:
            self._heard = "wrong"

        try:
            self._server = self._serve(hear, self._settings.pairing_code, refused, paired=hear)
            self._server.start()
        except OSError as e:
            log.warning("the browser connection could not be opened: %s", e)
            self._server, self._heard = None, "busy"
        self._look()
        self._timer.start()

    def _disconnect(self) -> None:
        self._timer.stop()
        server, self._server = self._server, None
        if server:
            server.stop()

    def _look(self) -> None:
        self.connection.setText({"": tr("Waiting for the extension…"), "yes": tr("Connected. The extension works."),
                                 "wrong": tr("The extension is there, but its code is different. Type the code above."),
                                 "busy": tr("Another program is using EchoSub's connection to the browser.")}[self._heard])
        failed = self._heard in ("wrong", "busy")
        if self.connection.property("failed") != failed:
            self.connection.setProperty("failed", failed)
            self.connection.style().unpolish(self.connection)
            self.connection.style().polish(self.connection)
        self.next.setText(tr("Next") if self._heard == "yes" else tr("Do this later"))

    def _steps(self) -> list[int]:
        """The extension is only for YouTube."""
        return [i for i in range(self.pages.count()) if self._settings.mode == "browser" or self.pages.widget(i) is not self.extension_page]

    def _show_step(self) -> None:
        steps = self._steps()
        self.step.setText(tr("Step {number} of {count}", number=steps.index(self.pages.currentIndex()) + 1, count=len(steps)))

    def _go(self, by: int) -> None:
        steps = self._steps()
        at = steps.index(self.pages.currentIndex()) + by
        if at >= len(steps):
            self.accept()
        else:
            self._show(steps[at])

    def _show(self, index: int) -> None:
        self._disconnect()
        self.pages.setCurrentIndex(index)
        steps, page = self._steps(), self.pages.currentWidget()
        last = index == steps[-1]
        self.next.setText(tr("Finish") if last else tr("Next"))
        self.back.setVisible(index > 0)
        self._show_step()
        if page is self.model_page:
            self._fill_models()
        elif page is self.extension_page:
            self._connect()
        elif last:
            what, count = self._needs()
            self.last.setText(BEGIN[self._settings.mode] + (tr("\n\nAt the first start, EchoSub asks to download {what} ({size}).", what=what, size=size(count)) if what else ""))
        self.next.setFocus()
