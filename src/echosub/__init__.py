"""EchoSub: local synchronized subtitles for Windows PC audio."""

__version__ = "0.8.0"  # also in pyproject.toml

import os

# Read by the library that transcribes, when it is loaded. Its threads wait for each other in a busy loop of 0.2 s. While another program uses the
# whole processor, each of these waits is lost time, and transcription nearly stands still (measured: over 10 s instead of 1.4 s for one pass).
os.environ.setdefault("KMP_BLOCKTIME", "0")
