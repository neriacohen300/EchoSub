"""Start-up, wiring and shutdown."""

import ctypes
import logging
import logging.handlers
import sys
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from . import calls, catalog, config, desktop, report, updates
from .audio.devices import DeviceWatcher
from .audio.loopback import LoopbackSource
from .awake import Awake
from .bridge import pairing
from .far.together import Computers, own
from .gui.control import ControlWindow, app_name
from .gui.download import DownloadDialog
from .gui.style import speak, use_dark
from .modes.browser import BrowserSession
from .modes.file import FileSession
from .modes.fit import Fit
from .modes.live import LiveSession
from .modes.watch import WatchSession
from .overlay.window import SubtitleWindow
from .places import data_path
from .subtitles.given import Given
from .texts import tr
from .transcribe import whisper_engine
from .transcribe.download import LIBRARY, arrived, missing
from .transcribe.speakers import SpeakerChanges
from .transcribe.whisper_engine import WhisperEngine
from .translate.engine import Translation, Translator, model_for

if sys.platform == "win32":
    from .audio import app_volume
    from .hotkeys import Hotkeys
    from .modes.windows import Window, list_windows
else:
    from .audio import held as app_volume

    if "mirror" in config.MODES:
        from .modes.x11_windows import Window, list_windows
    else:
        list_windows = list
if "delayed" in config.MODES:
    from .modes.delayed import DelayedSession
if "mirror" in config.MODES:
    from .modes.mirror import MirrorSession

log = logging.getLogger(__name__)

PAUSE = 300.0  # s without work for other computers, after which this one may fall asleep
REST = 600.0  # s without work for other computers, after which the models may leave the memory
APP_ID = "EchoSub"  # also in installer/echosub.iss
ROOT = Path(__file__).resolve().parents[2]


def models_folder() -> Path:
    """Beside the program if there is such a folder. Otherwise with the user's data, so that updating the program does not remove gigabytes."""
    own = ROOT / "models"
    return own if own.is_dir() else data_path() / "models"


FOLDER = models_folder()
MODELS = {"en": FOLDER / "stock-turbo", "he": FOLDER / "ivrit-turbo"}


