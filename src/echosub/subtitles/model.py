"""Data passed from transcription to subtitles. All times are seconds on the source timeline."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float
    probability: float
    language: str = ""


@dataclass(frozen=True)
class Cue:
    id: int
    start: float
    end: float
    text: str  # empty: the cue is withdrawn
    language: str
    original: str = ""  # what was said, if `text` is a translation and the user wants to see both
