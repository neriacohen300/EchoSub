"""Finds the words at which another person starts to speak. It does not know who speaks.

pyannote's segmentation model tells three voices apart within 10 s of sound, but numbers them anew each time. So the words before are always
looked at again together with the new ones, and only a change between two neighbours counts. It runs on the processor, about 30 ms for 10 s.
"""

import logging
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import numpy as np

from ..languages import SENTENCE_END
from ..subtitles.model import Word
from . import SPEECH_RATE as RATE

log = logging.getLogger(__name__)

MODEL = "onnx/model.onnx"
WINDOW = 10.0  # s, what the model was trained on
AFTER = 0.3  # s of sound after a word
STEP, FIRST = 270 / RATE, 991 / 2 / RATE  # s between the model's answers, and the middle of the first
VOICES = 3
SETS = ((), (0,), (1,), (2,), (0, 1), (0, 2), (1, 2))  # what the model's seven answers mean: who is speaking
# The numbers below were chosen on 8 minutes of a meeting; see TD-028
FLOOR = 0.2  # so that no voice is ever impossible
AROUND = 0.1  # s; Whisper's word times are not exact
STAY = 2.0  # how much better another voice must fit to change within a sentence
SENTENCE = -0.2  # and between two sentences, where changes are usual


class SpeakerChanges:
    """`audio(position, count)` gives sound at 16 kHz. For one thread. The model is loaded when it is first needed."""

    def __init__(self, folder: Path):
        self._folder, self._model = folder, None

    def prepare(self) -> None:
        if self._model is None:
            import onnxruntime

            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = 2
            self._model = onnxruntime.InferenceSession(str(self._folder / MODEL), options, providers=["CPUExecutionProvider"])

    def voices(self, sound: np.ndarray) -> np.ndarray:
        """How likely each voice speaks, for every STEP."""
        self.prepare()
        answers = self._model.run(None, {"input_values": sound[None, None].astype(np.float32)})[0][0]
        likely = np.exp(answers - answers.max(1, keepdims=True))
        likely /= likely.sum(1, keepdims=True)
        return np.stack([likely[:, [i for i, s in enumerate(SETS) if v in s]].sum(1) for v in range(VOICES)], 1)


def path(fits: np.ndarray, cost: list[float]) -> list[int]:
    """The best voice for every word. `fits`: words by voices; `cost[i]`: of a change right before word i."""
    best, came = fits[0], []
    for fit, change in zip(fits[1:], cost[1:]):
        options = best[:, None] - change * (1 - np.eye(len(best)))
        came.append(options.argmax(0))
        best = options.max(0) + fit
    out = [int(best.argmax())]
    for back in reversed(came):
        out.append(int(back[out[-1]]))
    return out[::-1]


class Turns:
    """Marks the words of one stretch of sound, in the order in which they are given out."""

    def __init__(self, changes: SpeakerChanges, audio: Callable[[int, int], np.ndarray]):
        self._changes, self._audio = changes, audio
        self._before: list[Word] = []
        self._failed = False

    def mark(self, words: list[Word], first: int, end: int) -> list[Word]:
        """`words` with `turn` set where another person starts. Sound is there from position `first` to `end`."""
        if self._failed:
            return words
        out: list[Word] = []
        while words:
            start = (self._before or words)[-1 if self._before else 0].start
            until = max(words[0].end + AFTER, start + WINDOW)
            count = max(1, sum(w.end + AFTER <= until for w in words))
            new, words = words[:count], words[count:]
            try:
                out += self._mark(new, first, end)
            except Exception:  # subtitles without dashes are better than none
                log.exception("looking for a change of speaker failed, going on without")
                self._failed = True
                return out + new + words
            self._before = [w for w in self._before + new if w.end > new[-1].end - WINDOW]
        return out

    def _mark(self, new: list[Word], first: int, end: int) -> list[Word]:
        stop = min(end, int((new[-1].end + AFTER) * RATE))
        begin = max(first, stop - int(WINDOW * RATE))
        old = [w for w in self._before if w.start >= begin / RATE]
        if stop - begin < RATE // 2 or not old and len(new) == 1:
            return new
        voices = np.log(FLOOR + self._changes.voices(self._audio(begin, stop - begin)))
        words = old + new
        fits, cost = [], []
        for before, w in zip([None, *words], words):
            a = max(0, min(int((w.start - AROUND - begin / RATE - FIRST) / STEP), len(voices) - 1))
            b = max(a + 1, int((w.end + AROUND - begin / RATE - FIRST) / STEP) + 1)
            fits.append(voices[a:b].mean(0) * min(1.0, 0.4 + w.end - w.start))  # a short word says less about the voice
            cost.append(SENTENCE if before and before.text.endswith(SENTENCE_END) else STAY)
        who = path(np.array(fits), cost)
        marked = [replace(w, turn=i > 0 and who[i] != who[i - 1]) for i, w in enumerate(words)]
        return marked[len(old):]
