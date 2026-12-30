"""Finds and installs a newer EchoSub from its own GitHub releases, only when asked to. Must not import Qt."""

import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .texts import tr
from .transcribe.download import QUIET, DownloadError, File

log = logging.getLogger(__name__)

PROJECT = "neriacohen300/EchoSub"
RELEASES = f"https://api.github.com/repos/{PROJECT}/releases?per_page=20"
FILES = f"https://github.com/{PROJECT}/releases/download/"  # nothing from anywhere else is ever run
PAGE = f"https://github.com/{PROJECT}/releases"
ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Update:
    version: str
    file: File


def number(version: str) -> tuple[int, ...] | None:
    return tuple(map(int, version.split("."))) if re.fullmatch(r"\d+(\.\d+){1,3}", version) else None


def installed() -> bool:
    """By the installer, or as an AppImage that may be replaced. A copy of the source is updated by hand."""
    if sys.platform != "win32":
        image = os.environ.get("APPIMAGE")
        return bool(image) and os.access(image, os.W_OK) and os.access(Path(image).parent, os.W_OK)
    return (ROOT / "unins000.exe").is_file()


def newest(folder: Path, current: str = __version__) -> Update | None:
    """The newest release that is newer than `current` and can be installed. `folder` is where its file would go."""
    request = urllib.request.Request(RELEASES, headers={"User-Agent": "EchoSub", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=QUIET, context=ssl.create_default_context()) as answer:
            releases = json.load(answer)
    except urllib.error.HTTPError as e:
        log.warning("looking for updates: %s", e)
        raise DownloadError(tr("GitHub did not answer the question for a new version. Please try again later.")) from e
    except (OSError, ValueError) as e:
        log.warning("looking for updates: %s", e)
        raise DownloadError(tr("GitHub could not be reached. Check the internet connection and try again.")) from e
    found = []
    for release in releases if isinstance(releases, list) else []:
        version = str(release.get("tag_name", "")).removeprefix("v")
        if release.get("draft") or not (n := number(version)) or n <= number(current):
            continue
        name = f"EchoSub-{version}-setup.exe" if sys.platform == "win32" else f"EchoSub-{version}-x86_64.AppImage"
        for asset in release.get("assets", []):
            checksum = re.fullmatch(r"sha256:([0-9a-f]{64})", asset.get("digest") or "")
            if asset.get("name") == name and checksum and str(asset.get("browser_download_url")).startswith(FILES):
                found.append((n, Update(version, File(folder / name, asset["browser_download_url"], int(asset["size"]), checksum[1]))))
    return max(found, key=lambda f: f[0])[1] if found else None


def install(setup: Path) -> None:
    """Call it last: the installer waits until this process has ended, replaces EchoSub, and opens it again."""
    log.info("installing %s", setup.name)
    if sys.platform != "win32":
        image = Path(os.environ["APPIMAGE"])
        new = image.with_name(image.name + ".new")
        try:
            shutil.copyfile(setup, new)
            new.chmod(image.stat().st_mode | 0o755)
            new.replace(image)  # the running one stays readable until it ends
        except OSError as e:  # the disk is full, for example. The old version is untouched and opens again
            log.error("the update could not be installed: %s", e)
            try:
                new.unlink(missing_ok=True)
            except OSError:
                pass
        wait = 'while kill -0 "$1" 2>/dev/null; do sleep 0.1; done; exec "$2"'
        subprocess.Popen(["sh", "-c", wait, "sh", str(os.getpid()), str(image)], start_new_session=True, env={k: v for k, v in os.environ.items() if k not in ("APPDIR", "APPIMAGE", "ARGV0", "OWD")})
        return
    subprocess.Popen([str(setup), "/SILENT", "/NORESTART", f"/UPDATE={os.getpid()}"], close_fds=True)


def tidy(folder: Path) -> None:
    """Installers that did their work. One that is still finishing stays until the next start."""
    for old in (*folder.glob("*.exe"), *folder.glob("*.AppImage")):
        try:
            old.unlink()
        except OSError:
            pass
