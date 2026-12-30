"""Which device and which models the settings call for. Must not import Qt.

Hebrew speech always uses a model of ivrit.ai: the user's decision, and far better than the general models.
"""

import ctypes
import logging
import os
import sys
from functools import cache
from pathlib import Path

from .config import Settings
from .texts import tr
from .transcribe.download import LIBRARY
from .transcribe.whisper_engine import nvidia_folders
from .translate.engine import MANY, PAIRS, model_for

log = logging.getLogger(__name__)

SMALL = ("whisper-small", "whisper-base")
FULL = ("whisper-large", "ivrit-large")  # on the processor a pass takes 22 to 27 s (i5-14400F), too slow for subtitles
SPEAKERS = "speaker-changes"
WHAT = {"whisper-large": tr("the full-size speech model for about 100 languages"), "stock-turbo": tr("the speech model for about 100 languages"),
        "whisper-small": tr("the medium speech model for about 100 languages"),
        "whisper-base": tr("the small speech model for about 100 languages"), "ivrit-turbo": tr("the Hebrew speech model of ivrit.ai"),
        "ivrit-large": tr("the full-size Hebrew speech model of ivrit.ai"),
        SPEAKERS: tr("the model that hears when another person speaks"),
        LIBRARY: tr("NVIDIA's library for the graphics card"),
        "translate-he-en": tr("the Hebrew to English translator"), "translate-en-he": tr("the English to Hebrew translator"),
        "translate-100-large": tr("the translator for about 85 languages"), "translate-100-small": tr("the small translator for about 85 languages")}


@cache
def has_graphics_card() -> bool:
    """An NVIDIA card that CTranslate2 can use."""
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        log.exception("looking for a graphics card failed")
        return False


def has_library() -> bool:
    if sys.platform != "win32":
        return bool(nvidia_folders()) or _has_system_library()
    return bool(nvidia_folders()) or any((Path(p) / "cublas64_12.dll").is_file() for p in os.environ.get("PATH", "").split(os.pathsep) if p)


@cache
def _has_system_library() -> bool:
    try:
        ctypes.CDLL("libcublas.so.12")
        return True
    except OSError:
        return False


def device(s: Settings) -> str:
    return s.device if s.device != "auto" else "cuda" if has_graphics_card() else "cpu"


def too_slow(s: Settings) -> bool:
    """A full-size model was chosen, but cannot be used on the processor."""
    return device(s) == "cpu" and (s.model if s.language != "he" else s.hebrew_model) in FULL


def _chosen(name: str, automatic: str, s: Settings) -> str:
    return automatic if name == "auto" or name in FULL and device(s) == "cpu" else name


def general(s: Settings) -> str:
    """The model for every language but Hebrew. It also finds out which language is spoken."""
    return _chosen(s.model, "stock-turbo" if device(s) == "cuda" else "whisper-small", s)


def hebrew(s: Settings) -> str:
    # Turbo by default: full size was no more accurate over 15 min (13.0% against 13.2% word errors) and needs three times as long
    return _chosen(s.hebrew_model, "ivrit-turbo", s)


def translation_quality(s: Settings) -> str:
    return "small" if general(s) in SMALL else "best"


def speech_models(s: Settings, folder: Path) -> dict[str, Path]:
    """The model under "en" also does every language that has none of its own."""
    return {"en": folder / general(s), "he": folder / hebrew(s)}


def describe(names: list[str]) -> str:
    return tr(", and ").join(filter(None, (", ".join(WHAT[n] for n in names[:-1]), WHAT[names[-1]]))) if names else ""


def needed(s: Settings, heard: str | None = None) -> list[str]:
    """Models, and perhaps the library, that the next session needs. `heard`: a language that automatic detection has found."""
    if device(s) == "far":  # who speaks is heard here, all the rest there
        return [SPEAKERS] if s.tv_captions else []
    size, language, target = translation_quality(s), s.language, s.translate_to
    names = [LIBRARY] if device(s) == "cuda" and has_graphics_card() and not has_library() else []
    names.append(hebrew(s) if language == "he" else general(s))
    if heard == "he":
        names.append(hebrew(s))
    if s.tv_captions:
        names.append(SPEAKERS)
    if target:
        if language == "auto":
            names.append(MANY[size])
            names += [name for (source, to), name in PAIRS.items() if to == target and source in ("en", heard)]
        elif name := model_for(language, target, size):
            names.append(name)
    return list(dict.fromkeys(names))
