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

from . import catalog, config, updates
from .audio import app_volume
from .bridge import pairing
from .gui.control import ControlWindow, app_name
from .gui.download import DownloadDialog
from .modes.browser import BrowserSession
from .modes.delayed import DelayedSession
from .modes.live import LiveSession
from .modes.mirror import MirrorSession
from .modes.windows import Window, list_windows
from .overlay.window import SubtitleWindow
from .transcribe import whisper_engine
from .transcribe.download import LIBRARY, missing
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
    app.setStyle("Fusion")
    folder = data_folder()
    start_logging(folder / "logs")
    lock = QLockFile(str(folder / "running.lock"))
    if not lock.tryLock(100):  # a second copy would load the models twice and fill the graphics card
        QMessageBox.information(None, "EchoSub", "EchoSub is already running.")
        return 1
    ctypes.windll.kernel32.CreateMutexW(None, False, APP_ID)  # tells the installer that EchoSub is running; Windows removes it at the end
    whisper_engine.library_folder = FOLDER / LIBRARY
    updates.tidy(folder / "updates")
    path = config.config_file()
    settings = config.load(path)
    if not pairing.is_code(settings.pairing_code):
        settings.pairing_code = pairing.new_code()
        config.save(settings, path)
    engine, translator = WhisperEngine(MODELS), Translator(FOLDER)
    overlay = SubtitleWindow(settings)
    app.setQuitOnLastWindowClosed(True)
    marker = folder / "volumes.json"

    def new_session(s: config.Settings, window: Window | None):
        language = None if s.language == "auto" else s.language
        device = catalog.device(s)  # the session before has ended
        engine.use(device, catalog.speech_models(s, FOLDER), language)
        engine.names = s.names
        translator.use(device, catalog.translation_quality(s))
        translate = Translation(translator, s.translate_to, s.show_original) if s.translate_to else None
        if not translate:
            translator.free()
        if s.mode == "live":
            return LiveSession(engine, language, translate=translate)
        if s.mode == "browser":
            return BrowserSession(engine, language, s.pairing_code, translate=translate)
        if s.mode == "mirror":
            return MirrorSession(engine, language, app_name(window.exe), window, s.delay, marker, picture_later=s.picture_later, translate=translate)
        exe = s.app
        return DelayedSession(engine, language, app_name(exe), lambda e: e.exe == exe, s.delay, marker, translate=translate)

    def ready(heard: str | None) -> bool:
        """Asks for the models that the chosen settings need and that are not here."""
        names = [n for n in catalog.needed(settings, heard) if missing(FOLDER, [n])]
        if not names:
            return True
        what = ", and ".join(filter(None, (", ".join(catalog.WHAT[n] for n in names[:-1]), catalog.WHAT[names[-1]])))
        return bool(DownloadDialog(missing(FOLDER, names), FOLDER, what=what, parent=control).exec())

    def apps() -> dict[str, bool]:
        """Asked every few seconds while nothing runs, so it also puts back volumes left over from a crash or a closed app."""
        try:
            app_volume.restore(marker)
            return app_volume.apps_with_sound()
        except OSError as e:
            log.warning("the Volume Mixer could not be read: %s", e)
            return {}

    apps()
    control = ControlWindow(settings, lambda: config.save(settings, path), overlay, new_session, apps, list_windows,
                            lambda: "with less precision, because the graphics card is short of memory" if engine.reduced else "",
                            ready, lambda: engine.wanted, folder / "updates")
    control.show()
    log.info("started")
    if "--check" in sys.argv:
        try:
            check(control)
        except Exception:
            traceback.print_exc()
            return 1
    code = app.exec()
    log.info("closed")
    if control.update_row.setup:
        updates.install(control.update_row.setup)
    return code
