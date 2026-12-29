"""Start-up, wiring and shutdown."""

import ctypes
import logging
import logging.handlers
import os
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from . import catalog, config, report, updates
from .audio import app_volume
from .audio.devices import DeviceWatcher
from .audio.loopback import LoopbackSource
from .bridge import pairing
from .gui.control import ControlWindow, app_name
from .gui.download import DownloadDialog
from .gui.style import speak, use_dark
from .hotkeys import Hotkeys
from .modes.browser import BrowserSession
from .modes.delayed import DelayedSession
from .modes.file import FileSession
from .modes.live import LiveSession
from .modes.mirror import MirrorSession
from .modes.windows import Window, list_windows
from .overlay.window import SubtitleWindow
from .texts import tr
from .transcribe import whisper_engine
from .transcribe.download import LIBRARY, arrived, missing
from .transcribe.speakers import SpeakerChanges
from .transcribe.whisper_engine import WhisperEngine
from .translate.engine import Translation, Translator

log = logging.getLogger(__name__)

APP_ID = "EchoSub"  # also in installer/echosub.iss
ROOT = Path(__file__).resolve().parents[2]


def models_folder() -> Path:
    """Beside the program if there is such a folder. Otherwise with the user's data, so that updating the program does not remove gigabytes."""
    own = ROOT / "models"
    return own if own.is_dir() else data_path() / "models"


def data_path() -> Path:
    return Path(os.environ.get("ECHOSUB_DATA") or Path(os.environ["LOCALAPPDATA"]) / "EchoSub")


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


def main() -> int:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)  # its own entry in the taskbar, not Python's
    app = QApplication(sys.argv[:1])
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "gui/echosub.ico")))
    app.setApplicationName("EchoSub")
    use_dark(app)
    speak(app)
    folder = data_folder()
    start_logging(folder / "logs")
    lock = QLockFile(str(folder / "running.lock"))
    if not lock.tryLock(100):  # a second copy would load the models twice and fill the graphics card
        QMessageBox.information(None, "EchoSub", tr("EchoSub is already running."))
        return 1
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

    def prepared(s: config.Settings):
        """The language, translation and speaker model of a new session, after the engine was told what is wanted."""
        language = None if s.language == "auto" else s.language
        device = catalog.device(s)  # the session before has ended
        engine.use(device, catalog.speech_models(s, FOLDER), language)
        engine.names = s.names
        translator.use(device, catalog.translation_quality(s))
        translate = Translation(translator, s.translate_to, s.show_original) if s.translate_to else None
        if not translate:
            translator.free()
        return language, translate, speakers if s.tv_captions else None

    def new_file(s: config.Settings, file: Path):
        language, translate, tv = prepared(s)
        return FileSession(engine, language, file, translate=translate, tv=tv)

    def rest() -> None:
        """Nothing ran for a while. Other programs can use the memory better."""
        engine.free()
        translator.free()

    def new_session(s: config.Settings, window: Window | None):
        language, translate, tv = prepared(s)
        if s.mode == "live":
            return LiveSession(engine, language, LoopbackSource(s.output or None), translate=translate, tv=tv)
        if s.mode == "browser":
            return BrowserSession(engine, language, s.pairing_code, translate=translate, wait=s.wait_for_subtitles, tv=tv)
        if s.mode == "mirror":
            return MirrorSession(engine, language, app_name(window.exe), window, s.delay, marker, picture_later=s.picture_later, translate=translate, tv=tv)
        exe = s.app
        return DelayedSession(engine, language, app_name(exe), lambda e: e.exe == exe, s.delay, marker, translate=translate, tv=tv)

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
    hotkeys = Hotkeys(lambda name: control.key_pressed.emit(name))
    control = ControlWindow(settings, lambda: config.save(settings, path), overlay, new_session, apps, list_windows,
                            lambda: tr("with less precision, because the graphics card is short of memory") if engine.reduced else "",
                            ready, lambda: engine.wanted, folder / "updates", needs, ROOT / "extension",
                            lambda status, screens: report.make(settings, FOLDER, folder / "logs", status, screens),
                            lambda: watcher.devices, hotkeys.use, new_file, rest)
    control.show()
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
    hotkeys.stop()
    watcher.stop()
    log.info("closed")
    if control.update_row.setup:
        updates.install(control.update_row.setup)
    return code
