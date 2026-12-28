"""The small control window: start, stop, language, and where and how large the subtitles are."""

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QCheckBox, QComboBox, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QWidget

from .. import catalog

from ..bridge.pairing import shown as shown_code
from ..config import NAMES_LETTERS, Settings, tidy_names
from ..languages import FIRST, NAMES, TARGETS
from ..modes.windows import Window
from ..overlay.window import SubtitleWindow
from ..subtitles.transcript import Transcript
from .design import DesignDialog
from .guide import GuideDialog
from .report import ReportDialog, screens
from .style import STYLE, dark_palette
from .transcript import TranscriptWindow
from .update import UpdateRow

log = logging.getLogger(__name__)

REFRESH_MS = 33
TRANSCRIPT_MS = 500
APPS_MS = 2000  # between looks at which apps have sound
DEVICES = (("Automatic", "auto"), ("Graphics card (NVIDIA)", "cuda"), ("Processor", "cpu"))
GENERAL = (("Automatic", "auto"), ("Whisper large-v3, full size, slower", "whisper-large"), ("Whisper large-v3 turbo", "stock-turbo"),
           ("Whisper small", "whisper-small"), ("Whisper base, quickest", "whisper-base"))
HEBREW = (("Automatic", "auto"), ("ivrit.ai large-v3, full size, slower", "ivrit-large"), ("ivrit.ai large-v3 turbo", "ivrit-turbo"))
MODES = (("Live, nothing delayed", "live"), ("YouTube, subtitles on time", "browser"), ("Delay one app's sound", "delayed"), ("Delay a window, picture and sound", "mirror"))
NOTES = {
    "live": "Subtitles appear about 2 to 3 seconds after the speech. The sound and the video are not delayed.",
    "browser": "Subtitles are made from sound the browser has already loaded, so they are on time. If "
               "videos do not wait, their first seconds, or those after a far skip, may have none. Needs the EchoSub extension in Brave or Chrome; Setup guide helps "
               "you to add it. Type the code above into it once. Reload YouTube pages that were already open.",
    "delayed": "You hear the app late, with subtitles on time. Its video is NOT delayed and runs ahead, so this suits podcasts, radio and "
               "other sound. While it runs, EchoSub keeps the app turned down in the Windows Volume Mixer, and puts it back when you stop.",
    "mirror": "A copy of the window covers it, with picture and sound late and subtitles on time. Clicks and keys still work, but you see and "
              "hear what they do only after the delay. The app is turned down in the Windows Volume Mixer until you stop. Protected video, "
              "such as Netflix, stays black.",
}
BEST_EFFORT = {"cuda": 7, "stock-turbo": 20, "ivrit-turbo": 20, "whisper-small": 15, "whisper-base": 12}  # s; below this, long phrases cannot be ready in time
BEST_EFFORT_NOTE = " With a delay under {} seconds, subtitles are short and some may come late."
ON_PROCESSOR = {
    "live": "Subtitles appear about {} seconds after the speech when the processor makes them, and later on a slow PC. The sound and the "
            "video are not delayed. Choosing the language is faster than Automatic.",
    "browser": " The processor needs 5 to 10 seconds to get ahead after a start or a far skip, longer on a slow PC, and may not keep up at double speed.",
    "delayed": " The processor is kept busy; a slow PC may not keep up.",
}
ON_PROCESSOR["mirror"] = ON_PROCESSOR["delayed"]
BEHIND = {"stock-turbo": "10 to 15", "ivrit-turbo": "10 to 15", "whisper-small": "5 to 8", "whisper-base": "4 to 6"}
TOO_SLOW = " Full-size speech models are too slow for the processor, so a smaller one is used."
TV = " TV captions have at most two short lines. A dash marks another speaker; when people talk quickly or together, some are missed."
TRANSLATING = " Translations are made on this PC and can contain mistakes."


def language_items(codes) -> list[tuple[str, str]]:
    """The first ones, then the rest by name."""
    rest = sorted((c for c in codes if c not in FIRST), key=NAMES.get)
    return [(NAMES[c], c) for c in (*FIRST, *rest)]


def filled(items, chosen) -> QComboBox:
    box = QComboBox(maxVisibleItems=18)
    for text, code in items:
        box.addItem(text, code)
    box.setCurrentIndex(box.findData(chosen))
    return box
def app_name(exe: str) -> str:
    return exe.removesuffix(".exe").capitalize()


