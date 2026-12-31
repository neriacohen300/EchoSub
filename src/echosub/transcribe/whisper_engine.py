"""faster-whisper with one general model, and special ones for some languages."""

import ctypes
import logging
import os
import site
import sys
import threading
from collections.abc import Callable
from pathlib import Path

import numpy as np

from ..languages import NAMES, SENTENCE_END, WITHOUT_SPACES
from ..subtitles.model import Word
from ..texts import tr
from . import SPEECH_RATE as RATE
from .engine import UNHEARD, EngineError, SecondChance

log = logging.getLogger(__name__)

DETECTOR = "en"  # the general model, for every language without its own; the ivrit.ai Hebrew model must never be used to detect the language
# Invisible direction marks. The Hebrew model sometimes writes them; the overlay decides direction itself.
DIRECTION_MARKS = dict.fromkeys([0x200E, 0x200F, 0x061C, *range(0x202A, 0x202F), *range(0x2066, 0x206A)])
NOTES = dict.fromkeys(map(ord, "♪♫♬"))  # what it writes when it hears music
# The general model goes on in the style of the text before. Without any, it often leaves out capitals and punctuation, and then copies that
# from its own words for ever. A punctuated example cures it and changes no words (measured on three recordings).
STYLE = {
    "en": "Good morning. How are you? I'm well, thank you.", "es": "Buenos días. ¿Cómo está? Muy bien, gracias.",
    "fr": "Bonjour. Comment allez-vous ? Très bien, merci.", "de": "Guten Morgen. Wie geht es Ihnen? Gut, danke.",
    "it": "Buongiorno. Come sta? Bene, grazie.", "pt": "Bom dia. Como está? Muito bem, obrigado.", "nl": "Goedemorgen. Hoe gaat het? Goed, dank u.",
    "ru": "Доброе утро. Как дела? Хорошо, спасибо.", "uk": "Доброго ранку. Як справи? Добре, дякую.", "pl": "Dzień dobry. Jak się masz? Dobrze, dziękuję.",
    "tr": "Günaydın. Nasılsınız? İyiyim, teşekkürler.", "ar": "صباح الخير. كيف حالك؟ بخير، شكرا.", "zh": "早上好。你好吗？我很好，谢谢。",
    "ja": "おはようございます。お元気ですか？はい、元気です。", "ko": "안녕하세요. 잘 지내세요? 네, 감사합니다.",
}
# After such an example Whisper expects a new sentence. If the sound begins in the middle of one, it often left out everything up to the next, up to 3 s.
# With silence in between it does so no more, and still writes punctuation (TD-033).
SILENCE = 0.25  # s
UNPUNCTUATED = 40  # letters at the end of the context without any sentence end or comma that count as the bad style
MAX_COMPRESSION = 2.4  # text that compresses better than this is Whisper repeating itself
# Noise makes Whisper invent words. In the film test those had a mean word probability of at most 0.42 and a log
# probability below -0.9; real dialogue had at least 0.65 and above -0.4.
MIN_PROBABILITY = 0.4
MIN_LOG_PROBABILITY = -1.0
# Where speech stops, Whisper likes to add a stock phrase ("thank you", "תודה רבה") as a short segment of its own. Measured at
# about 100 pauses in Hebrew: invented ones had a log probability of -0.54 to -0.86 and a last word of at most 0.10 s, real short
# endings at least -0.33 and 0.18 s. Both signs are required.
ADDED_WORDS = 4
ADDED_LOG_PROBABILITY = -0.5
ADDED_LAST_WORD = 0.12  # s

NAMES_TOKENS = 120  # Whisper has 448 for names, context and answer together. With 198 for Hebrew names it left out a third of 25 s of speech


library_folder: Path | None = None  # where EchoSub puts NVIDIA's library if it was not installed with the others


def nvidia_folders() -> list[Path]:
    """Folders with NVIDIA's library."""
    inside, name = ("bin", "cublasLt64_12.dll") if sys.platform == "win32" else ("lib", "libcublasLt.so.12")
    folders = [Path(packages) / "nvidia/cublas" / inside for packages in site.getsitepackages()]
    return [f for f in (*folders, library_folder) if f and (f / name).is_file()]


def _add_nvidia_folders() -> None:
    """CTranslate2 loads cuBLAS by name, so its folder must be on PATH before the first model loads. On Linux it must be loaded already."""
    for folder in nvidia_folders():
        if sys.platform != "win32":
            try:
                for name in ("libcublasLt.so.12", "libcublas.so.12"):  # the second one needs the first
                    ctypes.CDLL(str(folder / name), ctypes.RTLD_GLOBAL)
                return
            except OSError as e:
                log.error("NVIDIA's library could not be loaded: %s", e)  # CTranslate2 will say so too
                continue
        if str(folder) not in os.environ["PATH"]:
            os.add_dll_directory(str(folder))
            os.environ["PATH"] = str(folder) + os.pathsep + os.environ["PATH"]


def fitting(names: str, model) -> str:
    """As many of the names, from the first, as there is room for."""
    kept = names.split(", ") if names else []
    while kept and len(model.hf_tokenizer.encode(", ".join(kept), add_special_tokens=False).ids) > NAMES_TOKENS:
        kept.pop()
    return ", ".join(kept)


class Scrap(Exception):
    """Only a moment of sound is left."""


def without_scraps(encode, longest: Callable[[], float]):
    """If Whisper ends its text just before the end of the sound, faster-whisper starts again for the rest, which costs as much as 30 s of sound. On the
    processor that made every sixth pass of Hebrew speech twice as long, mostly for the silence behind the last word. `longest`: s of a scrap."""
    def careful(features: np.ndarray):
        if not features[..., round(longest() * 100):].any():  # filled up with zeros
            raise Scrap
        return encode(features)

    return careful


def until_sliver(segments):
    """If 10 ms of sound are left after the last words, faster-whisper 1.2.1 finds "Thank you." in them and then fails to give it a time. Everything
    before is good, so this ends there instead of losing it."""
    try:
        yield from segments
    except Scrap:
        return
    except IndexError as e:
        if "boolean index" not in str(e):
            raise
        log.warning("ignored a sliver of sound at the end")


def added_at_end(segment) -> bool:
    last = segment.words[-1]
    return (len(segment.words) <= ADDED_WORDS and segment.avg_logprob < ADDED_LOG_PROBABILITY
            and last.end - last.start < ADDED_LAST_WORD)


# From the most to the least precise. int8 needs about half the graphics memory and is as fast (S1). On the processor it is the fastest.
PRECISIONS = {"cuda": ("float16", "int8_float16", "int8"), "cpu": ("int8",)}  # cards from before 2016 only do the last
# s after which 95% of words are final, in the worst of the long test recordings. For the processor: i5-14400F, 150 s of Hebrew
# (English 17.5; dense Hebrew with automatic language 20.9). Delayed modes have deadlines, so words come sooner there
LATENCY = {"cuda": 2.9, "cpu": 15.3}
LATENCY_FULL = 4.0  # full-size models on the graphics card, worst of Hebrew (English 3.0)
LATENCY_SMALL = {"whisper-small": 8.5, "whisper-base": 6.5}  # on the processor, 60 s of English
# Whisper always looks at 30 s, silence or not, and on the processor that is nearly the whole cost of a language check. 10 s are enough if they hold
# some speech: then the check takes 1.0 instead of 4.6 s (i5-14400F). Small models need the 30 s, and are quick. Transcribing like that is no good:
# it makes Whisper repeat itself (TD-038).
SHORT_CHECK, SHORT_NEEDS = 10, 4  # s looked at, s of sound that must be there
SCRAP = 0.35  # s; too short for a word
CHOOSE_PROCESSOR = tr('To go on without it, choose "Processor" under "Run on". That is much slower.')


def prompt(context: str, language: str) -> str | None:
    if len(context) >= UNPUNCTUATED and not any(c in context[-UNPUNCTUATED:] for c in (*SENTENCE_END, ",", "،", "，", "、")):
        context = ""
    return context or STYLE.get(language)


