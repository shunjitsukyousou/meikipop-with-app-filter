# meikipop/hook/textclean.py
"""Removes what hooks add to a line: control characters, markup, and repeated characters or lines."""
import re
from collections import Counter

MAX_CLEAN_LENGTH = 3000

_CONTROL = re.compile('[\x00-\x09\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff\ufff0-\uffff'
                      '\ud800-\udfff\ue000-\uf8ff]')
_TAG = re.compile(r'<(/?)[A-Za-z#][^<>\n]{0,80}>')
_LINE_BREAK = re.compile(r'\\[nr]|<br ?/?>|\r\n?', re.IGNORECASE)


def _runs(text: str):
    runs = []
    for char in text:
        if runs and runs[-1][0] == char:
            runs[-1][1] += 1
        else:
            runs.append([char, 1])
    return runs


def remove_repeated_characters(text: str) -> str:
    """今今日日はは -> 今日は. Real doubles such as ああ or 々 stay, because the whole line must repeat."""
    runs = _runs(text)
    if len(runs) < 4:
        return text
    times, _ = Counter(count for _, count in runs).most_common(1)[0]
    if times < 2:
        return text
    regular = sum(1 for _, count in runs if count % times == 0)
    if regular < len(runs) * 0.9:
        return text
    return ''.join(char * max(1, round(count / times)) for char, count in runs)


def remove_repeated_text(text: str) -> str:
    """The same sentence two or more times in a row -> once. はいはい and ドキドキ stay."""
    length = len(text)
    for unit in range(5, length // 2 + 1):
        if length % unit:
            continue
        times = length // unit
        if (times >= 3 or unit >= 6) and text[:unit] * times == text:
            return text[:unit]
    return text


def remove_growing_text(text: str) -> str:
    """ああいあいう (each step of a typewriter effect) -> あいう."""
    length = len(text)
    # The full line comes last. The steps before it are its own beginnings, each one character shorter.
    for size in range(3, min(length, 200)):
        line = text[length - size:]
        rest, step, steps = length - size, size - 1, 1
        while rest > 0 and step > 0 and text.startswith(line[:step], rest - step) and rest >= step:
            rest -= step
            step -= 1
            steps += 1
        if rest == 0 and steps >= 3:
            return line
    return text


def _merge_lines(lines):
    """Drops a line that repeats the one before it, or that only is the start of the next one."""
    result = []
    for line in lines:
        if result and line.startswith(result[-1]):
            result[-1] = line
        elif not result or not result[-1].startswith(line) or len(line) < 3:
            result.append(line)
    return result


def clean(text: str) -> str:
    text = _LINE_BREAK.sub('\n', (text or '')[:MAX_CLEAN_LENGTH])
    text = _CONTROL.sub('', _TAG.sub('', text))
    lines = []
    for line in text.split('\n'):
        line = line.strip()
        if line:
            line = remove_repeated_characters(line)
            line = remove_growing_text(line)
            lines.append(remove_repeated_text(line))
    lines = _merge_lines(lines)
    half = len(lines) // 2
    if half and len(lines) % 2 == 0 and lines[:half] == lines[half:]:
        lines = lines[:half]
    return '\n'.join(lines)
