"""Searches OpenSubtitles.com and fetches a subtitle file, only when the user asks. Must not import Qt.

Their rules (docs, "Terms of use for integrators"): one key for the whole program, never one that users make; everybody signs in with an account of
their own after the first few files of a day; the credit is shown where people search; nothing is fetched that nobody asked for.
"""

import base64
import binascii
import json
import logging
import re
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .subtitles.load import BIGGEST
from .texts import tr

log = logging.getLogger(__name__)

KEY = ""  # EchoSub's own, from "API consumers" in the developer's profile there. Without one, only their website can be opened
HOST = "opensubtitles.com"
SERVER = f"https://api.{HOST}/api/v1"
SITE = f"https://www.{HOST}"
QUIET = 20.0  # s without an answer
BETWEEN = 0.25  # s between requests; they allow five a second
LARGEST_ANSWER = 5_000_000
CODES = {"pt": "pt-pt,pt-br", "zh": "zh-cn,zh-tw", "no": "no", "jw": "jv"}  # what they call a language, where it differs from ours


class Problem(Exception):
    """The message is for the user."""


class SignInNeeded(Problem):
    """Without an account, no more files today."""


@dataclass(frozen=True)
class Found:
    file: int
    name: str  # of the release, which tells which version of a film the times belong to
    title: str
    language: str
    downloads: int
    exact: bool = False  # made for this very video file
    machine: bool = False  # translated by a machine
    deaf: bool = False  # also describes sounds


def available() -> bool:
    return bool(KEY)


def search_page(words: str) -> str:
    """On their website, for people to use themselves."""
    return f"{SITE}/en/search-all/q-{urllib.parse.quote(' '.join(words.split()), safe='')}" if words.strip() else SITE


def readable(name: str) -> str:
    """What to search for, from the name of a file or page: "The.Film.2019.1080p.WEB-DL.x264-GRP" gives "The Film 2019"."""
    name = re.sub(r"[._]+", " ", name)
    name = re.sub(r"\[[^\]]*\]", " ", name)
    cut = re.search(r"\b(?:(?:19|20)\d\d\b|S\d{1,2} ?E\d{1,3})", name, re.IGNORECASE)
    if cut and cut.start() > 1:
        name = name[: cut.end()]
    else:
        name = re.split(r"\b(?:\d{3,4}p|bluray|brrip|bdrip|web-?dl|webrip|hdtv|dvdrip|x26[45]|h ?26[45]|hevc)\b", name, maxsplit=1, flags=re.IGNORECASE)[0]
    return " ".join(re.sub(r"[()]", " ", name).split()).strip(" -")


def fingerprint(path: Path) -> str | None:
    """Their name for a video file: its size plus the numbers in its first and last 64 KB. None if it is too small."""
    size = path.stat().st_size
    if size < 131072:
        return None
    with path.open("rb") as f:
        first = f.read(65536)
        f.seek(size - 65536)
        last = f.read(65536)
    return f"{(size + sum(struct.unpack('<16384Q', first + last))) & 0xFFFFFFFFFFFFFFFF:016x}"


class _Near(urllib.request.HTTPRedirectHandler):
    """They redirect to tidier addresses. The key and the sign-in must not go anywhere else."""

    def __init__(self, allowed):
        self._allowed = allowed

    def redirect_request(self, request, answer, code, message, headers, address):
        if not self._allowed(address):
            raise urllib.error.URLError("redirected to another place")
        return super().redirect_request(request, answer, code, message, headers, address)


def _theirs(address: str) -> bool:
    parts = urllib.parse.urlsplit(address)
    host = parts.hostname or ""
    return parts.scheme == "https" and (host == HOST or host.endswith("." + HOST))


