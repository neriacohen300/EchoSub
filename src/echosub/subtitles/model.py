"""Data passed from transcription to subtitles. All times are seconds on the source timeline."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float
    probability: float
    language: str = ""
    turn: bool = False  # another person starts to speak here


@dataclass(frozen=True)
class Cue:
    id: int
    start: float
    end: float
    text: str  # empty: the cue is withdrawn. "\n" where a new line must begin
    language: str
    original: str = ""  # what was said, if `text` is a translation and the user wants to see both
    turn: bool = False  # another person starts to speak with its first word