class ControlWindow(QWidget):
    """`new_session(settings, window)` makes an object with start, stop, lines, status and failed, such as LiveSession. `apps()` gives the
    program file names of apps with sound, and whether each is playing. `windows()` gives the windows to choose from. `remark()` is added to the
    status while running. `ready(heard)` sees to it that the models are here, and is false if the user does not want to download them; `wanted()` is the
    language heard for which a running session had none. `updates` is the folder for a new version. `needs` and `extension` are for the guide.
    `report(status, screens)` makes the technical details of a problem report.

    Sessions are stopped on a helper thread, because a running transcription pass has to finish first.
    """

    def __init__(self, settings: Settings, save: Callable[[], None], overlay: SubtitleWindow, new_session: Callable,
                 apps: Callable[[], dict[str, bool]] = dict, windows: Callable[[], list[Window]] = list,
                 remark: Callable[[], str] = str, ready: Callable[[str | None], bool] = lambda heard: True,
                 wanted: Callable[[], str | None] = lambda: None, updates: Path = Path(),
                 needs: Callable[[], tuple[str, int]] = lambda: ("", 0), extension: Path = Path(),
                 report: Callable[[str, str], str] = lambda status, screens: ""):
        super().__init__()
        self._settings, self._save, self._overlay, self._new_session = settings, save, overlay, new_session
        self._apps, self._windows, self._remark = apps, windows, remark
        self._session = None
        self._stopping: threading.Thread | None = None
        self._start_again = self._asking = False
        self._ready, self._wanted, self._heard = ready, wanted, None
        self._needs, self._extension, self.guide = needs, extension, None
        self._report, self.report = report, None
        self.transcript = Transcript()
        self._recorded, self._recorded_mode = None, ""  # the latest session, also after it was stopped
        self.transcript_window = TranscriptWindow(self.transcript)
        self.setWindowTitle("EchoSub (alpha)")
        self.setPalette(dark_palette())
        self.setStyleSheet(STYLE)

        self.status = QLabel("Stopped", objectName="status", wordWrap=True)
        self.start = QPushButton("Start", objectName="start")
        self.start.clicked.connect(self._start_or_stop)
        self.language = filled([("Automatic", "auto"), *language_items(NAMES)], settings.language)
        self.language.currentIndexChanged.connect(self._language_changed)
        self.target = filled([("No translation", ""), *language_items(TARGETS)], settings.translate_to)
        self.target.currentIndexChanged.connect(self._target_changed)
        self.both = QCheckBox("Show the original too", checked=settings.show_original)
        self.both.toggled.connect(self._both_changed)
        self.tv = QCheckBox("TV captions", checked=settings.tv_captions)
        self.tv.setToolTip("At most two short lines, and a dash where another person starts to speak.")
        self.tv.toggled.connect(self._tv_changed)
        self.names = QLineEdit(settings.names, maxLength=NAMES_LETTERS, placeholderText="Such as Dana Levi, Haifa")
        self.names.setToolTip("Names and special terms you expect to hear, with commas between them. EchoSub then recognizes and spells them better.\n"
                              "Write them as they should appear. A few that matter work best.")
        self.names.editingFinished.connect(self._names_changed)
        self.device = filled(DEVICES, settings.device)
        self.device.currentIndexChanged.connect(self._device_changed)
        self.model = filled(GENERAL, settings.model)
        self.model.setToolTip("For every language but Hebrew. Smaller models are quicker and make more mistakes.\nEchoSub asks before it downloads one.")
        self.model.currentIndexChanged.connect(self._model_changed)
        self.hebrew = filled(HEBREW, settings.hebrew_model)
        self.hebrew.setToolTip("Hebrew speech always uses a model of ivrit.ai. EchoSub asks before it downloads one.")
        self.hebrew.currentIndexChanged.connect(self._model_changed)
        self.mode = filled(MODES, settings.mode)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.app = QComboBox()
        self.app.setPlaceholderText("Play something first")
        self.app.currentIndexChanged.connect(self._app_changed)
        self.window_box = QComboBox()
        self.window_box.setPlaceholderText("Open the window first")
        self.window_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)  # titles can be long
        self.window_box.currentIndexChanged.connect(self._window_changed)
        self.delay = QDoubleSpinBox(minimum=3, maximum=60, singleStep=1, decimals=1, suffix=" s", value=settings.delay)
        self.delay.setKeyboardTracking(False)  # wait for the whole number, since each change restarts the session
        self.delay.valueChanged.connect(self._delay_changed)
        self.shift = QSpinBox(minimum=-500, maximum=500, singleStep=10, suffix=" ms later", value=round(settings.picture_later * 1000))
        self.shift.setToolTip("If lips move before you hear the words, raise this. If you hear the words first, lower it.\n"
                              "Wireless headphones may need this. Takes effect while running.")
        self.shift.valueChanged.connect(self._shift_changed)
        self.code = QWidget()
        code_text = QLineEdit(shown_code(settings.pairing_code), readOnly=True, accessibleName="Code for the extension")
        copy = QPushButton("Copy")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(code_text.text()))
        line = QHBoxLayout(self.code)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(code_text, 1)
        line.addWidget(copy)
        self.code.setFocusProxy(code_text)
        self.wait = QCheckBox("Wait for the first subtitles", checked=settings.wait_for_subtitles)
        self.wait.setToolTip("A video stops for a moment at its start, or after you skip far, until its subtitles are ready.\n"
                             "Pressing play goes on at once. Advertisements and live streams never wait.")
        self.wait.toggled.connect(self._wait_changed)
        self.note = QLabel(objectName="note", wordWrap=True)
        self.design = QPushButton("Subtitle design")
        self.design.clicked.connect(lambda: DesignDialog(settings, save, overlay, self).open())
        self.move_button = QPushButton("Move subtitles", checkable=True)
        self.move_button.toggled.connect(self._move_toggled)
        self.transcript_button = QPushButton("Transcript")
        self.transcript_button.clicked.connect(self._show_transcript)
        self.guide_button = QPushButton("Setup guide")
        self.guide_button.clicked.connect(self.show_guide)
        self.report_button = QPushButton("Report a problem")
        self.report_button.clicked.connect(self.show_report)
        self.update_row = UpdateRow(updates, self.close, lambda: bool(self.transcript.recordings))
        rows = (("&Mode", self.mode), ("&App", self.app), ("&Window", self.window_box), ("&Delay", self.delay), ("&Picture", self.shift), ("&Code", self.code), ("", self.wait),
                ("&Language", self.language), ("&Translate to", self.target), ("", self.both), ("", self.tv), ("&Names", self.names), ("&Run on", self.device), ("Speech m&odel", self.model),
                ("&Hebrew model", self.hebrew))
        self._only_in = {self.app: ("delayed",), self.window_box: ("mirror",), self.delay: ("delayed", "mirror"), self.shift: ("mirror",),
                         self.code: ("browser",), self.wait: ("browser",)}
        self._labels = {}

        grid = QGridLayout(self)
        grid.setContentsMargins(16, 16, 16, 16)
        grid.setVerticalSpacing(10)
        grid.addWidget(self.status, 0, 0, 1, 2)
        grid.addWidget(self.start, 1, 0, 1, 2)
        for i, (text, widget) in enumerate(rows, 2):
            label = QLabel(text)
            label.setBuddy(widget)
            grid.addWidget(label, i, 0)
            grid.addWidget(widget, i, 1)
            self._labels[widget] = label
        looks = QHBoxLayout()
        looks.setSpacing(8)
        looks.addWidget(self.design)
        looks.addWidget(self.move_button)
        grid.addLayout(looks, len(rows) + 2, 0, 1, 2)
        more = QHBoxLayout()
        more.setSpacing(8)
        more.addWidget(self.transcript_button)
        more.addWidget(self.guide_button)
        grid.addLayout(more, len(rows) + 3, 0, 1, 2)
        grid.addWidget(self.report_button, len(rows) + 4, 0, 1, 2)
        grid.addWidget(self.note, len(rows) + 5, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(len(rows) + 6, 1)
        grid.addWidget(self.update_row, len(rows) + 7, 0, 1, 2)
        self.setMinimumWidth(360)
        self.look_for_apps()
        self._show_mode()

        overlay.moved.connect(save)
        self._timer = QTimer(self, interval=REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self._apps_timer = QTimer(self, interval=APPS_MS)
        self._apps_timer.timeout.connect(self.look_for_apps)
        self._apps_timer.start()
        self._transcript_timer = QTimer(self, interval=TRANSCRIPT_MS)
        self._transcript_timer.timeout.connect(self.keep_transcript)
        self._transcript_timer.start()

    def _start_or_stop(self) -> None:
        self._stop() if self._session else self._begin()

    def _begin(self, goes_on: bool = False) -> None:
        self._asking = True  # a dialog may be open now, while the timers go on
        try:
            if not self._ready(self._heard):
                return
        finally:
            self._asking = False
        self.keep_transcript()  # the last words of the session before
        self.transcript.begin(goes_on and self._settings.mode == self._recorded_mode)
        self._session = self._new_session(self._settings, self._chosen_window())
        self._recorded, self._recorded_mode = self._session, self._settings.mode
        self._session.start()
        self.refresh()

    def keep_transcript(self) -> None:
        """Also after Stop, because the last words come while a session ends."""
        if self._recorded:
            self.transcript.update(self._recorded.sources())

    def _show_transcript(self) -> None:
        self.keep_transcript()
        self.transcript_window.show()
        self.transcript_window.raise_()
        self.transcript_window.activateWindow()

    def show_report(self) -> None:
        status, size = self.status.text(), screens()
        self.report = ReportDialog(lambda: self._report(status, size), self)
        self.report.show()  # beside the windows, because the problem may be on the screen now

    def show_guide(self) -> None:
        """Its choices are made in this window's lists, which save them."""
        boxes = {"language": self.language, "translate_to": self.target, "mode": self.mode, "model": self.model, "hebrew_model": self.hebrew}

        def choose(name: str, value: str) -> None:
            boxes[name].setCurrentIndex(boxes[name].findData(value))

        lists = [[(box.itemText(i), box.itemData(i)) for i in range(box.count())] for box in (self.language, self.target)]
        self.guide = GuideDialog(self._settings, choose, lists, self._needs, self._ready, self._extension, parent=self)
        self.guide.open()

    def _stop(self) -> None:
        session, self._session = self._session, None
        self._stopping = threading.Thread(target=session.stop, name="stop-session")
        self._stopping.start()
        self.refresh()

    def _language_changed(self) -> None:
        self._settings.language, self._heard = self.language.currentData(), None
        self._show_mode()
        self._changed()

    def _device_changed(self) -> None:
        self._settings.device = self.device.currentData()
        self._show_mode()
        self._changed()

    def _model_changed(self) -> None:
        self._settings.model, self._settings.hebrew_model = self.model.currentData(), self.hebrew.currentData()
        self._show_mode()
        self._changed()

    def _target_changed(self) -> None:
        self._settings.translate_to = self.target.currentData()
        self._show_mode()
        self._changed()

    def _names_changed(self) -> None:
        names = tidy_names(self.names.text())
        self.names.setText(names)
        if names != self._settings.names:
            self._settings.names = names
            self._changed()

    def _wait_changed(self, wait: bool) -> None:
        self._settings.wait_for_subtitles = wait
        self._changed()

    def _tv_changed(self, tv: bool) -> None:
        self._settings.tv_captions = tv
        self._overlay.place()
        self._show_mode()
        self._changed()

    def _both_changed(self, both: bool) -> None:
        self._settings.show_original = both
        self._overlay.place()
        self._changed()

    def _changed(self) -> None:
        self._save()
        if self._session:  # a running session keeps its settings, so begin a new one
            self._start_again = True
            self._stop()

    def _mode_changed(self) -> None:
        self._settings.mode = self.mode.currentData()
        self.look_for_apps()
        self._show_mode()
        self._changed()

    def _delay_changed(self, delay: float) -> None:
        self._settings.delay = delay
        self._show_mode()
        self._changed()

    def _shift_changed(self, ms: int) -> None:
        self._settings.picture_later = ms / 1000
        self._save()
        if self._session and self._settings.mode == "mirror":
            self._session.picture_later = ms / 1000  # no new session needed, so it can be tuned by eye

    def _app_changed(self) -> None:
        if self.app.currentData() and self.app.currentData() != self._settings.app:
            self._settings.app = self.app.currentData()
            self._changed()

    def _show_mode(self) -> None:
        mode = self._settings.mode
        for widget, modes in self._only_in.items():
            widget.setVisible(mode in modes)
            self._labels[widget].setVisible(mode in modes)
        for widget in (self.both, self._labels[self.both]):
            widget.setVisible(bool(self._settings.translate_to))
        for widget, needed in ((self.model, self._settings.language != "he"), (self.hebrew, self._settings.language in ("auto", "he"))):
            widget.setVisible(needed)
            self._labels[widget].setVisible(needed)
        note, speed = NOTES[mode], "cuda"
        if catalog.device(self._settings) == "cpu":
            speed = (catalog.hebrew if self._settings.language == "he" else catalog.general)(self._settings)
            note = ON_PROCESSOR[mode].format(BEHIND[speed]) if mode == "live" else note + ON_PROCESSOR[mode]
        if mode in ("delayed", "mirror") and self._settings.delay < BEST_EFFORT[speed]:
            note += BEST_EFFORT_NOTE.format(BEST_EFFORT[speed])
        if catalog.too_slow(self._settings):
            note += TOO_SLOW
        if self._settings.translate_to:
            note += TRANSLATING
        if self._settings.tv_captions:
            note += TV
        self.note.setText(note)
        self._fit()

    def _fit(self) -> None:
        """Qt does not make a window higher by itself when wrapped text needs more lines."""
        if not self.isVisible():
            return  # it gets the right size when it is shown
        self.layout().activate()
        if (needed := self.layout().totalHeightForWidth(self.width())) > self.height():
            self.resize(self.width(), needed)

    def look_for_apps(self) -> None:
        """Keep the list of apps current, but never while it is open or in use."""
        if self._session or self._stopping or self._asking:
            return
        found = self._apps()  # also in live mode: it puts back volumes left over from a crash. About 5 ms
        if self._settings.mode == "mirror":
            self._look_for_windows()
        if self._settings.mode != "delayed" or self.app.view().isVisible():
            return
        wanted = sorted(found, key=lambda exe: (not found[exe], exe))
        chosen = self._settings.app
        if chosen and chosen not in wanted:
            wanted.append(chosen)  # not here now; Start says so
        elif not chosen and wanted:
            chosen = self._settings.app = wanted[0]
        shown = [(app_name(exe) + (", playing" if found.get(exe) else ""), exe) for exe in wanted]
        if shown != [(self.app.itemText(i), self.app.itemData(i)) for i in range(self.app.count())]:
            self.app.blockSignals(True)
            self.app.clear()
            for text, exe in shown:
                self.app.addItem(text, exe)
            self.app.setCurrentIndex(self.app.findData(chosen))
            self.app.blockSignals(False)

    def _move_toggled(self, moving: bool) -> None:
        self._overlay.set_moving(moving)
        self.move_button.setText("Done moving" if moving else "Move subtitles")

    def _chosen_window(self) -> Window | None:
        return self.window_box.currentData() if self._settings.mode == "mirror" else None

    def _look_for_windows(self) -> None:
        if self.window_box.view().isVisible():
            return
        found, chosen = self._windows(), self._chosen_window()
        shown = [(f"{w.title} ({app_name(w.exe)})", w) for w in found]
        if shown == [(self.window_box.itemText(i), self.window_box.itemData(i)) for i in range(self.window_box.count())]:
            return
        # Keep the chosen window, whose title may have changed; at first, take one of the app used last time.
        keep = next((i for i, w in enumerate(found) if chosen and w.handle == chosen.handle), None)
        if keep is None and chosen is None:
            keep = next((i for i, w in enumerate(found) if w.exe == self._settings.app), None)
        self.window_box.blockSignals(True)
        self.window_box.clear()
        for text, w in shown:
            self.window_box.addItem(text, w)
        self.window_box.setCurrentIndex(-1 if keep is None else keep)
        self.window_box.blockSignals(False)

    def _window_changed(self) -> None:
        if window := self.window_box.currentData():
            self._settings.app = window.exe
            self._changed()

    def refresh(self) -> None:
        if self._stopping and not self._stopping.is_alive():
            self._stopping = None
            if self._start_again:
                self._start_again = False
                self._begin(goes_on=True)
                return
        session = self._session
        if session and session.failed and self._heard is None and (heard := self._wanted()):
            self._heard, self._start_again = heard, True  # asks for the model of the language that was heard, then goes on
            self._stop()
            return
        self._overlay.set_lines(session.lines() if session else [])
        failed = bool(session and session.failed)
        text = session.status() if session else "Stopping…" if self._stopping else "Stopped"
        if session and not failed and (remark := self._remark()):
            text += f" ({remark})"
        self.status.setText(text)
        self.start.setText("Stop" if session else "Start")
        ready = {"live": True, "browser": True, "delayed": bool(self._settings.app), "mirror": self._chosen_window() is not None}[self._settings.mode]
        self.start.setEnabled(self._stopping is None and not self._asking and (session is not None or ready))
        self.guide_button.setEnabled(self.start.text() == "Start" and self._stopping is None and not self._asking)  # both would use the browser connection
        for widget, name, value in ((self.start, "running", bool(session)), (self.status, "failed", failed)):
            if widget.property(name) != value:
                widget.setProperty(name, value)
                widget.style().unpolish(widget)
                widget.style().polish(widget)

    def closeEvent(self, event) -> None:
        self._timer.stop()
        self._apps_timer.stop()
        self._transcript_timer.stop()
        self._start_again = False
        self.transcript_window.close()
        for dialog in (self.guide, self.report):
            if dialog:
                dialog.close()
        self._overlay.hide()
        self.hide()
        if self._session:
            self._stop_and_wait()
        elif self._stopping:
            self._stopping.join()
        event.accept()

    def _stop_and_wait(self) -> None:
        session, self._session = self._session, None
        session.stop()
