# meikipop/reading/counter.py
"""Counts the kana and kanji of the lines that were read."""
import re
from collections import deque
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Callable, Dict, Optional

_COUNTED = re.compile('[\u3041-\u3096\u309d-\u309f\u30a1-\u30fa\u30fc-\u30ff\uff66-\uff9f々〆〇'
                      '\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]')

# A line that left the screen faster than this was skipped, not read.
FASTEST_READING = 25  # characters per second
MIN_SHOWN_S, MAX_SHOWN_S = 0.25, 4.0
# More text than this at once is a backlog or skipped text that ran together.
MAX_LINE = 500
REMEMBERED_LINES = 300
# A short line, such as はい, can come again. Only right after itself is it a repeat.
SHORT_LINE, SHORT_MEMORY = 6, 3
FUZZY_MEMORY = 40
ALIKE = 0.8


def counted_characters(text: str) -> str:
    return ''.join(_COUNTED.findall(text or ''))


def alike(a: str, b: str) -> bool:
    """The same line, when OCR can read a few characters differently each time."""
    if a == b:
        return True
    longer = max(len(a), len(b))
    if longer < 4 or min(len(a), len(b)) < longer * 0.7:
        return False
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    return matcher.quick_ratio() >= ALIKE and matcher.ratio() >= ALIKE


@dataclass
class _Line:
    text: str
    from_ocr: bool
    counted: int = 0  # characters of this line that are in the total already
    shown: float = 0.0

    @property
    def is_done(self) -> bool:
        return self.counted >= len(self.text)

    @property
    def needed(self) -> float:
        return min(MAX_SHOWN_S, max(MIN_SHOWN_S, (len(self.text) - self.counted) / FASTEST_READING))


@dataclass
class _Game:
    current: Optional[_Line] = None
    read: deque = field(default_factory=lambda: deque(maxlen=REMEMBERED_LINES))


class CharacterCounter:
    """`add_line` takes each new line, and `tick` the time that the game had the focus."""

    def __init__(self, on_count: Callable[[str, int], None]):
        self._on_count = on_count
        self._games: Dict[str, _Game] = {}

    def add_line(self, path: str, text: str, from_ocr: bool = False):
        text = counted_characters(text)
        if not text:
            return
        game = self._games.setdefault(path, _Game())
        current = game.current
        if len(text) > MAX_LINE:
            if current and not current.is_done:
                game.current = None
            return
        if current:
            fuzzy = from_ocr or current.from_ocr
            if self._starts_with(text, current.text, fuzzy):  # the same line, now longer
                if len(text) > len(current.text):
                    current.text, current.shown = text, 0.0
                return
            if self._starts_with(current.text, text, fuzzy):
                return
        if self._was_read(game, text, from_ocr):
            return
        game.current = _Line(text, from_ocr)

    @staticmethod
    def _starts_with(text: str, start: str, fuzzy: bool) -> bool:
        if len(text) < len(start):
            return False
        return text.startswith(start) or (fuzzy and alike(text[:len(start)], start))

    @staticmethod
    def _was_read(game: _Game, text: str, from_ocr: bool) -> bool:
        lines = list(game.read)
        if len(text) < SHORT_LINE:
            lines = lines[-SHORT_MEMORY:]
        if any(line.text == text for line in lines):
            return True
        return any(alike(line.text, text) for line in lines[-FUZZY_MEMORY:] if from_ocr or line.from_ocr)

    def tick(self, path: Optional[str], seconds: float):
        game = self._games.get(path) if path else None
        line = game.current if game else None
        if line is None or line.is_done:
            return
        line.shown += seconds
        if line.shown >= line.needed:
            new = len(line.text) - line.counted
            if line.counted:
                game.read.pop()  # its shorter version
            line.counted = len(line.text)
            game.read.append(_Line(line.text, line.from_ocr))
            self._on_count(path, new)
