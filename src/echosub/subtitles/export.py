"""Writes cues as SRT, WebVTT or plain text."""

import unicodedata
from dataclasses import replace
from pathlib import Path

from ..languages import RIGHT_TO_LEFT, SENTENCE_END, join
from .cues import LINE, NEW_SPEAKER, split
from .model import Cue
from .store import LINGER, SHORTEST

LEAST = 0.1  # s
RIGHT_TO_LEFT_MARK = "\u200f"
# A new paragraph for reading begins with another speaker, after a pause, or at the end of a sentence once the paragraph is long
PAUSE, LONG_PAUSE = 2.0, 5.0  # s; the short one only counts at the end of a sentence
PARAGRAPH = 500  # letters


def stamp(seconds: float, point: str = ".") -> str:
    ms = max(0, round(seconds * 1000))
    return f"{ms // 3_600_000:02}:{ms // 60_000 % 60:02}:{ms // 1000 % 60:02}{point}{ms % 1000:03}"


def short_stamp(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}"


def tidy(cues: list[Cue]) -> list[Cue]:
    """In order, readable for long enough, and never two at once."""
    cues = sorted((c for c in cues if c.text.strip()), key=lambda c: (c.start, c.id))
    out = []
    for i, c in enumerate(cues):
        start = max(0.0, c.start, out[-1].end if out else 0.0)
        end = max(c.end + LINGER, start + SHORTEST)
        if i + 1 < len(cues):
            end = min(end, cues[i + 1].start)
        out.append(replace(c, start=start, end=max(end, start + LEAST)))
    return out


def _directed(line: str, language: str) -> str:
    """Players take the direction from the first letter. A Hebrew line that begins with an English word needs a mark."""
    first = next((d for c in line if (d := unicodedata.bidirectional(c)) in ("L", "R", "AL")), None)
    return RIGHT_TO_LEFT_MARK + line if language in RIGHT_TO_LEFT and first == "L" else line


def one_line(c: Cue) -> str:
    return c.text.replace("\n", " ")


def _lines(c: Cue) -> list[str]:
    if c.original:
        return [c.original, _directed(one_line(c), c.language)]
    if "\n" in c.text:
        return [_directed(line, c.language) for line in c.text.split("\n")]
    return [_directed(line, c.language) for line in split(c.text, 2 if len(c.text) > LINE else 1, c.language) if line]


def srt(cues: list[Cue]) -> str:
    return "\n".join(f"{n}\n{stamp(c.start, ',')} --> {stamp(c.end, ',')}\n" + "\n".join(_lines(c)) + "\n" for n, c in enumerate(tidy(cues), 1))


def vtt(cues: list[Cue]) -> str:
    safe = lambda line: line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return "WEBVTT\n\n" + "\n".join(f"{stamp(c.start)} --> {stamp(c.end)}\n" + "\n".join(map(safe, _lines(c))) + "\n" for c in tidy(cues))


def txt(cues: list[Cue]) -> str:
    return "".join(f"[{short_stamp(c.start)}] " + (f"{c.original}\n    " if c.original else "") + f"{one_line(c)}\n" for c in tidy(cues))


def reading(cues: list[Cue]) -> str:
    """Running text in paragraphs, without times."""
    paragraphs, end = [], 0.0  # [text, original, language]
    for c in sorted((c for c in cues if c.text.strip()), key=lambda c: (c.start, c.id)):
        for n, line in enumerate(c.text.split("\n")):
            original = c.original.replace("\n", " ") if n == 0 else ""
            last, pause = paragraphs[-1] if paragraphs else None, c.start - end if n == 0 else 0
            whole = last and last[0].endswith(SENTENCE_END)
            if not last or last[2] != c.language or line.startswith(NEW_SPEAKER) or pause >= LONG_PAUSE or (whole and (pause >= PAUSE or len(last[0]) >= PARAGRAPH)):
                paragraphs.append([line, original, c.language])
            else:
                last[0], last[1] = join(last[0], line, c.language), " ".join(filter(None, (last[1], original)))
        end = max(end, c.end)
    return "\n\n".join((f"{original}\n" if original else "") + _directed(text, language) for text, original, language in paragraphs) + "\n"


FORMATS = {".srt": srt, ".vtt": vtt, ".txt": txt}


def save(cues: list[Cue], path: Path, for_reading: bool = False) -> None:
    """The ending of the name decides the format; `for_reading` makes a text one of paragraphs. An existing file is replaced only once the new one is complete. Raises OSError."""
    text = (reading if for_reading and path.suffix.lower() == ".txt" else FORMATS[path.suffix.lower()])(cues)
    # Older players take an SRT file without this mark for another alphabet. WebVTT is always UTF-8.
    encoding = "utf-8" if path.suffix.lower() == ".vtt" else "utf-8-sig"
    temporary = path.with_name(path.name + ".part")
    try:
        temporary.write_text(text, encoding=encoding, newline="\r\n")
        temporary.replace(path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise
