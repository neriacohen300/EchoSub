"""Reads subtitle files: SRT, WebVTT, ASS/SSA and MicroDVD. Must not import Qt."""

import html
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from .model import Cue

ENDINGS = (".srt", ".vtt", ".ass", ".ssa", ".sub")
BIGGEST = 20_000_000  # bytes; no subtitles are longer
_TIMES = re.compile(r"^\s*(?:(\d{1,3}):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*(?:(\d{1,3}):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})")
_PICTURES = re.compile(r"^\s*\{(\d+)\}\{(\d*)\}(.*)")  # MicroDVD: numbers of the first and last picture
FILM = 24 / 1.001  # pictures a second of most films, if a MicroDVD file does not tell
_TAG = re.compile(r"</?[a-zA-Z][^>]*>|<\d[\d:.]*>|\{\\[^}]*\}")
_UNSEEN = re.compile("[\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")  # direction marks; the subtitle window sets the direction itself
_SCRIPTS = (("HEBREW", "he"), ("ARABIC", "ar"), ("CYRILLIC", "ru"), ("GREEK", "el"), ("HANGUL", "ko"), ("HIRAGANA", "ja"), ("KATAKANA", "ja"), ("CJK", "zh"), ("THAI", "th"),
            ("DEVANAGARI", "hi"), ("GEORGIAN", "ka"), ("ARMENIAN", "hy"))
_COMMON = {"en": "the and you that is what it was have this", "es": "que de no la el es y en lo por", "fr": "je de est pas le vous la tu que et", "de": "ich sie das ist nicht du die und es der",
           "it": "che non di la il un per è sono mi", "pt": "que não o de você eu um para isso é", "nl": "ik je het de een niet dat van en is", "pl": "nie to się w na że co jest tak jak",
           "tr": "bir bu ne ve için çok ben değil mi var", "ro": "nu să de ce și o la un pe este", "sv": "jag det är du inte att en och har på", "da": "jeg det er du ikke at en og har på",
           "cs": "to se je na že jsem co ne v tak", "hu": "a nem az hogy és egy ez van is de", "fi": "on se ei hän mitä olen että ja en mutta", "id": "aku yang tidak kau itu ini dan di untuk ada"}


class Unusable(Exception):
    """The file holds no subtitles that can be read."""


@dataclass(frozen=True)
class Script:
    """The subtitles of a file, in its own time."""

    title: str
    cues: tuple[Cue, ...]
    language: str  # "" if not recognized

    @property
    def length(self) -> float:
        return max(c.end for c in self.cues)


