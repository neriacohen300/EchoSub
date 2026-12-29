"""Saves transcripts by itself, if the user wants that. Must not import Qt."""

import logging
import threading
from pathlib import Path

from . import export
from .transcript import Recording, dated_name

log = logging.getLogger(__name__)


class Keeper:
    """Each recording gets one SRT file, which is replaced as it grows. Writing happens on a thread of its own, because a folder can be slow."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.failed = ""  # why the last attempt did not work
        self._files: dict[int, tuple[Recording, Path]] = {}  # by id of the recording, which is kept so that its id stays its own
        self._saved: dict[int, tuple[int, ...]] = {}  # version that is in the file
        self._thread: threading.Thread | None = None

    def save(self, recordings: list[Recording], wait: bool = False) -> None:
        """`wait`: return only when everything is written."""
        if self._thread and self._thread.is_alive():
            if not wait:
                return
            self._thread.join()
        changed = [(r, r.version, r.cues()) for r in recordings if self._saved.get(id(r)) != r.version]
        changed = [c for c in changed if c[2]]
        if changed:
            self._thread = threading.Thread(target=self._write, args=(changed,), name="keeper")
            self._thread.start()
            if wait:
                self._thread.join()

    def _write(self, changed: list) -> None:
        for recording, version, cues in changed:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                if id(recording) not in self._files:
                    self._files[id(recording)] = recording, self._free(dated_name(recording))
                export.save(cues, self._files[id(recording)][1])
                self._saved[id(recording)], self.failed = version, ""
            except OSError as e:
                self.failed = e.strerror or type(e).__name__
                log.warning("a transcript could not be saved: %s", type(e).__name__)  # its name would tell what was watched

    def _free(self, name: str) -> Path:
        """Never one that is there already."""
        path, n = self.folder / f"{name}.srt", 2
        while path.exists():
            path, n = self.folder / f"{name} ({n}).srt", n + 1
        return path
