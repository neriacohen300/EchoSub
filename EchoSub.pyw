"""Starts EchoSub. Double-click EchoSub.cmd, which runs this with the project's own Python."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from echosub.app import main  # noqa: E402

sys.exit(main())
