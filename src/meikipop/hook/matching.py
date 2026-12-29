# meikipop/hook/matching.py
"""Compares hooked lines with the text that OCR sees, and finds the same character in both."""
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import List, Optional, Sequence, Tuple

# A hooked line and an OCR paragraph with this score are the same text (1.0 = every character).
MATCH_SCORE = 0.6
# Shorter lines, such as はい, say too little about which stream is the right one.
MIN_LINE_LENGTH = 5

_JAPANESE_OR_CHINESE = re.compile('[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')

# Characters that OCR confuses count as the same one.
_LOOKALIKES = str.maketrans({
    'ぁ': 'あ', 'ぃ': 'い', 'ぅ': 'う', 'ぇ': 'え', 'ぉ': 'お', 'っ': 'つ', 'ゃ': 'や', 'ゅ': 'ゆ', 'ょ': 'よ',
    'ゎ': 'わ', 'ゕ': 'か', 'ゖ': 'け', '―': '一', 'ー': '一', '口': 'ろ', '工': 'え', '力': 'か', '夕': 'た',
    '二': 'に', '卜': 'と', '八': 'は',
})


def _fold(char: str) -> str:
    """One or more comparable characters for `char`, or '' when it does not matter."""
    result = []
    for c in unicodedata.normalize('NFKC', char):
        if '\u30a1' <= c <= '\u30f6':
            c = chr(ord(c) - 0x60)
        if c.isalnum() or c in '々ー―':
            result.append(c.lower().translate(_LOOKALIKES))
    return ''.join(result)


@dataclass
class FoldedText:
    """A text without spaces and punctuation, with the place of each character in the original."""
    original: str
    text: str = ''
    positions: List[int] = field(default_factory=list)
    pairs: frozenset = frozenset()

    @classmethod
    def of(cls, original: str) -> 'FoldedText':
        chars, positions = [], []
        for index, char in enumerate(original):
            for c in _fold(char):
                chars.append(c)
                positions.append(index)
        text = ''.join(chars)
        return cls(original, text, positions, frozenset(text[i:i + 2] for i in range(len(text) - 1)))


def has_target_text(text: str) -> bool:
    return bool(_JAPANESE_OR_CHINESE.search(text))


def score(line: FoldedText, seen: FoldedText) -> float:
    """How much of the hooked `line` and the OCR text `seen` is the same (0 to 1)."""
    shorter = min(len(line.text), len(seen.text))
    if shorter < MIN_LINE_LENGTH:
        return 0.0
    # Cheap check first: most streams of a game have nothing in common with the screen.
    if len(line.pairs & seen.pairs) < 0.3 * min(len(line.pairs), len(seen.pairs)):
        return 0.0
    blocks = SequenceMatcher(None, line.text, seen.text, autojunk=False).get_matching_blocks()
    same = sum(block.size for block in blocks if block.size > 1)
    alike = 2 * same / (len(line.text) + len(seen.text))
    if len(line.text) >= 8 and same >= 0.85 * len(line.text):
        # OCR put more into the paragraph, such as the name of the speaker or a button.
        alike = max(alike, 0.75 * same / len(line.text))
    return alike


def best_score(line: FoldedText, paragraphs: Sequence[FoldedText]) -> float:
    return max((score(line, seen) for seen in paragraphs), default=0.0)


def map_index(seen: FoldedText, line: FoldedText, index: int) -> Optional[int]:
    """The place in the hooked line of the character at `index` of the OCR text, or None."""
    if not line.text or index >= len(seen.original):
        return None
    try:
        at = seen.positions.index(index)
    except ValueError:
        return None  # punctuation: there is no word here
    if len(seen.text) < MIN_LINE_LENGTH:
        # A short rest of a line, such as だった。, must be there exactly once.
        found = line.text.find(seen.text)
        if len(seen.text) < 2 or found < 0 or line.text.find(seen.text, found + 1) >= 0:
            return None
        return line.positions[found + at]

    blocks = SequenceMatcher(None, seen.text, line.text, autojunk=False).get_matching_blocks()
    if sum(block.size for block in blocks) < 0.6 * len(seen.text):
        return None
    before = None
    for block in blocks:
        if block.a <= at < block.a + block.size:
            return line.positions[block.b + at - block.a]
        if block.a > at:
            # OCR read this character wrong. Between two parts that match, count from the nearer one.
            start_a, start_b = (before.a + before.size, before.b + before.size) if before else (None, None)
            gap_a = block.a - start_a if before else None
            gap_b = block.b - start_b if before else None
            if before is None or (at - start_a) > (block.a - 1 - at):
                target = block.b - (block.a - at)
            else:
                target = start_b + at - start_a
            if before and gap_b == 0:
                return None
            if gap_a is not None and abs(gap_a - gap_b) > 3:
                return None
            if block.size == 0 and before is not None:  # after the last part that matches
                target = start_b + at - start_a
            low = start_b if before else 0
            high = block.b if block.size else len(line.text)
            return line.positions[target] if low <= target < high else None
        if block.size:
            before = block
    return None


def find_in_lines(seen_text: str, index: int, lines: Sequence[FoldedText]) -> Optional[Tuple[FoldedText, int]]:
    """The hooked line under the mouse and the place in it. The newest line comes first in `lines`."""
    seen = FoldedText.of(seen_text)
    if not seen.text:
        return None
    best = None
    for age, line in enumerate(lines):
        if len(seen.text) >= MIN_LINE_LENGTH:
            if not line.pairs & seen.pairs:
                continue
            blocks = SequenceMatcher(None, seen.text, line.text, autojunk=False).get_matching_blocks()
            value = sum(b.size for b in blocks if b.size > 1) / len(seen.text)
            if value < MATCH_SCORE:
                continue
        elif age == 0 and seen.text in line.text:
            value = 1.0
        else:
            continue
        if best is None or value > best[0] + 0.02:  # on a tie, the newer line wins
            best = (value, line)
    if best is None:
        return None
    position = map_index(seen, best[1], index)
    return None if position is None else (best[1], position)