def decode(data: bytes) -> str:
    """Files say nothing about their alphabet. Old Hebrew ones use the one of Windows."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    if zeros := data[:4000].count(0):  # without the mark at the beginning
        if zeros > len(data[:4000]) / 20:
            return data.decode("utf-16-le" if data[1:4000:2].count(0) > zeros / 2 else "utf-16-be", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    text = data.decode("utf-8-sig", "replace")
    if sum(c > "\x7f" for c in text) > 20 * text.count("\ufffd"):  # a few damaged letters. In another alphabet, nearly all would be
        return text
    letters = [b for b in data if b >= 0x80]
    for codec, first, last, least in (("cp1255", 0xE0, 0xFA, 0.95), ("cp1251", 0xC0, 0xFF, 0.8)):
        # Hebrew and Russian are written with these letters only; in western languages they stand alone among others. Russian has capitals too
        runs = sum(map(len, re.findall(rb"[%c-%c]{2,}" % (first, last), data)))
        if letters and runs > least * len(letters):
            return data.decode(codec, "replace")
    return data.decode("cp1252", "replace")


def language_of(text: str) -> str:
    """By the letters, and for Latin ones by the most common words. "" if unsure."""
    counts: dict[str, int] = {}
    for c in text[:20000]:
        if c.isalpha() and ord(c) > 0x24F:
            name = unicodedata.name(c, "")
            if code := next((code for script, code in _SCRIPTS if name.startswith(script)), None):
                counts[code] = counts.get(code, 0) + 1
    letters = sum(c.isalpha() for c in text[:20000]) or 1
    if counts and sum(counts.values()) > 0.4 * letters:
        if "ja" in counts:
            return "ja"
        return max(counts, key=counts.get)
    words = re.findall(r"[^\W\d_]+", text[:60000].lower())
    shares = sorted(((sum(w in common for w in words), code) for code, common in ((code, set(line.split())) for code, line in _COMMON.items())), reverse=True)
    return shares[0][1] if words and shares[0][0] > 0.06 * len(words) and shares[0][0] > 1.15 * shares[1][0] else ""


def _clean(lines: list[str]) -> str:
    text = _UNSEEN.sub("", html.unescape(_TAG.sub("", "\n".join(lines))))
    return "\n".join(filter(None, (" ".join(line.split()) for line in text.split("\n"))))


def _seconds(parts) -> float:
    hours, minutes, seconds, fraction = parts
    return int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds) + int(fraction) / 10 ** len(fraction)


def _blocks(text: str) -> list[tuple[float, float, str]]:
    """SRT and WebVTT: a line with two times, then the text up to an empty line or the next times."""
    lines, out, i = text.splitlines(), [], 0
    while i < len(lines):
        times = _TIMES.match(lines[i])
        i += 1
        if not times:
            continue
        said = []
        while i < len(lines) and lines[i].strip() and not _TIMES.match(lines[i]):
            said.append(lines[i])
            i += 1
        if i < len(lines) and _TIMES.match(lines[i]) and said and said[-1].strip().isdigit():
            said.pop()  # the number of the next one: some files lack the empty line
        out.append((_seconds(times.groups()[:4]), _seconds(times.groups()[4:]), _clean(said)))
    return out


def _dialogue(text: str) -> list[tuple[float, float, str]]:
    """ASS and SSA."""
    out, order = [], ["layer", "start", "end", "style", "name", "marginl", "marginr", "marginv", "effect", "text"]
    events = False
    for line in text.splitlines():
        kind, _, rest = line.partition(":")
        if line.startswith("["):
            events = line.strip().lower() == "[events]"
        elif events and kind.strip().lower() == "format":
            order = [part.strip().lower() for part in rest.split(",")]
        elif events and kind.strip().lower() == "dialogue":
            parts = dict(zip(order, rest.split(",", len(order) - 1)))
            times = [re.fullmatch(r"(\d+):(\d{1,2}):(\d{1,2})[.,](\d{1,3})", parts.get(which, "").strip()) for which in ("start", "end")]
            said = parts.get("text", "")
            if all(times) and not re.search(r"\\p[1-9]", said):  # drawings are written as text too
                out.append((*(_seconds(t.groups()) for t in times), _clean(re.split(r"\\[Nn]", said.replace("\\h", " ")))))
    return out


def _numbered(text: str) -> list[tuple[float, float, str]]:
    """MicroDVD: "{100}{150}One line|another". The first line may tell the pictures a second."""
    found, rate = [m.groups() for line in text.splitlines() if (m := _PICTURES.match(line))], FILM
    if found and re.fullmatch(r"\s*\d{2}([.,]\d+)?\s*", found[0][2]):
        rate = float(found.pop(0)[2].replace(",", "."))
    out = []
    for i, (first, last, said) in enumerate(found):
        start = int(first) / rate
        end = int(last) / rate if last else min(start + 4, int(found[i + 1][0]) / rate if i + 1 < len(found) else start + 4)
        out.append((start, end, _clean([re.sub(r"\{[a-zA-Z]:[^}]*\}|^/", "", line) for line in said.split("|")])))
    return out


def _all(text: str) -> list[tuple[float, float, str]]:
    if re.search(r"^\[Events\]", text, re.MULTILINE | re.IGNORECASE):
        return _dialogue(text)
    return _blocks(text) or _numbered(text)


def parse(text: str) -> tuple[Cue, ...]:
    """In order, numbered from 0. Those shown at the same time become one, for only one is on screen at a time."""
    found = sorted((start, end, said) for start, end, said in _all(text) if said and end > start)
    out: list[tuple[float, float, str]] = []
    for start, end, said in found:
        if out and abs(start - out[-1][0]) < 0.05 and abs(end - out[-1][1]) < 0.5:
            if said not in out[-1][2]:
                out[-1] = (out[-1][0], max(end, out[-1][1]), f"{out[-1][2]}\n{said}")
        else:
            out.append((start, end, said))
    language = language_of(" ".join(said for _, _, said in out))
    return tuple(Cue(i, start, end, said, language) for i, (start, end, said) in enumerate(out))


def read(path: Path) -> Script:
    """Raises Unusable, or OSError."""
    if path.stat().st_size > BIGGEST:
        raise Unusable
    cues = parse(decode(path.read_bytes()))
    if not cues:
        raise Unusable
    return Script(path.stem, cues, cues[0].language)
