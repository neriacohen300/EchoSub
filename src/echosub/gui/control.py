"""The main window: Home to start and watch, the transcript, and the settings."""

import logging
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from .. import catalog, desktop
from ..audio.devices import OutputDevice
from ..far.together import Computers
from ..bridge.pairing import shown as shown_code
from ..config import KEYS, LIMITS
from ..config import MODES as POSSIBLE
from ..config import NAMES_LETTERS, Settings, tidy_names
from ..languages import FIRST, NAMES, RIGHT_TO_LEFT, TARGETS
from ..modes.measures import Measures
from ..overlay.window import SubtitleWindow, know_all_letters
from ..opensubtitles import OpenSubtitles
from ..subtitles.given import Given
from ..subtitles.keeper import Keeper
from ..subtitles.load import ENDINGS
from ..subtitles.transcript import Transcript
from ..texts import LANGUAGE, LANGUAGES, aligned, choose, tr
from .design import DesignDialog
from .given import GivenDialog
from .guide import GuideDialog
from .computers import ComputersPart, side_by_side
from .parts import CalmWheel, Cards, KeyButton, Row, Tick, Tile, heading, icon, scrolling
from .report import ReportDialog, screens
from .style import STYLE, dark_palette
from .transcript import TranscriptPage
from .update import UpdateRow

if TYPE_CHECKING:
    from ..modes.windows import Window

log = logging.getLogger(__name__)

REFRESH_MS = 33
TRANSCRIPT_MS = 500
APPS_MS = 2000  # between looks at which apps have sound
DEVICES = ((tr("Automatic"), "auto"), (tr("Graphics card (NVIDIA)"), "cuda"), (tr("Processor"), "cpu"), (tr("Another computer"), "far"))
GENERAL = ((tr("Automatic"), "auto"), (tr("Whisper large-v3, full size, slower"), "whisper-large"), (tr("Whisper large-v3 turbo"), "stock-turbo"),
           (tr("Whisper small"), "whisper-small"), (tr("Whisper base, quickest"), "whisper-base"))
HEBREW = ((tr("Automatic"), "auto"), (tr("ivrit.ai large-v3, full size, slower"), "ivrit-large"), (tr("ivrit.ai large-v3 turbo"), "ivrit-turbo"))
MODES = ((tr("Live"), tr("Nothing delayed"), "live"), ("YouTube", tr("Subtitles on time"), "browser"), (tr("Delay an app's sound"), tr("Podcasts, radio"), "delayed"),
         (tr("Delay a window"), tr("Picture and sound"), "mirror"), (tr("Another computer"), tr("Show its subtitles here"), "watch"))
MODES = tuple(m for m in MODES if m[2] in POSSIBLE)
PAGES = (("home", tr("Home"), "\uE80F"), ("transcript", tr("Transcript"), "\uE8A5"), ("settings", tr("Settings"), "\uE713"))  # with their glyphs in Windows' icon font
WINDOWS = sys.platform == "win32"
KEY_NAMES = {"key_start": tr("Start or stop"), "key_hide": tr("Hide or show subtitles"), "key_smaller": tr("Smaller letters"), "key_larger": tr("Larger letters")}
KEY_RULE = tr("Use an F key with Ctrl or Alt, or another key with two of Ctrl, Alt and Shift.")
KEY_HELP = tr("They also work while another program is in front. Click one and press the new keys. Delete removes it, Esc leaves it as it was.")
SIZE_STEP = 2  # points
SAVE_EVERY = 30_000  # ms between two savings of a transcript that grows
REST_AFTER = 10 * 60_000  # ms without a session after which the models leave the memory. Loading them again takes some seconds
WATCH = "watch"
NOTES = {
    WATCH: tr("Shows the subtitles of another computer in your network, at the same moment as there. EchoSub has to run there too, with \"Let other computers use this one\" "
              "and \"Show them the subtitles of this one\" turned on under Settings. Nothing is heard or recognized here."),
    "live": tr("Subtitles appear about 2 to 3 seconds after the speech. The sound and the video are not delayed."),
    "browser": tr("Subtitles are made from sound the browser has already loaded, so they are on time. Needs the "
               "EchoSub extension in Brave or Chrome; the setup guide, under Settings, helps you to add it. For another site than YouTube, "
               "open its video, click the extension's icon and allow the site there. Not every site works."),
    "delayed": tr("You hear the app late, with subtitles on time. Its video is NOT delayed and runs ahead, so this suits podcasts, radio and "
               "other sound. While it runs, EchoSub keeps the app turned down in the Windows Volume Mixer, and puts it back when you stop."),
    "mirror": tr("A copy of the window covers it, with picture and sound late and subtitles on time. Clicks and keys still work, but you see and "
              "hear what they do only after the delay. The app is turned down in the Windows Volume Mixer until you stop. Protected video, "
              "such as Netflix, stays black."),
}
if sys.platform != "win32":  # there the sound is moved to a hidden output instead
    NOTES["delayed"] = tr("You hear the app late, with subtitles on time. Its video is NOT delayed and runs ahead, so this suits podcasts, radio and other sound.")
    NOTES["mirror"] = tr("A copy of the window covers it, with picture and sound late and subtitles on time. Clicks and keys still work, but you see and "
                         "hear what they do only after the delay. Protected video, such as Netflix, stays black.")
    if desktop.wayland():
        NOTES["mirror"] += tr(" Wayland shows EchoSub only windows of programs that run through X11. A browser that was closed and then started with "
                              "{command} is one of them.", command="brave-browser --ozone-platform=x11")
