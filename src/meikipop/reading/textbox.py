# meikipop/reading/textbox.py
"""Reads the text box that the user drew in a game, for games without a hook."""
import logging
import statistics
import time
from typing import List, Optional, Tuple

from meikipop.ocr.interface import Paragraph

logger = logging.getLogger(__name__)

Rect = Tuple[int, int, int, int]  # left, top, width, height in pixels of the screen

_SIZE = (48, 16)
_CELL_CHANGED = 10  # of 255
FURIGANA_SIZE = 0.65
# With a moving background, the box never holds still. Read it anyway after this time.
LONGEST_WAIT_S = 3.0


def to_relative(box: Rect, window: Rect) -> Optional[List[float]]:
    """The box as parts of the window, so it still fits when the window moves or changes its size."""
    left, top = max(box[0], window[0]), max(box[1], window[1])
    right = min(box[0] + box[2], window[0] + window[2])
    bottom = min(box[1] + box[3], window[1] + window[3])
    if right - left < 10 or bottom - top < 10:
        return None
    return [round((left - window[0]) / window[2], 5), round((top - window[1]) / window[3], 5),
            round((right - left) / window[2], 5), round((bottom - top) / window[3], 5)]


def to_screen(box: List[float], window: Rect) -> Rect:
    return (window[0] + round(box[0] * window[2]), window[1] + round(box[1] * window[3]),
            max(1, round(box[2] * window[2])), max(1, round(box[3] * window[3])))


def text_of(paragraphs: Optional[List[Paragraph]]) -> str:
    """The text of the box in reading order, without furigana."""
    def size(p):
        sizes = [w.box.width if p.is_vertical else w.box.height for w in p.words if w.box]
        return statistics.median(sizes) if sizes else 0

    sized = [(size(p), p) for p in paragraphs or [] if p.full_text]
    if not sized:
        return ''
    largest = max(s for s, _ in sized)
    main = [p for s, p in sized if s >= largest * FURIGANA_SIZE]
    main.sort(key=lambda p: -p.box.center_x if p.is_vertical else p.box.center_y)
    return '\n'.join(p.full_text for p in main)


class ChangeDetector:
    """Says when a picture shows new text that stopped changing."""

    def __init__(self):
        self._last = None
        self._read = None
        self._changed_at = None

    def is_ready(self, image, now: float) -> bool:
        small = image.convert('L').resize(_SIZE).tobytes()
        is_still = self._last is not None and not self._differs(small, self._last)
        self._last = small
        if self._read is not None and not self._differs(small, self._read):
            self._changed_at = None
            return False
        if self._changed_at is None:
            self._changed_at = now
        if not is_still and now - self._changed_at < LONGEST_WAIT_S:
            return False
        self._read, self._changed_at = small, None
        return True

    @staticmethod
    def _differs(a: bytes, b: bytes) -> bool:
        changed = sum(1 for x, y in zip(a, b) if abs(x - y) > _CELL_CHANGED)
        return changed >= 4


class TextBoxReader:
    """`window_rect`, `grab` and `scan` reach the window, the screen and OCR."""

    def __init__(self, window_rect, grab, scan):
        self._window_rect, self._grab, self._scan = window_rect, grab, scan
        self._path = None
        self._detector = ChangeDetector()

    def read(self, window, path: str, box: List[float]) -> Optional[str]:
        """New text in the box, or None."""
        if path != self._path:
            self._path, self._detector = path, ChangeDetector()
        rect = self._window_rect(window)
        image = self._grab(to_screen(box, rect)) if rect else None
        if image is None or not self._detector.is_ready(image, time.monotonic()):
            return None
        return text_of(self._scan(image)) or None
