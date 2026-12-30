"""Settings kept between runs. Must not import Qt."""

import json
import logging
import os
import re
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from ..hotkeys import parse
from ..languages import NAMES, TARGETS
from ..texts import LANGUAGES as INTERFACE
from ..places import config_file  # noqa: F401

log = logging.getLogger(__name__)


@dataclass
class Settings:
    interface: str = ""  # language of EchoSub itself, en or he; empty: that of Windows. Counts from the next start
    language: str = "auto"  # what is spoken: auto or a code of languages.NAMES
    translate_to: str = ""  # empty: subtitles show what was said
    show_original: bool = False  # above the translation
    tv_captions: bool = False  # at most two short lines, and a dash where another person starts to speak
    names: str = ""  # and terms that may be said, with ", " between them
    output: str = ""  # the output device that live subtitles listen to, as Windows calls it; empty: the one Windows uses
    device: str = "auto"  # what transcribes: cuda, the graphics card; cpu, the processor; auto: the card if there is one; far: another computer
    far_code: str = ""  # of the computer that works for this one
    far_address: str = ""  # empty: it is found by its code
    far_certificate: str = ""  # fingerprint of its certificate, known after the first connection
    serve: bool = False  # this computer works for others
    share: bool = False  # and they may show the subtitles of this one
    model: str = "auto"  # speech model for every language but Hebrew, a name of catalog.GENERAL; auto: what suits the device
    hebrew_model: str = "auto"  # a name of catalog.HEBREW
    mode: str = "live"  # live; browser: YouTube look-ahead; delayed: one app's sound held back; mirror: a window's picture and sound held back; watch: the subtitles of another computer
    app: str = ""  # program file name of the app, or of the window's app, to delay
    delay: float = 10.0  # s
    picture_later: float = 0.0  # s; the user's own correction of a delayed window's picture against its sound
    wait_for_subtitles: bool = True  # a YouTube video waits until its first subtitles are ready
    save_transcripts: bool = False  # by itself, in the folder EchoSub in the user's documents
    pairing_code: str = ""  # typed once into the browser extension; made at the first start
    key_start: str = "Ctrl+Shift+F9"  # starts or stops, also while another program is in front; empty: no key
    key_hide: str = "Ctrl+Shift+F10"  # hides or shows the subtitles
    key_smaller: str = "Ctrl+Shift+F11"
    key_larger: str = "Ctrl+Shift+F12"
    font: str = "Segoe UI"
    font_size: int = 30  # points
    bold: bool = True
    text_color: str = "#ffffff"
    edge: str = "outline"  # around the letters: none, outline or shadow
    box_color: str = "#000000"
    box_opacity: int = 60  # %
    opacity: int = 100  # % of everything
    width: int = 80  # % of the screen
    screen: str = ""  # name of the screen the subtitles are on; empty: the main one
    x: float = 0.5  # centre of the subtitles, as a fraction of the screen width
    y: float = 0.93  # bottom of the subtitles, as a fraction of the screen height


GENERAL = ("whisper-large", "stock-turbo", "whisper-small", "whisper-base")  # from the most accurate to the quickest
HEBREW = ("ivrit-large", "ivrit-turbo")
LIMITS = {"delay": (3.0, 60.0), "picture_later": (-0.5, 0.5), "font_size": (12, 90), "box_opacity": (0, 100), "opacity": (20, 100), "width": (30, 100), "x": (0.0, 1.0), "y": (0.05, 1.0)}
MODES = ("live", "browser", "delayed", "mirror", "watch")
if sys.platform != "win32" and not os.environ.get("DISPLAY"):
    MODES = tuple(m for m in MODES if m != "mirror")  # without X11, no program may see or cover the windows of others
CHOICES = {"interface": ("", *INTERFACE), "device": ("auto", "cuda", "cpu", "far"), "model": ("auto", *GENERAL), "hebrew_model": ("auto", *HEBREW), "edge": ("none", "outline", "shadow"),
          "translate_to": ("", *TARGETS), "mode": MODES, "language": ("auto", *NAMES)}
NAMES_LETTERS = 150  # the engine has room for about this many in Hebrew, and for more in English
COLORS = ("text_color", "box_color")
KEYS = ("key_start", "key_hide", "key_smaller", "key_larger")


def tidy_names(text: str) -> str:
    """One way to write a list, however it was typed, and only as long as there is room for."""
    names = dict.fromkeys(filter(None, (" ".join(n.split()) for n in re.split(r"[,;،\n]", text))))
    out = ""
    for name in names:
        longer = f"{out}, {name}" if out else name
        if len(longer) > NAMES_LETTERS:
            break
        out = longer
    return out


def load(path: Path) -> Settings:
    """Anything missing, damaged or out of range falls back to its default."""
    settings = Settings()
    try:
        saved = json.loads(path.read_text(encoding="utf-8-sig"))  # some editors begin a file with a mark
    except FileNotFoundError:
        return settings
    except (OSError, ValueError, RecursionError) as e:
        log.warning("settings could not be read, using defaults: %s", e)
        return settings
    for f in fields(Settings):
        value = saved.get(f.name) if isinstance(saved, dict) else None
        kind = type(getattr(settings, f.name))
        if kind is float and type(value) is int and abs(value) < 1e6:
            value = float(value)
        if type(value) is not kind or value not in CHOICES.get(f.name, (value,)):
            continue
        if f.name in COLORS and not re.fullmatch("#[0-9a-fA-F]{6}", value):
            continue
        if f.name in KEYS and value and not parse(value):
            continue
        low, high = LIMITS.get(f.name, (value, value))
        if low <= value <= high:
            setattr(settings, f.name, value)
    settings.names = tidy_names(settings.names)
    return settings


def save(settings: Settings, path: Path) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")
        temporary.replace(path)
    except OSError as e:
        log.warning("settings could not be saved: %s", e)
