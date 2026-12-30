"""Where EchoSub keeps the user's settings and data. Uses nothing else of EchoSub, because the choice of language needs it before everything."""

import os
import sys
from pathlib import Path


def config_file() -> Path:
    return Path(os.environ.get("ECHOSUB_CONFIG") or _folder("APPDATA", "XDG_CONFIG_HOME", ".config") / "EchoSub" / "config.json")


def data_path() -> Path:
    return Path(os.environ.get("ECHOSUB_DATA") or _folder("LOCALAPPDATA", "XDG_DATA_HOME", ".local/share") / "EchoSub")


def _folder(windows: str, linux: str, usual: str) -> Path:
    return Path(os.environ[windows]) if sys.platform == "win32" else Path(os.environ.get(linux) or Path.home() / usual)
