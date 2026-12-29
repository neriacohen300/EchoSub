"""Translates sentences with CTranslate2. Hebrew-English has models of its own; one model covers about 100 other languages."""

import logging
import re
import threading
from collections import OrderedDict
from pathlib import Path

from ..languages import NAMES, NOT_TRANSLATED, SENTENCE_END
from ..texts import tr
from ..transcribe.engine import EngineError, SecondChance

log = logging.getLogger(__name__)

PAIRS = {("he", "en"): "translate-he-en", ("en", "he"): "translate-en-he"}
MANY = {"best": "translate-100-large", "small": "translate-100-small"}
SAME_AS = {"jw": "jv", "nn": "no", "yue": "zh"}  # what it calls them
KEPT = 500  # sentences remembered; a growing subtitle asks for the same ones again
BEAM = 3
LONGEST = 200  # pieces of words in one answer; a model that repeats itself stops here
_BETWEEN = re.compile(r"(?<=[" + re.escape("".join(SENTENCE_END)) + r"])\s+|(?<=[。？！])")


def sentences(text: str) -> list[str]:
    """The models were trained on single sentences and may leave out the second of two."""
    return [s for s in (part.strip() for part in _BETWEEN.split(text)) if s]


def model_for(source: str, target: str, quality: str) -> str | None:
    """Name of the model needed, or None if there is nothing to translate or no model can."""
    if source == target or source in NOT_TRANSLATED:
        return None
    return PAIRS.get((source, target)) or MANY[quality]


class Translator:
    """`folder` holds the models. They load on first use, or with `load`. Any thread may call it."""

    def __init__(self, folder: Path, device: str = "cuda", quality: str = "best"):
        self._folder, self.device, self.quality = folder, device, quality
        self._loaded = {}
        self._known: OrderedDict[tuple[str, str, str], str] = OrderedDict()
        self._lock = threading.Lock()
        self._try = SecondChance(self._loaded.clear)

    def use(self, device: str, quality: str) -> None:
        """Not while a session runs."""
        with self._lock:
            if (device, quality) != (self.device, self.quality):
                self.device, self.quality = device, quality
                self._loaded.clear()
                self._known.clear()

    def free(self) -> None:
        with self._lock:
            self._loaded.clear()

    def load(self, source: str, target: str) -> None:
        with self._lock:
            if name := model_for(source, target, self.quality):
                self._open(self._present(name, source, target))

    def _present(self, name: str, source: str, target: str) -> str:
        """The special model of a pair is optional: the general one can do it too, less well."""
        if name in PAIRS.values() and not (self._folder / name / "model.bin").is_file():
            name = MANY[self.quality]
        if not (self._folder / name / "model.bin").is_file():
            raise EngineError(tr("The model that translates {language} to {target} is missing. Stop, then press Start to download it.", language=NAMES.get(source, source), target=NAMES.get(target, target)))
        return name

    def _open(self, name: str):
        if name not in self._loaded:
            import ctranslate2
            import sentencepiece

            folder = self._folder / name
            pair = (folder / "src.spm.model").is_file()
            try:
                model = ctranslate2.Translator(str(folder), device=self.device, compute_type="int8" if self.device == "cpu" else "auto")
                files = ("src.spm.model", "tgt.spm.model") if pair else ("sentencepiece.bpe.model",) * 2
                reader, writer = (sentencepiece.SentencePieceProcessor(model_file=str(folder / f)) for f in files)
            except (RuntimeError, ValueError, OSError) as e:
                raise self._failed(e) from e
            log.info("loaded %s on %s, %s", name, self.device, model.compute_type)
            self._loaded[name] = (model, reader, writer, pair)
        return self._loaded[name]

    def _failed(self, e: Exception) -> EngineError:
        if "out of memory" in str(e).lower():
            return EngineError(tr("There is not enough free memory for translation. Close some programs, or choose a smaller speech model under Settings."))
        return EngineError(tr("Translation failed: {problem}", problem=e))

    def translate(self, text: str, source: str, target: str) -> str | None:
        """None if this language cannot be translated, or needs no translation."""
        if model_for(source, target, self.quality) is None:
            return None
        parts = sentences(text)
        with self._lock:
            new = [p for p in dict.fromkeys(parts) if (source, target, p) not in self._known]
            if new:
                for part, answer in zip(new, self._run(new, source, target)):
                    self._known[source, target, part] = answer
            out = []
            for p in parts:
                self._known.move_to_end((source, target, p))
                out.append(self._known[source, target, p])
            while len(self._known) > KEPT:
                self._known.popitem(last=False)
        return " ".join(filter(None, out))

    def _run(self, texts: list[str], source: str, target: str) -> list[str]:
        name = self._present(model_for(source, target, self.quality), source, target)

        def work() -> list[str]:
            model, reader, writer, pair = self._open(name)
            pieces, prefix = reader.encode(texts, out_type=str), None
            if not pair:
                s, t = (f"__{SAME_AS.get(code, code)}__" for code in (source, target))
                pieces, prefix = [[s, *p, "</s>"] for p in pieces], [[t]] * len(texts)
            results = model.translate_batch(pieces, target_prefix=prefix, beam_size=BEAM, max_decoding_length=LONGEST,
                                            no_repeat_ngram_size=4, max_batch_size=16)
            return [writer.decode(r.hypotheses[0][0 if pair else 1 :]).strip() for r in results]

        try:
            return self._try(work)
        except RuntimeError as e:
            raise self._failed(e) from e


class Translation:
    """What a session needs: a translator with the target already chosen."""

    def __init__(self, translator: Translator, target: str, keep_original: bool = False):
        self._translator, self.target, self.keep_original = translator, target, keep_original

    def prepare(self, source: str | None) -> None:
        if source:
            self._translator.load(source, self.target)

    def possible(self, source: str) -> bool:
        return model_for(source, self.target, self._translator.quality) is not None

    def __call__(self, text: str, source: str) -> str | None:
        return self._translator.translate(text, source, self.target)