class OpenSubtitles:
    """Any thread may call it, one question at a time. The sign-in is forgotten when EchoSub closes; the password is never kept."""

    def __init__(self, key: str | None = None, server: str = SERVER, allowed=_theirs):
        self._key, self._server, self._allowed = KEY if key is None else key, server, allowed
        self._opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context()), _Near(allowed))
        self._lock = threading.Lock()
        self._last = 0.0
        self._token, self._until = "", 0.0
        self.left: int | None = None  # files that may still be fetched today, once known

    @property
    def signed_in(self) -> bool:
        return bool(self._token) and time.time() < self._until

    def search(self, words: str, language: str = "", video: Path | None = None) -> list[Found]:
        asked = {"query": " ".join(words.lower().split())}
        if language:
            asked["languages"] = CODES.get(language, language)
        if video and (hashed := self._fingerprint(video)):
            asked["moviehash"] = hashed
        answer = self._ask("/subtitles?" + urllib.parse.urlencode(sorted((k, v) for k, v in asked.items() if v), safe=","))
        out = []
        for one in answer.get("data") or []:
            a = one.get("attributes") or {}
            films, files = a.get("feature_details") or {}, a.get("files") or []
            if len(files) != 1:  # a film on several discs, each with its own times
                continue
            try:
                out.append(Found(int(files[0]["file_id"]), _line(a.get("release") or files[0].get("file_name")), _line(films.get("movie_name") or films.get("title")), _line(a.get("language"))[:8],
                                 int(a.get("download_count") or 0), bool(a.get("moviehash_match")), bool(a.get("machine_translated") or a.get("ai_translated")), bool(a.get("hearing_impaired"))))
            except (KeyError, TypeError, ValueError):
                continue
        return sorted(out, key=lambda f: (not f.exact, f.machine))  # otherwise in their order, best first

    def fetch(self, found: Found) -> bytes:
        """Raises SignInNeeded if today's files without an account, or all of this account, are used up."""
        answer = self._ask("/download", {"file_id": found.file})
        if isinstance(answer.get("remaining"), int):
            self.left = max(0, answer["remaining"])
        link = str(answer.get("link") or "")
        if not self._allowed(link):
            raise Problem(tr("OpenSubtitles gave an answer that EchoSub does not understand."))
        return self._open(urllib.request.Request(link, headers={"User-Agent": f"EchoSub v{__version__}"}), BIGGEST)  # without key and sign-in

    def sign_in(self, user: str, password: str) -> None:
        self._token = ""
        answer = self._ask("/login", {"username": user, "password": password})
        self._token = str(answer.get("token") or "")
        if not self._token:
            raise Problem(tr("OpenSubtitles gave an answer that EchoSub does not understand."))
        self._until = _expiry(self._token)
        self.left = None

    def _fingerprint(self, video: Path) -> str | None:
        try:
            return fingerprint(video)
        except OSError:
            return None

    def _ask(self, what: str, body: dict | None = None) -> dict:
        headers = {"Api-Key": self._key, "User-Agent": f"EchoSub v{__version__}", "Accept": "application/json"}
        if self.signed_in and what != "/login":
            headers["Authorization"] = f"Bearer {self._token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        data = self._open(urllib.request.Request(self._server + what, None if body is None else json.dumps(body).encode(), headers), LARGEST_ANSWER, what)
        try:
            answer = json.loads(data)
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise Problem(tr("OpenSubtitles gave an answer that EchoSub does not understand."))
        return answer

    def _open(self, request: urllib.request.Request, most: int, what: str = "file") -> bytes:
        with self._lock:
            time.sleep(max(0.0, BETWEEN - (time.monotonic() - self._last)))
            try:
                with self._opener.open(request, timeout=QUIET) as answer:
                    data = answer.read(most + 1)
            except urllib.error.HTTPError as e:
                log.warning("OpenSubtitles answered %s", e.code)  # not what was searched for
                raise self._refusal(e.code, what) from e
            except (OSError, ValueError) as e:
                log.warning("OpenSubtitles could not be asked: %s", type(e).__name__)
                raise Problem(tr("OpenSubtitles could not be reached. Check the internet connection and try again.")) from e
            finally:
                self._last = time.monotonic()
        if len(data) > most:
            raise Problem(tr("OpenSubtitles gave an answer that EchoSub does not understand."))
        return data

    def _refusal(self, code: int, what: str) -> Problem:
        if what == "/login" and code in (400, 401):
            return Problem(tr("OpenSubtitles does not know this user name and password."))
        if what == "/download" and code in (401, 406):
            if self.signed_in:
                return Problem(tr("Your account has no more subtitle files left for today. More are free after midnight, UTC."))
            self._token = ""
            return SignInNeeded(tr("The files without an account are used up for today. Sign in to OpenSubtitles to fetch more."))
        if code == 429:
            return Problem(tr("OpenSubtitles is asked too often at the moment. Please try again in a minute."))
        return Problem(tr("OpenSubtitles cannot answer at the moment. Please try again later."))


def _line(text) -> str:
    return " ".join(str(text or "").split())[:200]


def _expiry(token: str) -> float:
    """The token tells it itself; a day if it cannot be read."""
    try:
        part = token.split(".")[1]
        return min(time.time() + 86400, float(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["exp"]) - 60)
    except (IndexError, KeyError, TypeError, ValueError, binascii.Error):
        return time.time() + 86400 - 600