BEST_EFFORT = {"cuda": 7, "stock-turbo": 20, "ivrit-turbo": 20, "whisper-small": 15, "whisper-base": 12}  # s; below this, long phrases cannot be ready in time
BEST_EFFORT_NOTE = tr(" With a delay under {} seconds, subtitles are short and some may come late.")
ON_PROCESSOR = {
    "live": tr("Subtitles appear about {} seconds after the speech when the processor makes them, and later on a slow PC. The sound and the "
            "video are not delayed. Choosing the language is faster than Automatic."),
    "browser": tr(" The processor needs 5 to 10 seconds to get ahead after a start or a far skip, longer on a slow PC, and may not keep up at double speed."),
    "delayed": tr(" The processor is kept busy; a slow PC may not keep up."),
}
ON_PROCESSOR["mirror"] = ON_PROCESSOR["delayed"]
BEHIND = {"stock-turbo": tr("10 to 15"), "ivrit-turbo": tr("10 to 15"), "whisper-small": tr("5 to 8"), "whisper-base": tr("4 to 6")}
TOO_SLOW = tr(" Full-size speech models are too slow for the processor, so a smaller one is used.")
NOT_WAITING = tr(" Videos do not wait, so their first seconds, or those after a far skip, may have none.")
TV = tr("At most two short lines, and a dash where another person starts to speak.\nWhen people talk quickly or together, some dashes are missing or wrong.")
TRANSLATING = tr(" Translations are made on this PC and can contain mistakes.")
TRANSLATING_FAR = tr(" Translations can contain mistakes.")

NEXT_START = {"en": "Close EchoSub and open it again to see it in English.", "he": "\u200fסגרו את EchoSub ופתחו אותה שוב כדי לראות אותה בעברית."}  # for those who do not know the other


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
def mark(widget: QWidget, name: str, value: bool) -> None:
    """Sets a property that the style sheet looks at."""
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def app_name(exe: str) -> str:
    return exe.removesuffix(".exe").capitalize()


