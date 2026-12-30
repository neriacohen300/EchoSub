"""What EchoSub says, in the language of the user. Must not import Qt.

The code has every text in English, inside `tr`. The English text is the key to its translation in `hebrew.py`. The language is settled once, when this
is imported, so that texts at the top of modules follow it too: another choice counts from the next start. Logs and the problem report stay English.
"""

import ctypes
import json
import locale
import os
import sys
import unicodedata

from .places import config_file

LANGUAGES = {"en": "English", "he": "עברית"}
WINDOWS_HEBREW = 0x0D


def wanted() -> str | None:
    try:
        return os.environ.get("ECHOSUB_LANGUAGE") or json.loads(config_file().read_text(encoding="utf-8")).get("interface")
    except (OSError, ValueError, AttributeError):
        return None


def choose(code: str | None) -> str:
    """What the user set; otherwise that of the system."""
    if code in LANGUAGES:
        return code
    if sys.platform != "win32":
        return "he" if (locale.getlocale()[0] or "").startswith("he") else "en"
    return "he" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == WINDOWS_HEBREW else "en"


LANGUAGE = choose(wanted())
if LANGUAGE == "he":
    from .hebrew import TEXTS
else:
    TEXTS: dict[str, str] = {}


def aligned(text: str) -> str:
    """In Hebrew, a line that begins with a name such as YouTube would be put on the left and in the wrong order. An invisible mark before it prevents that."""
    first = next((d for c in text if (d := unicodedata.bidirectional(c)) in ("L", "R", "AL")), None) if TEXTS else None
    return f"\u200f{text}" if TEXTS and text and first in ("L", None) else text


def tr(text: str, **values) -> str:
    """`values` are put into the places in braces. In Hebrew, those that are text keep their own direction, so that names and addresses do not mix with it."""
    said = TEXTS.get(text, text)
    if not values:
        return aligned(said)
    if TEXTS:
        values = {k: f"\u2068{v}\u2069" if isinstance(v, str) else v for k, v in values.items()}
    return aligned(said.format(**values))
