"""Decides which language is being spoken without flipping on a single borrowed word."""

SURE = 0.90  # share of the probability at which one result is enough to switch
LIKELY = 0.50  # and at which the second of two equal results is


class LanguageTracker:
    def __init__(self, fixed: str | None = None):
        self.fixed = fixed
        self.current = fixed
        self._candidate: str | None = None

    def update(self, probabilities: dict[str, float]) -> str | None:
        """Take one detection result and return the language to use."""
        total = sum(probabilities.values())
        if self.fixed or total <= 0:
            return self.current
        best = max(probabilities, key=probabilities.get)
        if best == self.current:
            self._candidate = None
        elif self.current is None or probabilities[best] / total >= SURE or (best == self._candidate and probabilities[best] / total >= LIKELY):
            self.current, self._candidate = best, None
        else:
            self._candidate = best
        return self.current