def data_folder() -> Path:
    folder = data_path()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def start_logging(folder: Path) -> None:
    """Logs never contain what was said."""
    folder.mkdir(exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(folder / "echosub.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("faster_whisper").setLevel(logging.WARNING)
    sys.excepthook = lambda *error: log.critical("unexpected error", exc_info=error)


def check(control: ControlWindow) -> None:
    """For `--check`: loads every library, uses each once, and closes again. Needs no models. An error ends the program with code 1."""
    import av
    import numpy as np
    import sentencepiece

    from .audio.devices import list_outputs
    from .modes.picture import HELPER
    from .transcribe.vad import find_speech

    find_speech(np.zeros(16000, np.float32))
    print("libraries work:", av.__version__, sentencepiece.__version__, "| card:", catalog.has_graphics_card(), "| outputs:", len(list_outputs()),
          "| window helper:", HELPER.is_file(), "| models in:", FOLDER, flush=True)
    QTimer.singleShot(0, control.close)  # only once the event loop runs, or nothing would end it


def extension_folder() -> Path:
    try:
        return desktop.extension()
    except OSError as e:
        log.warning("the browser extension could not be copied: %s", e)
        return ROOT / "extension"


def shortcut_keys(pressed):
    """None where programs cannot have any."""
    if sys.platform == "win32":
        return Hotkeys(pressed)
    if desktop.wayland() or not desktop.x11():
        return None
    from .x11_keys import Hotkeys as Keys

    try:
        return Keys(pressed)
    except OSError as e:
        log.warning("no shortcut keys: %s", e)
        return None


def main() -> int:
    if "--press" in sys.argv:
        return not calls.call(data_folder(), sys.argv[-1])
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)  # its own entry in the taskbar, not Python's
    desktop.prepare()
    app = QApplication(sys.argv[:1])
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "gui/echosub.ico")))
    app.setApplicationName("EchoSub")
    if sys.platform != "win32":
        app.setDesktopFileName(desktop.ENTRY)
    use_dark(app)
    speak(app)
    folder = data_folder()
    start_logging(folder / "logs")
    lock = QLockFile(str(folder / "running.lock"))
    if not lock.tryLock(100):  # a second copy would load the models twice and fill the graphics card
        if "--minimized" in sys.argv:  # nobody asked for the window
            return 1
        if sys.platform == "win32":
            ctypes.windll.user32.AllowSetForegroundWindow(-1)  # Windows gives this right to the program that was just started, which is this one
        if not calls.call(folder, "show"):
            QMessageBox.information(None, "EchoSub", tr("EchoSub is already running."))
        return 1
    if sys.platform == "win32":
        ctypes.windll.kernel32.CreateMutexW(None, False, APP_ID)  # tells the installer that EchoSub is running; Windows removes it at the end
    whisper_engine.library_folder = FOLDER / LIBRARY
    updates.tidy(folder / "updates")
    path = config.config_file()
    new_user = not path.exists()
    settings = config.load(path)
    if not pairing.is_code(settings.pairing_code):
        settings.pairing_code = pairing.new_code()
        config.save(settings, path)
    engine, translator, speakers = WhisperEngine(MODELS), Translator(FOLDER), SpeakerChanges(FOLDER / catalog.SPEAKERS)
    overlay = SubtitleWindow(settings)
    app.setQuitOnLastWindowClosed(True)
    marker = folder / "volumes.json"

    computers = Computers(settings, lambda: config.save(settings, path), engine, translator, FOLDER, folder / "computer.json")
    mine = own(settings)
    engine.use(catalog.device(mine), catalog.speech_models(mine, FOLDER))  # others may ask before a session of our own
    translator.use(catalog.device(mine), catalog.translation_quality(mine))

    comparing = [translator]  # what translates speech to compare it with a subtitle file; another computer may do it
    given = Given(lambda text, heard, language: comparing[0].translate(text, heard, language))

    def prepared(s: config.Settings):
        """The engine, language, translation and speaker model of a new session, after the engine was told what is wanted."""
        language, tv = None if s.language == "auto" else s.language, speakers if s.tv_captions else None
        device = catalog.device(s)  # the session before has ended
        if device == "far":
            far, far_translator = computers.models(s.names)
            comparing[0] = far_translator
            return far, language, Translation(far_translator, s.translate_to, s.show_original) if s.translate_to else None, tv
        engine.use(device, catalog.speech_models(s, FOLDER), language)
        engine.names, comparing[0] = s.names, translator
        translator.use(device, catalog.translation_quality(s))
        translate = Translation(translator, s.translate_to, s.show_original) if s.translate_to else None
        if not translate and not computers.clients and not given.script:
            translator.free()
        return engine, language, translate, tv

    def new_file(s: config.Settings, file: Path):
        work, language, translate, tv = prepared(s)
        return FileSession(work, language, file, translate=translate, tv=tv)

    def fitting(script, video: Path):
        if not ready(None):
            return None
        work, language, _, _ = prepared(settings)
        return Fit(work, language, script, video, lambda text, heard: given.translated(text, heard))

    def compares(heard: str) -> bool:
        """Asks for the model that translates what is spoken to the language of the subtitle file."""
        name = model_for(heard, given.script.language, catalog.translation_quality(settings)) if given.script and given.script.language else None
        if name is None or settings.device == "far":
            return False
        return not missing(FOLDER, [name]) or bool(DownloadDialog(missing(FOLDER, [name]), FOLDER, what=catalog.describe([name]), parent=QApplication.activeModalWidget() or control).exec())

    def rest() -> None:
        """Nothing ran for a while. Other programs can use the memory better."""
        computers.remember()
        if time.monotonic() - computers.last_work < REST:
            return
        engine.free()
        translator.free()

    def new_session(s: config.Settings, window: "Window | None"):
        if s.mode == "watch":
            return WatchSession(computers.watched())
        work, language, translate, tv = prepared(s)
        if s.mode == "live":
            return LiveSession(work, language, LoopbackSource(s.output or None), translate=translate, tv=tv, given=given)
        if s.mode == "browser":
            return BrowserSession(work, language, s.pairing_code, translate=translate, wait=s.wait_for_subtitles, tv=tv, given=given)
        if s.mode == "mirror":
            return MirrorSession(work, language, app_name(window.exe), window, s.delay, marker, picture_later=s.picture_later, translate=translate, tv=tv, given=given)
        exe = s.app
        return DelayedSession(work, language, app_name(exe), lambda e: e.exe == exe, s.delay, marker, translate=translate, tv=tv, given=given)

    def lacking(heard: str | None = None) -> list[str]:
        """Models that the chosen settings need and that are not here."""
        return [n for n in catalog.needed(settings, heard) if missing(FOLDER, [n])]

    def needs() -> tuple[str, int]:
        names = lacking()
        return catalog.describe(names), sum(f.size - arrived(f) for f in missing(FOLDER, names))

    def ready(heard: str | None) -> bool:
        """Asks for what is lacking."""
        if not (names := lacking(heard)):
            return True
        above = QApplication.activeModalWidget() or control  # perhaps the guide
        return bool(DownloadDialog(missing(FOLDER, names), FOLDER, what=catalog.describe(names), parent=above).exec())

    def apps() -> dict[str, bool]:
        """Asked every few seconds while nothing runs, so it also puts back volumes left over from a crash or a closed app."""
        try:
            app_volume.restore(marker)
            return app_volume.apps_with_sound()
        except OSError as e:
            log.warning("the Volume Mixer could not be read: %s", e)
            return {}

    apps()
    watcher = DeviceWatcher(lambda devices: None)  # listing them takes 40 ms, too long for the windows' own thread
    watcher.start()
    hotkeys = shortcut_keys(lambda name: control.key_pressed.emit(name))
    control = ControlWindow(settings, lambda: config.save(settings, path), overlay, new_session, apps, list_windows,
                            lambda: tr("with less precision, because the graphics card is short of memory") if engine.reduced else "",
                            ready, lambda: engine.wanted, folder / "updates", needs, extension_folder(),
                            lambda status, screens: report.make(settings, FOLDER, folder / "logs", status, screens),
                            lambda: watcher.devices, hotkeys.use if hotkeys else None, new_file, rest, computers, given, fitting, compares)
    control.show_minimized() if "--minimized" in sys.argv else control.show()
    watch = QTimer(control, interval=60_000)  # after a session the window sees to it; this is for work for other computers only
    watch.timeout.connect(lambda: rest() if computers.serving and computers.last_work and not control.busy else None)
    watch.start()
    awake = Awake()
    care = QTimer(control, interval=20_000)
    care.timeout.connect(lambda: awake.keep(control.reading or bool(computers.last_work) and time.monotonic() - computers.last_work < PAUSE, control.watching))
    care.start()
    try:
        listener = calls.Listening(folder, control.key_pressed.emit)
    except OSError as e:
        log.warning("a second start will not be noticed: %s", e)
        listener = None
    try:
        desktop.follow()
    except (OSError, UnicodeDecodeError) as e:
        log.warning("the entries of the desktop still name the old place of EchoSub: %s", e)
    log.info("started")
    if "--check" in sys.argv:
        try:
            check(control)
        except Exception:
            traceback.print_exc()
            return 1
    elif new_user:
        control.show_guide()
    code = app.exec()
    if hotkeys:
        hotkeys.stop()
    if listener:
        listener.stop()
    watcher.stop()
    computers.stop()
    awake.keep(False)
    log.info("closed")
    if control.update_row.setup:
        updates.install(control.update_row.setup)
    return code