def full_size(model: str) -> bool:
    return model.endswith("-large")


def out_of_memory(e: Exception) -> bool:
    return "out of memory" in str(e).lower()


class MissingModel(EngineError):
    """`language` was heard, but its model is not on this PC."""

    def __init__(self, language: str):
        super().__init__(tr("{language} is spoken, but its speech model is not on this PC. Press Stop, then Start to download it.", language=NAMES.get(language, language)))
        self.language = language


class WhisperEngine:
    """`models` maps a language to a local model folder. Models load on first use, or with `load`.

    "en" is the general model, used for every language without its own. `device` is cuda (the graphics card) or cpu. The engine never changes it by itself; `use` does, when the user asks for it.
    """

    def __init__(self, models: dict[str, Path], device: str = "cuda", beam_size: int = 5):
        self._paths, self.device, self._beam = models, device, beam_size
        self._loaded = {}
        self._lock = threading.Lock()
        self._try = SecondChance(self.free)
        self._now = threading.local()  # about the pass of this thread; other computers have threads of their own
        self._language: str | None = None
        self.reduced = False  # a model runs with less precision because memory was short
        self.wanted: str | None = None  # language whose model was missing
        self.names = ""  # that may be said, given by the user, with commas between them

    @property
    def latency(self) -> float:
        return self.latency_of(self._language)

    def latency_of(self, language: str | None) -> float:
        name = self._path(language or DETECTOR).name
        return LATENCY_SMALL.get(name, LATENCY["cpu"]) if self.device == "cpu" else LATENCY_FULL if full_size(name) else LATENCY["cuda"]

    def _path(self, language: str) -> Path:
        return self._paths.get(language) or self._paths[DETECTOR]

    @property
    def slow(self) -> bool:
        """A pass takes seconds, about 5 on an i5-14400F, however short its sound is. So passes should be few and long."""
        return self.device == "cpu"

    def use(self, device: str, models: dict[str, Path] | None = None, language: str | None = None) -> None:
        """Not while a session runs. `language`: the one that will be spoken, if it is known."""
        with self._lock:
            self._language, self.wanted = language, None
            if (device, models or self._paths) != (self.device, self._paths):
                self.device, self._paths, self.reduced = device, models or self._paths, False
                self._loaded.clear()  # gives the memory back

    def free(self) -> None:
        """Gives the memory back. The models load again when they are needed."""
        with self._lock:
            if self._loaded:
                log.info("speech models left the memory")
            self._loaded.clear()

    def prepare(self, language: str | None) -> None:
        """Load what a session needs. If the language is still open, the special models that are here are loaded too."""
        if language:
            self.load(language)
            return
        for code, path in self._paths.items():
            if code == DETECTOR or (path / "model.bin").is_file():
                self.load(code)

    def load(self, language: str):
        with self._lock:
            path = self._path(language)
            if path not in self._loaded:
                if language in self._paths and language != DETECTOR and not path.exists():
                    self.wanted = language
                    raise MissingModel(language)
                _add_nvidia_folders()
                os.environ.setdefault("HF_HUB_OFFLINE", "1")  # local folders only; never contact a server
                self._loaded[path] = self._open(path, language)
            return self._loaded[path]

    def _open(self, path: Path, language: str):
        import ctranslate2
        from faster_whisper import WhisperModel

        if self.device == "cuda" and not ctranslate2.get_cuda_device_count():
            raise EngineError(tr("No NVIDIA graphics card that EchoSub can use was found. {hint}", hint=CHOOSE_PROCESSOR))
        possible = ctranslate2.get_supported_compute_types(self.device)
        # Two full-size models at float16 fill an 8 GB card. Windows then does not refuse, but everything becomes many times slower.
        precisions = [p for p in PRECISIONS[self.device] if p in possible and not (p == "float16" and full_size(path.name))] or ["default"]
        for precision in precisions:
            try:
                model = WhisperModel(str(path), device=self.device, compute_type=precision, cpu_threads=max(4, (os.cpu_count() or 8) // 2))
            except (RuntimeError, ValueError, OSError) as e:
                if not out_of_memory(e):
                    raise EngineError(tr("Could not load the {language} model: {problem}", language=language, problem=e)) from e
                log.warning("not enough memory for the %s model on %s with %s", language, self.device, precision)
                continue
            log.info("loaded %s model on %s, %s", language, self.device, precision)
            if self.device == "cpu":
                model.encode = without_scraps(model.encode, lambda: getattr(self._now, "scrap", SCRAP))
            self.reduced = self.reduced or precision != precisions[0]
            return model
        raise self._memory_error()

    def _memory_error(self) -> EngineError:
        if self.device == "cpu":
            return EngineError(tr("There is not enough free memory for the speech model. Close some programs, then press Start."))
        return EngineError(tr("The graphics card has too little free memory. Close games or other heavy programs, then press Start. {hint}", hint=CHOOSE_PROCESSOR))

    def _failed(self, what: str, e: RuntimeError) -> EngineError:
        return self._memory_error() if out_of_memory(e) else EngineError(tr("{what} failed: {problem}", what=what, problem=e))

    def transcribe(self, audio: np.ndarray, language: str, context: str, names: str | None = None, goes_on: bool = False) -> list[Word]:
        """`names` in place of our own: another computer asks for its user."""
        before = prompt(context, language)
        added = SILENCE if before and before == STYLE.get(language) else 0.0
        if added:
            audio = np.concatenate((np.zeros(int(added * RATE), np.float32), audio))

        def work() -> list:
            model = self.load(language)
            segments, _ = model.transcribe(
                audio, language=language, beam_size=self._beam, word_timestamps=True, temperature=0.0,
                condition_on_previous_text=False, initial_prompt=before,
                hotwords=fitting(self.names if names is None else names, model) or None,
            )
            return list(until_sliver(segments))  # the work happens while they are read

        self._now.scrap = UNHEARD if goes_on else SCRAP
        try:
            segments = self._try(work)
        except RuntimeError as e:
            raise self._failed(tr("Transcription"), e) from e
        finally:
            self._now.scrap = SCRAP
        if segments and segments[-1].words and added_at_end(segments[-1]):
            segments.pop()
        words: list[Word] = []
        for s in segments:
            if not s.words or s.compression_ratio > MAX_COMPRESSION or s.avg_logprob < MIN_LOG_PROBABILITY:
                continue
            if sum(w.probability for w in s.words) / len(s.words) < MIN_PROBABILITY:
                continue
            for w in s.words:
                raw = w.word.translate(DIRECTION_MARKS | NOTES)
                text, start, end = raw.strip(), max(0.0, float(w.start) - added), max(0.0, float(w.end) - added)
                if not text:
                    continue
                if words and not raw.startswith(" ") and language not in WITHOUT_SPACES:  # "10" + ",000": one word
                    p = words[-1]
                    words[-1] = Word(p.text + text, p.start, end, min(p.probability, float(w.probability)), language)
                else:
                    words.append(Word(text, start, end, float(w.probability), language))
        return words

    def detect(self, audio: np.ndarray) -> dict[str, float]:
        def work() -> list[tuple[str, float]]:
            model = self.load(DETECTOR)
            if self.device != "cpu" or self._path(DETECTOR).name in LATENCY_SMALL or len(audio) < SHORT_NEEDS * RATE:
                return model.detect_language(audio)[2]
            frames = SHORT_CHECK * 100
            sound = model.feature_extractor(audio[-SHORT_CHECK * RATE:])[..., :frames]
            sound = np.pad(sound, ((0, 0), (0, frames - sound.shape[-1])))
            return [(token[2:-2], p) for token, p in model.model.detect_language(model.encode(sound))[0]]

        try:
            every = self._try(work)
        except Scrap:
            return {}  # nobody can tell
        except RuntimeError as e:
            raise self._failed(tr("Language detection"), e) from e
        return {code: float(p) for code, p in every if code in NAMES}
