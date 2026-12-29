# meikipop/reading/lookups.py
"""Tells real lookups from words that the mouse only passed."""
import time
from collections import deque
from typing import Callable, Optional

from meikipop.reading.counter import alike, counted_characters

LOOKUP_AFTER_S = 0.5
WORD_AFTER_S = 1.0
REMEMBERED = 1000


class LookupWatcher:
    """
    The popup calls `tick` all the time with the word that it shows, or None.
    `on_lookup()` runs once for a word in a line, and `on_word(entry, hit)` once each time that the popup
    stays open for a second.
    """

    def __init__(self, on_lookup: Callable[[], None], on_word: Callable[[object, object], None]):
        self._on_lookup, self._on_word = on_lookup, on_word
        self._word = None
        self._since = 0.0
        self._stage = 0
        self._counted = deque(maxlen=REMEMBERED)  # (word, line)

    def tick(self, entry, hit, now: Optional[float] = None):
        now = time.monotonic() if now is None else now
        word = (entry.written_form, entry.reading or '') if entry is not None and hit is not None else None
        if word != self._word:
            self._word, self._since, self._stage = word, now, 0
        if word is None:
            return
        shown = now - self._since
        if self._stage == 0 and shown >= LOOKUP_AFTER_S:
            self._stage = 1
            line = counted_characters(hit.line)
            if not any(known == word and alike(known_line, line) for known, known_line in self._counted):
                self._counted.append((word, line))
                self._on_lookup()
        if self._stage == 1 and shown >= WORD_AFTER_S:
            self._stage = 2
            self._on_word(entry, hit)