class ControlWindow(QWidget):
    """`new_session(settings, window)` makes an object with start, stop, lines, status and failed, such as LiveSession. `apps()` gives the
    program file names of apps with sound, and whether each is playing. `windows()` gives the windows to choose from. `remark()` is added to the
    status while running. `ready(heard)` sees to it that the models are here, and is false if the user does not want to download them; `wanted()` is the
    language heard for which a running session had none. `updates` is the folder for a new version. `needs` and `extension` are for the guide.
    `report(status, screens)` makes the technical details of a problem report. `outputs()` gives the sound devices. `use_keys(keys)` replaces the
    shortcut keys and returns the names of those that are not free; `key_pressed` has to be emitted with the name of a key that was pressed.

    `given` holds the subtitle file the user chose; `fitting(script, video)` and `compares(heard)` are for its dialog.

    Sessions are stopped on a helper thread, because a running transcription pass has to finish first.
    """

    key_pressed = Signal(str)  # from any thread

    _fitted = False

    def __init__(self, settings: Settings, save: Callable[[], None], overlay: SubtitleWindow, new_session: Callable,
                 apps: Callable[[], dict[str, bool]] = dict, windows: "Callable[[], list[Window]]" = list,
                 remark: Callable[[], str] = str, ready: Callable[[str | None], bool] = lambda heard: True,
                 wanted: Callable[[], str | None] = lambda: None, updates: Path = Path(),
                 needs: Callable[[], tuple[str, int]] = lambda: ("", 0), extension: Path = Path(),
                 report: Callable[[str, str], str] = lambda status, screens: "", outputs: Callable[[], list[OutputDevice]] = list,
                 use_keys: Callable[[dict[str, str]], set[str]] | None = lambda keys: set(),
                 new_file: Callable[[Settings, Path], object] | None = None, rest: Callable[[], None] = lambda: None,
                 computers: Computers | None = None,
                 given: Given | None = None, fitting: Callable | None = None, compares: Callable[[str], bool] = lambda heard: True):
        super().__init__()
        self.given, self._fitting, self._compares, self.given_dialog, self._service = given or Given(), fitting or (lambda script, video: None), compares, None, OpenSubtitles()
        self._settings, self._save, self._overlay, self._new_session = settings, save, overlay, new_session
        self._apps, self._windows, self._remark = apps, windows, remark
        self._session = None
        self._stopping: threading.Thread | None = None
        self._leave = computers.leave if computers else lambda: None
        self._share = computers.show if computers else lambda lines, running: None
        self._start_again = self._asking = False
        self._ready, self._wanted, self._heard = ready, wanted, None
        self._needs, self._extension, self.guide = needs, extension, None
        self._report, self.report = report, None
        self._outputs, self._use_keys, self._closing = outputs, use_keys, False  # keys: None where the system has none
        self.transcript = Transcript()
        self._recorded, self._recorded_mode = None, ""  # the latest session, also after it was stopped
        self.transcript_page = TranscriptPage(self.transcript)
        self.keeper = Keeper(Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)) / "EchoSub")
        self.save_all = Tick(checked=settings.save_transcripts)
        self.save_all.toggled.connect(self._save_all_changed)
        self._save_timer = QTimer(self, interval=SAVE_EVERY)
        self._save_timer.timeout.connect(self.save_transcripts)
        self._save_timer.start()
        self._new_file, self._file = new_file, None  # the file of the session, if it is about one
        self._queue: list[Path] = []  # files after this one
        self._ready_files, self._bad_files = [], []
        self.transcript_page.files_chosen.connect(self.open_files)
        self.setAcceptDrops(True)
        self.transcript_page.stop_file.connect(self._stop_files)
        self.transcript_page.name_learned.connect(self._learn_name)
        self._rest_timer = QTimer(self, interval=REST_AFTER, singleShot=True)
        self._rest_timer.timeout.connect(lambda: threading.Thread(target=rest, name="rest", daemon=True).start())
        self.setWindowTitle(tr("EchoSub (alpha)"))
        self.setPalette(dark_palette())
        self.setStyleSheet(STYLE)

        self.status = QLabel(tr("Stopped"), objectName="status", wordWrap=True)
        self.start = QPushButton(tr("Start"), objectName="start", minimumWidth=130)
        self.start.clicked.connect(self._start_or_stop)
        self.language = filled([(tr("Automatic"), "auto"), *language_items(NAMES)], settings.language)
        self.language.currentIndexChanged.connect(self._language_changed)
        self.target = filled([(tr("No translation"), ""), *language_items(TARGETS)], settings.translate_to)
        self.target.currentIndexChanged.connect(self._target_changed)
        self.both = Tick(checked=settings.show_original)
        self.both.toggled.connect(self._both_changed)
        self.tv = Tick(checked=settings.tv_captions)
        self.tv.toggled.connect(self._tv_changed)
        self.names = QLineEdit(settings.names, maxLength=NAMES_LETTERS, placeholderText=tr("Such as Dana Levi, Haifa"))
        self.names.setToolTip(tr("Names and special terms you expect to hear, with commas between them. EchoSub then recognizes and spells them better.\n"
                              "Write them as they should appear. A few that matter work best."))
        self.names.editingFinished.connect(self._names_changed)
        self.device = filled(DEVICES, settings.device)
        self.device.currentIndexChanged.connect(self._device_changed)
        self.model = filled(GENERAL, settings.model)
        self.model.setToolTip(tr("For every language but Hebrew. Smaller models are quicker and make more mistakes.\nEchoSub asks before it downloads one."))
        self.model.currentIndexChanged.connect(self._model_changed)
        self.hebrew = filled(HEBREW, settings.hebrew_model)
        self.hebrew.setToolTip(tr("Hebrew speech always uses a model of ivrit.ai. EchoSub asks before it downloads one."))
        self.hebrew.currentIndexChanged.connect(self._model_changed)
        self.output = QComboBox()
        self.output.currentIndexChanged.connect(self._output_changed)
        self.mode = Cards(MODES, settings.mode)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.app = QComboBox()
        self.app.setPlaceholderText(tr("Play something first"))
        self.app.currentIndexChanged.connect(self._app_changed)
        self.window_box = QComboBox()
        self.window_box.setPlaceholderText(tr("Open the window first"))
        self.window_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)  # titles can be long
        self.window_box.currentIndexChanged.connect(self._window_changed)
        self.delay = QDoubleSpinBox(minimum=3, maximum=60, singleStep=1, decimals=1, suffix=tr(" s"), value=settings.delay)
        self.delay.setKeyboardTracking(False)  # wait for the whole number, since each change restarts the session
        self.delay.valueChanged.connect(self._delay_changed)
        self.shift = QSpinBox(minimum=-500, maximum=500, singleStep=10, suffix=tr(" ms later"), value=round(settings.picture_later * 1000))
        self.shift.setToolTip(tr("If lips move before you hear the words, raise this. If you hear the words first, lower it.\n"
                              "Wireless headphones may need this. Takes effect while running."))
        self.shift.valueChanged.connect(self._shift_changed)
        self.code = QWidget(maximumWidth=240)
        code_text = QLineEdit(shown_code(settings.pairing_code), readOnly=True, accessibleName=tr("Code for the extension"))
        copy = QPushButton(tr("Copy"))
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(code_text.text()))
        line = QHBoxLayout(self.code)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(code_text, 1)
        line.addWidget(copy)
        self.code.setFocusProxy(code_text)
        self.wait = Tick(checked=settings.wait_for_subtitles)
        self.wait.toggled.connect(self._wait_changed)
        self.interface = filled([(tr("Same as Windows") if WINDOWS else tr("Same as the system"), ""), *((name, code) for code, name in LANGUAGES.items())], settings.interface)
        self.interface.currentIndexChanged.connect(self._interface_changed)
        self.interface_note = QLabel(objectName="note", wordWrap=True)
        self.interface_note.hide()
        self.note = QLabel(objectName="note", wordWrap=True)
        self.design = QPushButton(tr("Design…"))
        self.design.clicked.connect(self._show_design)
        self.move_button = QPushButton(tr("Move"), checkable=True)
        self.move_button.toggled.connect(self._move_toggled)
        self.guide_button = QPushButton(tr("Setup guide"))
        self.guide_button.clicked.connect(self.show_guide)
        self.report_button = QPushButton(tr("Report a problem"))
        self.report_button.clicked.connect(self.show_report)
        self.update_row = UpdateRow(updates, self.close, lambda: bool(self.transcript.recordings))
        self.keys = {name: KeyButton(getattr(settings, name), text) for name, text in KEY_NAMES.items()}
        for name, button in self.keys.items():
            button.chosen.connect(lambda keys, n=name: self._key_chosen(n, keys))
            button.listening.connect(self._key_listening)
            button.refused.connect(lambda: self.keys_note.setText(KEY_RULE))
        self.keys_note = QLabel(KEY_HELP, objectName="note", wordWrap=True)
        self.menu = Tick(checked=not WINDOWS and desktop.in_menu())
        self.menu.toggled.connect(self._menu_changed)
        self.menu_note = QLabel(objectName="note", wordWrap=True)
        self.menu_note.hide()
        self.at_start = Tick(checked=desktop.starts_with_computer())
        self.at_start.toggled.connect(self._at_start_changed)
        self.at_start_note = QLabel(tr("This could not be changed. Details are in the log."), objectName="note", wordWrap=True)
        self.at_start_note.hide()

        self.computers = ComputersPart(settings, save, computers, ready) if computers else None
        if self.computers:
            self.computers.changed.connect(self._far_changed)

        self.pages, self.nav = QStackedWidget(), {}
        self._calm = CalmWheel(self)
        home, options = self._home(), self._options()
        side = QFrame(objectName="side")
        links = QVBoxLayout(side)
        links.setContentsMargins(8, 12, 8, 12)
        links.setSpacing(4)
        group = QButtonGroup(self)
        self.home = scrolling(home)
        for (name, text, glyph), page in zip(PAGES, (self.home, self.transcript_page, scrolling(options))):
            self.pages.addWidget(page)
            self.nav[name] = link = QPushButton(icon(name, glyph), text, objectName="nav", checkable=True)
            link.toggled.connect(lambda on, p=page: on and self._turn_to(p))
            group.addButton(link)
            links.addWidget(link)
        links.addStretch(1)
        self.nav["home"].setChecked(True)
        whole = QHBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(side)
        whole.addWidget(self.pages, 1)
        for box in (self.app, self.window_box, self.language, self.target, self.model, self.hebrew, self.device, self.output):
            box.setMinimumWidth(240)
        self.setMinimumSize(600, 420)
        self.resize(720, 640)
        self.start.setFocus()
        self.key_pressed.connect(self._key)
        self._try_keys()
        self.look_for_outputs()
        self.look_for_apps()
        self._show_mode()

        overlay.moved.connect(save)
        self._timer = QTimer(self, interval=REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self._apps_timer = QTimer(self, interval=APPS_MS)
        self._apps_timer.timeout.connect(self.look_for_apps)
        self._apps_timer.timeout.connect(self.look_for_outputs)
        self._apps_timer.start()
        self._transcript_timer = QTimer(self, interval=TRANSCRIPT_MS)
        self._transcript_timer.timeout.connect(self.keep_transcript)
        self._transcript_timer.start()

    def _home(self) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(20, 18, 20, 18)
        box.setSpacing(0)
        self.key_hint = QLabel(objectName="note")
        said = QVBoxLayout()
        said.setSpacing(2)
        said.addWidget(self.status)
        said.addWidget(self.key_hint)
        top = QHBoxLayout()
        top.setSpacing(16)
        top.addWidget(self.start)
        top.addLayout(said, 1)
        self.extension_state = QLabel()
        show_code = QPushButton(tr("Show code"))
        show_code.clicked.connect(lambda: self.show_page("settings", self.code))
        self.extension_hint = QLabel(tr("On the browser's extensions page, press the round arrow on EchoSub's card. Then reload the page with the video."), objectName="note", wordWrap=True)
        self.extension_hint.hide()
        extension = QWidget()
        line = QHBoxLayout(extension)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        line.addWidget(self.extension_state)
        line.addWidget(show_code)
        self.other_state = QLabel()
        type_code = QPushButton(tr("Enter code"))
        type_code.clicked.connect(lambda: self.computers and self.show_page("settings", self.computers.far_code))
        other = side_by_side(self.other_state, type_code)
        self.from_file = QPushButton()
        self.from_file.clicked.connect(self.show_given)
        rows = {name: Row(text, control, tip) for name, text, control, tip in (
            ("app", tr("&App"), self.app, ""), ("window", tr("&Window"), self.window_box, ""), ("delay", tr("&Delay"), self.delay, ""), ("shift", tr("&Picture"), self.shift, ""),
            ("extension", tr("Browser extension"), extension, ""), ("other", tr("Other computer"), other, ""), ("language", tr("Spoken &language"), self.language, ""), ("target", tr("&Translate to"), self.target, ""),
            ("tv", tr("T&V captions"), self.tv, TV), ("given", tr("Subtitles from a file"), self.from_file, tr("Shows the subtitles of a file at the right moment, in place of those EchoSub makes.")))}
        self._only_in = {rows["app"]: ("delayed",), rows["window"]: ("mirror",), rows["delay"]: ("delayed", "mirror"), rows["shift"]: ("mirror",), rows["extension"]: ("browser",), rows["other"]: (WATCH,),
                         **{rows[name]: tuple(m for m in POSSIBLE if m != WATCH) for name in ("language", "target", "tv", "given")}}
        self._name_given()
        self.behind = Tile(tr("Behind the speech"), tr("How long after the words their subtitles come."))
        self.ahead = Tile(tr("Ready ahead"), tr("YouTube: how much of the video already has subtitles. Delayed sound: how much is held back."))
        self.works_on, self.listens_to = Tile(tr("Works on")), Tile(tr("Listens to"))
        tiles = QGridLayout()
        tiles.setSpacing(8)
        for i, tile in enumerate((self.behind, self.ahead, self.works_on, self.listens_to)):
            tiles.addWidget(tile, i // 2, i % 2)
            tiles.setColumnStretch(i % 2, 1)
        self.last = QLabel(objectName="last", wordWrap=True, textFormat=Qt.TextFormat.PlainText, accessibleName=tr("Last subtitles"))
        self.last.setFixedHeight(3 * self.last.fontMetrics().lineSpacing() + 34)  # a height that follows the text would move everything around
        box.addLayout(top)
        box.addSpacing(14)
        box.addWidget(self.mode)
        box.addSpacing(8)
        box.addWidget(self.note)
        for row in rows.values():
            box.addWidget(row)
            if row is rows["extension"]:
                box.addWidget(self.extension_hint)
        box.addSpacing(14)
        box.addLayout(tiles)
        box.addWidget(heading(tr("Last subtitles")))
        box.addSpacing(4)
        box.addWidget(self.last)
        box.addStretch(1)
        self._calm.watch(page)
        return page

    def _options(self) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(20, 6, 20, 18)
        box.setSpacing(0)
        self.model_row, self.hebrew_row = Row(tr("&Model for other languages"), self.model), Row(tr("&Hebrew model"), self.hebrew)
        self.names.setMinimumWidth(260)
        sizes = QWidget()
        both = QHBoxLayout(sizes)
        both.setContentsMargins(0, 0, 0, 0)
        both.addWidget(self.keys["key_smaller"])
        both.addWidget(self.keys["key_larger"])
        help_line = QHBoxLayout()
        help_line.setSpacing(8)
        help_line.setContentsMargins(0, 8, 0, 8)
        help_line.addWidget(self.guide_button)
        help_line.addWidget(self.report_button)
        help_line.addStretch(1)
        for title, parts in (
                ("EchoSub", (Row(tr("Language of this &window"), self.interface), self.interface_note)),
                (tr("Speech"), (self.hebrew_row, self.model_row, Row(tr("&Run on"), self.device),
                            Row(tr("&Sound device for Live"), self.output, tr("What Live listens to. The other uses take the sound of one app or of YouTube.")), Row(tr("&Names"), self.names))),
                *(((tr("Two computers"), (self.computers,)),) if self.computers else ()),
                (tr("Subtitles"), (Row(tr("Font, colors, background, size"), self.design), Row(tr("Position on the screen"), self.move_button),
                               Row(tr("Show the &original with a translation"), self.both),
                               Row(tr("Save every &transcript"), self.save_all, tr("As SRT files in the folder EchoSub in your documents, while subtitles run and when you close EchoSub")))),
                ("YouTube", (Row(tr("&Wait for the first subtitles"), self.wait, tr("A video stops for a moment at its start, or after you skip far, until its subtitles are ready.\n"
                                 "Pressing play goes on at once. Advertisements and live streams never wait.")), Row(tr("&Code for the extension"), self.code))),
                (tr("Shortcut keys"), (Row(KEY_NAMES["key_start"], self.keys["key_start"]), Row(KEY_NAMES["key_hide"], self.keys["key_hide"]),
                                   Row(tr("Smaller or larger letters"), sizes), self.keys_note)),
                (tr("This computer"), (Row(tr("Start EchoSub with the com&puter"), self.at_start, tr("Its window is then minimized. Useful on a computer that works for others.")), self.at_start_note,
                                   *(() if WINDOWS else (Row(tr("Show EchoSub in the &menu of programs"), self.menu), self.menu_note)))),
                (tr("Help"), (help_line, self.update_row))):
            if title == tr("Shortcut keys") and not self._use_keys:
                parts = self._keys_of_desktop()
            box.addWidget(heading(title))
            for part in parts:
                box.addWidget(part) if isinstance(part, QWidget) else box.addLayout(part)
        box.addStretch(1)
        self._calm.watch(page)
        return page

    @staticmethod
    def _keys_of_desktop() -> tuple[QWidget, ...]:
        """Where programs cannot have shortcut keys, the desktop can still call EchoSub."""
        note = QLabel(tr("This desktop (Wayland) gives programs no shortcut keys. It can call EchoSub instead: add a shortcut in its own keyboard settings, with one of these commands."),
                      objectName="note", wordWrap=True)
        rows = []
        for word, name in (("start", "key_start"), ("hide", "key_hide"), ("smaller", "key_smaller"), ("larger", "key_larger")):
            text = QLineEdit(desktop.command("--press", word), readOnly=True, accessibleName=KEY_NAMES[name])
            text.setMinimumWidth(320)
            text.setCursorPosition(0)
            rows.append(Row(KEY_NAMES[name], text))
        return note, *rows

    def _at_start_changed(self, on: bool) -> None:
        try:
            desktop.start_with_computer(on)
            self.at_start_note.hide()
        except OSError as e:
            log.warning("starting with the computer: %s", e)
            self.at_start_note.show()

    def _menu_changed(self, on: bool) -> None:
        try:
            desktop.add_to_menu() if on else desktop.remove_from_menu()
        except OSError as e:
            log.warning("the menu entry: %s", e)
            self.menu_note.setText(tr("The menu entry could not be changed. Details are in the log."))
            self.menu_note.show()
        else:
            self.menu_note.hide()

    def show_page(self, name: str, part: QWidget | None = None) -> None:
        self.nav[name].setChecked(True)
        if part:
            QTimer.singleShot(0, part, lambda: (self.pages.currentWidget().ensureWidgetVisible(part), part.setFocus()))  # once the page has its size

    def _turn_to(self, page: QWidget) -> None:
        if page is self.transcript_page:
            self.keep_transcript()
        self.pages.setCurrentWidget(page)

    def _show_design(self) -> None:
        DesignDialog(self._settings, self._save, self._overlay, self).open()

    def _key_listening(self, on: bool) -> None:
        if on:
            self._use_keys({})
            self.keys_note.setText(KEY_HELP)
        else:
            self._try_keys()

    def _key_chosen(self, name: str, keys: str) -> None:
        setattr(self._settings, name, keys)
        self._save()

    def _try_keys(self) -> None:
        """Another program may have a key already. Then the button and the text below say so."""
        if not self._use_keys:
            return
        keys = {name: getattr(self._settings, name) for name in KEYS}
        taken = self._use_keys(keys)
        for name, button in self.keys.items():
            mark(button, "failed", name in taken)
        used = tr(" and ").join(dict.fromkeys(keys[n] for n in KEYS if n in taken))
        self.keys_note.setText((tr("{used} cannot be used, because something else already has it. Choose other keys.", used=used) if len(taken) == 1 else
                                tr("{used} cannot be used, because something else already has them. Choose other keys.", used=used)) if used else KEY_HELP)
        self.key_hint.setText(tr("{key} also starts and stops", key=keys['key_start']) if keys["key_start"] and "key_start" not in taken else "")

    def _key(self, name: str) -> None:
        """A shortcut key was pressed, perhaps over a full-screen video. Says what it did, because this window may not be seen."""
        if self._closing:
            return
        if name == "show":  # EchoSub was started a second time
            if QGuiApplication.platformName() == "xcb" and self.isVisible():
                desktop.bring_forward(int(self.winId()))  # and nothing from Qt: with both, GNOME often minimized the window again at once
                return
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
            self.show()
            self.raise_()
            self.activateWindow()
        elif QApplication.activeModalWidget():
            self._overlay.say(tr("EchoSub has a window open that needs you first"))
        elif name == "key_start":
            running = self._session is not None
            if not self.start.isEnabled():
                self._overlay.say(tr("Subtitles are still stopping") if self._stopping else tr("Choose in EchoSub what to delay first"))
                return
            self.start.click()
            if (self._session is not None) != running:
                self._overlay.say(tr("Subtitles stopped") if running else tr("Subtitles are starting"))
        elif name == "key_hide":
            if self._session is None:
                self._overlay.say(tr("Subtitles are not running"))
                return
            self._overlay.set_hidden(not self._overlay.hidden)
            self._overlay.say(tr("Subtitles hidden") if self._overlay.hidden else tr("Subtitles shown"))
        else:
            low, high = LIMITS["font_size"]
            size = self._settings.font_size + (SIZE_STEP if name == "key_larger" else -SIZE_STEP)
            self._settings.font_size = min(high, max(low, size))
            self._overlay.place()
            self._overlay.say(tr("Letter size {font_size}", font_size=self._settings.font_size))
            self._save()

    def _start_or_stop(self) -> None:
        if self._session:
            self._queue.clear()
            return self._stop()
        self._file = None
        self._begin()

    def open_files(self, paths: list[Path]) -> None:
        """Subtitles for files, one after the other. They appear in the transcript, each as a recording of its own."""
        if paths and self._free_for_files():
            self._ready_files, self._bad_files = [], []
            self._file, *self._queue = paths
            self._begin()

    def _free_for_files(self) -> bool:
        return self._new_file is not None and self._session is None and self._stopping is None and not self._asking and not self._queue

    def _stop_files(self) -> None:
        self._queue.clear()
        if self._session and self._file:
            self._stop()

    def _files_done(self) -> str:
        ready, bad = self._ready_files, self._bad_files
        said = [] if not ready else [tr("Subtitles for {name} are ready. Save them below.", name=ready[0])] if len(ready) == 1 else [tr("Subtitles for {count} files are ready. Save them all beside the files, or one by one.", count=len(ready))]
        return "\n".join(said + bad)

    def dragEnterEvent(self, event) -> None:
        files = self._dropped(event)
        if files and (files[0].suffix.lower() in ENDINGS or self._free_for_files()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        files = self._dropped(event)
        event.acceptProposedAction()
        if files[0].suffix.lower() in ENDINGS:
            QTimer.singleShot(0, self, lambda: (self.show_given(), self.given_dialog.read(files[0])))
            return
        self.show_page("transcript")
        QTimer.singleShot(0, self, lambda: self.open_files(files))  # a question about a download must not keep the other program waiting

    @staticmethod
    def _dropped(event) -> list[Path]:
        return [p for u in event.mimeData().urls() if u.isLocalFile() and (p := Path(u.toLocalFile())).is_file()]

    def _begin(self, goes_on: bool = False) -> None:
        self._asking = True  # a dialog may be open now, while the timers go on
        try:
            if not (self._settings.mode == WATCH and not self._file) and not self._ready(self._heard):  # to watch, no model is needed
                return
        finally:
            self._asking = False
        self.keep_transcript()  # the last words of the session before
        if not goes_on:
            self._overlay.set_hidden(False)
        self.transcript.begin(goes_on and self._settings.mode == self._recorded_mode)
        self._rest_timer.stop()
        self._session = self._new_file(self._settings, self._file) if self._file else self._new_session(self._settings, self._chosen_window())
        self._recorded, self._recorded_mode = self._session, self._settings.mode
        if not self._file:
            know_all_letters()
        self._session.start()
        self.refresh()

    def keep_transcript(self) -> None:
        """Also after Stop, because the last words come while a session ends."""
        if self._recorded:
            self.transcript.update(self._recorded.sources())

    def save_transcripts(self, wait: bool = False) -> None:
        if self._settings.save_transcripts:
            self.keep_transcript()
            self.keeper.save(self.transcript.recordings, wait)
            self.transcript_page.explain(tr("Transcripts could not be saved in {folder}: {failed}", folder=self.keeper.folder, failed=self.keeper.failed) if self.keeper.failed
                                         else tr("Saved by itself in {folder}", folder=self.keeper.folder))
        else:
            self.transcript_page.explain()

    def _save_all_changed(self, on: bool) -> None:
        self._settings.save_transcripts = on
        self._save()
        self.save_transcripts()

    def show_given(self) -> None:
        if not self.given_dialog:
            language = self._settings.translate_to or LANGUAGE
            self.given_dialog = GivenDialog(self.given, self._service, self._fitting, self._compares, lambda: self._session is not None, self._about, language, self)
            self.given_dialog.changed.connect(self._name_given)
        self.given_dialog.show()  # beside the windows, because the video goes on
        self.given_dialog.raise_()

    def _about(self) -> str:
        """The name of what is watched, to search for."""
        sources = self._session.sources() if self._session and self._settings.mode == "browser" else []
        return sources[-1].title if sources else ""

    def _name_given(self) -> None:
        script = self.given.script
        self.from_file.setText(self.from_file.fontMetrics().elidedText(script.title, Qt.TextElideMode.ElideMiddle, 210) if script else tr("Choose…"))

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
        self._leave()
        self._stopping = threading.Thread(target=session.stop, name="stop-session")
        self._stopping.start()
        self.refresh()

    def _language_changed(self) -> None:
        self._settings.language, self._heard = self.language.currentData(), None
        self._show_mode()
        self._changed()

    def _device_changed(self) -> None:
        self._settings.device = self.device.currentData()
        if self.computers:
            self.computers.refresh()
        self._show_mode()
        self._changed()

    @property
    def busy(self) -> bool:
        return self._session is not None

    @property
    def reading(self) -> bool:
        """A file is being worked on: no sound plays, so nothing else keeps the computer awake."""
        return self._file is not None

    @property
    def watching(self) -> bool:
        """Nothing plays here, but the subtitles are to be seen all the time."""
        return self._session is not None and self._file is None and self._settings.mode == WATCH

    def _far_changed(self) -> None:
        if self._settings.device == "far" or self._settings.mode == WATCH:
            self._changed()

    def _output_changed(self) -> None:
        self._settings.output = self.output.currentData()
        if self._settings.mode == "live":
            self._changed()
        else:
            self._save()

    def _model_changed(self) -> None:
        self._settings.model, self._settings.hebrew_model = self.model.currentData(), self.hebrew.currentData()
        self._show_mode()
        self._changed()

    def _target_changed(self) -> None:
        self._settings.translate_to = self.target.currentData()
        self._show_mode()
        self._changed()

    def _learn_name(self, name: str) -> None:
        name = " ".join(name.replace(",", " ").replace(";", " ").split())
        if tidy_names(f"{self._settings.names}, {name}").split(", ")[-1:] != [name] and name not in self._settings.names.split(", "):
            self.transcript_page.say(tr("Changed. Names is full: make room under Settings to add it there."))
            return
        self.names.setText(f"{self._settings.names}, {name}")
        self._names_changed()

    def _interface_changed(self) -> None:
        self._settings.interface = self.interface.currentData()
        self._changed()
        chosen = choose(self._settings.interface)
        self.interface_note.setText(NEXT_START[chosen])
        self.interface_note.setVisible(chosen != LANGUAGE)

    def _names_changed(self) -> None:
        names = tidy_names(self.names.text())
        self.names.setText(names)
        if names != self._settings.names:
            self._settings.names = names
            self._changed()

    def _wait_changed(self, wait: bool) -> None:
        self._settings.wait_for_subtitles = wait
        self._show_mode()
        self._changed()

    def _tv_changed(self, tv: bool) -> None:
        self._settings.tv_captions = tv
        self._overlay.place()
        self._changed()

    def _both_changed(self, both: bool) -> None:
        self._settings.show_original = both
        self._overlay.place()
        self._changed()

    def _changed(self) -> None:
        self._save()
        if self._session and not self._file:  # a running session keeps its settings, so begin a new one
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
        for row, modes in self._only_in.items():
            row.setVisible(mode in modes)
        self.model_row.setVisible(self._settings.language != "he")
        self.hebrew_row.setVisible(self._settings.language in ("auto", "he"))
        if mode == WATCH:
            self.note.setText(NOTES[mode])
            return self._fit()
        note, speed = NOTES[mode], "cuda"
        if catalog.device(self._settings) == "cpu":
            speed = (catalog.hebrew if self._settings.language == "he" else catalog.general)(self._settings)
            note = ON_PROCESSOR[mode].format(BEHIND[speed]) if mode == "live" else note + ON_PROCESSOR[mode]
        if mode in ("delayed", "mirror") and self._settings.delay < BEST_EFFORT[speed]:
            note += BEST_EFFORT_NOTE.format(BEST_EFFORT[speed])
        if catalog.too_slow(self._settings):
            note += TOO_SLOW
        if self._settings.translate_to:
            note += TRANSLATING_FAR if self._settings.device == "far" else TRANSLATING
        if mode == "browser" and not self._settings.wait_for_subtitles:
            note += NOT_WAITING
        self.note.setText(note)
        self._fit()

    def show_minimized(self) -> None:
        """With its height already right: GNOME minimizes a window again that changes its size just after it was opened."""
        for _ in range(2):  # text may need fewer lines once there is no scroll bar
            self.grab()  # lays out everything, though nothing is seen yet
            self._grow(40)
        self._fitted = QGuiApplication.platformName() == "xcb"
        self.showMinimized()

    def _fit(self) -> None:
        """Makes the window high enough for all of Home, as far as the screen has room; then the page scrolls."""
        if not self.isVisible() or self.isMinimized() or self.isMaximized() or self.isFullScreen():
            return
        self._fitted = True
        if self._grow(self.frameGeometry().height() - self.height()):
            room = self.screen().availableGeometry()
            if (below := self.frameGeometry().bottom() - room.bottom()) > 0:
                self.move(self.x(), max(room.top(), self.y() - below))

    def _grow(self, frame: int) -> bool:
        page, room = self.home.widget(), self.screen().availableGeometry()
        page.layout().activate()
        width = self.pages.width() - self.home.verticalScrollBar().sizeHint().width()  # with a bar text may need one more line, and then the bar would stay
        lacking = page.layout().totalHeightForWidth(width) - self.pages.height()
        if lacking > 0:
            self.resize(self.width(), min(self.height() + lacking, room.height() - frame))
        return lacking > 0

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and not self._fitted:  # it started minimized
            QTimer.singleShot(0, self, self._fit)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self, self._fit)  # its frame is known only then

    def look_for_outputs(self) -> None:
        """Keep the list of sound devices current. A chosen one that is away stays chosen, and Live waits for it."""
        if self.output.view().isVisible():
            return
        shown, chosen = [(tr("The one Windows uses") if WINDOWS else tr("The one the system uses"), ""), *((d.name, d.id) for d in self._outputs())], self._settings.output
        if chosen not in [code for _, code in shown]:
            shown.append((tr("Chosen device, not connected"), chosen))
        if shown != [(self.output.itemText(i), self.output.itemData(i)) for i in range(self.output.count())]:
            self.output.blockSignals(True)
            self.output.clear()
            for text, code in shown:
                self.output.addItem(text, code)
            self.output.setCurrentIndex(self.output.findData(chosen))
            self.output.blockSignals(False)

    def _listens(self) -> str:
        mode = self._settings.mode
        if self._session and self._file:
            return self._file.name
        if mode == "browser":
            return "YouTube"
        if mode == WATCH:
            return "–"
        if mode == "live":
            if self._settings.output:
                return self.output.currentText()
            return next((d.name for d in self._outputs() if d.is_default), self.output.itemText(0))
        return app_name(self._settings.app) if self._settings.app else "–"

    def _show_numbers(self) -> None:
        session = self._session
        m = session.measures() if session and not session.failed else Measures()
        self.behind.show_value("–" if m.behind is None else tr("On time") if m.behind < 0.05 and self._settings.mode != "live" else tr("{seconds:.1f} s", seconds=m.behind))
        self.ahead.show_value(tr("{seconds:.0f} s", seconds=m.ahead) if m.ahead is not None else tr("Not in Live") if self._settings.mode == "live" else "–")
        if self._settings.mode == WATCH:
            text = tr("Its code is missing") if not self._settings.far_code else getattr(session, "name", "") or tr("Checked after Start")
            if text != self.other_state.text():
                self.other_state.setText(text)
        self.works_on.show_value(tr("Another computer") if self._settings.mode == WATCH and not self._file else {"cuda": tr("Graphics card"), "cpu": tr("Processor"), "far": tr("Another computer")}[catalog.device(self._settings)])
        self.listens_to.show_value(self._listens())
        if self.computers:
            self.computers.refresh()
        old = bool(self._settings.mode == "browser" and session and session.extension and session.outdated)
        self.extension_hint.setVisible(old)
        if self._settings.mode == "browser":
            state = {None: tr("Waiting for a page with a video"), True: tr("Connected"), False: tr("Its code is wrong")}[session.extension] if session else tr("Checked after Start")
            if old:
                state = tr("Out of date")
            if state != self.extension_state.text():
                self.extension_state.setText(state)

    def _show_last(self, lines: list) -> None:
        """Stays after the subtitles are gone from the screen."""
        said = [c for c in lines if c.id >= 0]  # the others are messages of EchoSub
        if said and (text := "\n".join(c.text for c in said)) != self.last.text():
            self.last.setLayoutDirection(Qt.LayoutDirection.RightToLeft if said[-1].language in RIGHT_TO_LEFT else Qt.LayoutDirection.LeftToRight)
            self.last.setText(text)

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
        shown = [(tr("{name}, playing", name=app_name(exe)) if found.get(exe) else app_name(exe), exe) for exe in wanted]
        if shown != [(self.app.itemText(i), self.app.itemData(i)) for i in range(self.app.count())]:
            self.app.blockSignals(True)
            self.app.clear()
            for text, exe in shown:
                self.app.addItem(text, exe)
            self.app.setCurrentIndex(self.app.findData(chosen))
            self.app.blockSignals(False)

    def _move_toggled(self, moving: bool) -> None:
        self._overlay.set_moving(moving)
        self.move_button.setText(tr("Done moving") if moving else tr("Move"))

    def _chosen_window(self) -> "Window | None":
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
            self._rest_timer.start()
            self.save_transcripts()
            if self._start_again:
                self._start_again = False
                self._begin(goes_on=True)
                return
            if self._queue:
                self._file = self._queue.pop(0)
                self._begin()
                return
        session = self._session
        if session and session.failed and self._heard is None and (heard := self._wanted()):
            self._heard, self._start_again = heard, True  # asks for the model of the language that was heard, then goes on
            self._stop()
            return
        if self._file:
            if session and (session.finished or session.failed):
                if session.finished and not any(c.text.strip() for c in session.cues.all()):
                    self._bad_files.append(tr("No speech was found in {name}.", name=self._file.name))
                elif session.finished:
                    self._ready_files.append(self._file.name)
                else:
                    self._bad_files.append(session.status())
                self.keep_transcript()
                self._file = None
                self._stop()
                self.transcript_page.show_progress(None, self._files_done())
                return
            if session:
                self.transcript_page.show_progress(session.share, session.status() + (tr(". {count} more after it", count=len(self._queue)) if self._queue else ""))
            elif not self._start_again and not self._asking:  # stopped by the user, or a download was not wanted
                self._file = None
                self._queue.clear()
                self.transcript_page.show_progress(None, tr("Stopped. What was ready is below.") if self.transcript.recordings else "")
        self.transcript_page.from_file.setEnabled(self._free_for_files())
        lines = session.lines() if session else []
        self._overlay.set_lines(lines)
        self._show_last(lines)
        self._show_numbers()
        failed = bool(session and session.failed)
        self._share(lines, session is not None and not failed and not self._file and self._settings.mode != WATCH)  # what comes from there does not go on to others
        text = session.status() if session else tr("Stopping…") if self._stopping else tr("Stopped")
        if session and not failed and (remark := self._remark()):
            text += f" ({remark})"
        if session and self._overlay.hidden:
            text += tr(" (subtitles hidden)")
        self.status.setText(aligned(text))
        self.start.setText(tr("Stop") if session else tr("Start"))
        ready = {"live": True, "browser": True, "delayed": bool(self._settings.app), "mirror": self._chosen_window() is not None, WATCH: bool(self._settings.far_code)}[self._settings.mode]
        fitting = self.given_dialog is not None and self.given_dialog.fitting  # it uses the speech model
        self.start.setEnabled(self._stopping is None and not fitting and not self._asking and (session is not None or ready))
        self.guide_button.setEnabled(self.start.text() == tr("Start") and self._stopping is None and not self._asking)  # both would use the browser connection
        mark(self.start, "running", bool(session))
        mark(self.status, "failed", failed)

    def closeEvent(self, event) -> None:
        self._closing = True
        self._timer.stop()
        self._apps_timer.stop()
        self._transcript_timer.stop()
        self._save_timer.stop()
        self._start_again = False
        for dialog in (self.guide, self.report, self.given_dialog):
            if dialog:
                dialog.close()
        self._overlay.hide()
        self.hide()
        if self._session:
            self._stop_and_wait()
        elif self._stopping:
            self._stopping.join()
        self.save_transcripts(wait=True)
        event.accept()

    def _stop_and_wait(self) -> None:
        session, self._session = self._session, None
        self._leave()
        session.stop()
