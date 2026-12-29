"""Where EchoSub keeps the user's settings. Uses nothing else of EchoSub, because the choice of language needs it before everything."""

import os
from pathlib import Path


def config_file() -> Path:
    return Path(os.environ.get("ECHOSUB_CONFIG") or Path(os.environ["APPDATA"]) / "EchoSub" / "config.json")
