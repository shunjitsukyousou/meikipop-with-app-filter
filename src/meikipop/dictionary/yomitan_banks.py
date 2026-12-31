# meikipop/dictionary/yomitan_banks.py
"""Reads the kanji and frequency banks of Yomitan zips. The import scripts read the term banks."""
import json
import os
import re
import zipfile
from typing import Dict, Optional, Set, Tuple

from meikipop.dictionary import store

_BANK = re.compile(r'(term_meta|kanji_meta|term|kanji)_bank_\d+\.json$')
KANA_MARK = '㋕'  # Jiten and JPDB mark the rank of the kana spelling with it
_KANJI = re.compile('[\u3400-\u9fff\uf900-\ufaff々]')


def _banks(zf: zipfile.ZipFile, kind: str):
    names = [n for n in zf.namelist() if (m := _BANK.match(os.path.basename(n))) and m.group(1) == kind]
    for name in sorted(names):
        with zf.open(name) as f:
            yield json.load(f)


def read_index(zf: zipfile.ZipFile) -> dict:
    with zf.open('index.json') as f:
        return json.load(f)


def has_terms(zf: zipfile.ZipFile) -> bool:
    """Like 'term' in contents(zf), without reading the banks."""
    return any((m := _BANK.match(os.path.basename(n))) and m.group(1) == 'term' for n in zf.namelist())


def contents(zf: zipfile.ZipFile) -> Set[str]:
    """What the zip has: 'term', 'kanji', 'freq'."""
    kinds = {m.group(1) for n in zf.namelist() if (m := _BANK.match(os.path.basename(n)))}
    found = kinds & {'term', 'kanji'}
    if 'term_meta' in kinds and any(len(row) > 2 and row[1] == 'freq'
                                    for bank in _banks(zf, 'term_meta') for row in bank):
        found.add('freq')
    return found


def _value(data) -> Tuple[Optional[int], bool]:
    """The number of a frequency, and whether it is about the kana spelling."""
    if isinstance(data, bool):
        return None, False
    if isinstance(data, (int, float)):
        return int(data), False
    if isinstance(data, str):
        number = re.search(r'\d[\d,]*', data)
        return (int(number.group(0).replace(',', '')) if number else None), KANA_MARK in data
    if isinstance(data, dict):
        if 'frequency' in data:
            return _value(data['frequency'])
        value, _ = _value(data.get('value'))
        return value, KANA_MARK in str(data.get('displayValue', ''))
    return None, False


def read_frequencies(zf: zipfile.ZipFile) -> Dict[Tuple[str, str], int]:
    """{(term, reading or ''): rank}. A lower rank is a more common word."""
    ranks: Dict[Tuple[str, str], Tuple[bool, int]] = {}
    is_count = read_index(zf).get('frequencyMode') == 'occurrence-based'
    for bank in _banks(zf, 'term_meta'):
        for row in bank:
            if len(row) < 3 or row[1] != 'freq':
                continue
            term, data = row[0], row[2]
            value, is_kana = _value(data)
            if value is None or value <= 0:
                continue
            reading = (data.get('reading') or '') if isinstance(data, dict) else ''
            key = (term, '' if reading == term else reading)
            # The rank of the kanji spelling is the better one for a word with kanji.
            new = (is_kana and bool(_KANJI.search(term)), -value if is_count else value)
            if key not in ranks or new < ranks[key]:
                ranks[key] = new
    if is_count:
        order = {count: rank for rank, count in enumerate(sorted({v for _, v in ranks.values()}), 1)}
        return {key: order[value] for key, (_, value) in ranks.items()}
    return {key: value for key, (_, value) in ranks.items()}


def read_kanji(zf: zipfile.ZipFile) -> Dict[str, dict]:
    kanji = {}
    for bank in _banks(zf, 'kanji'):
        for row in bank:
            if len(row) < 5 or not row[0]:
                continue
            meanings = [str(m) for m in row[4] if m] if isinstance(row[4], list) else [str(row[4])]
            kanji.setdefault(row[0], {
                'character': row[0], 'readings': str(row[1]).split() + str(row[2]).split(),
                'meanings': [m.replace('&', '&amp;').replace('<', '&lt;') for m in meanings],
                'components': [], 'examples': [], 'imported': True,
            })
    return kanji


def import_banks(zip_path: str, output: str, language: str) -> dict:
    """Converts a zip without terms (only kanji or frequencies) for the library."""
    with zipfile.ZipFile(zip_path) as zf:
        index = read_index(zf)
        kanji, frequencies = read_kanji(zf), read_frequencies(zf)
    if not kanji and not frequencies:
        raise ValueError("The file has no words, kanji or frequencies that meikipop can use.")
    store.write({'kanji_entries': kanji, 'frequencies': frequencies, 'language': language}, output)
    return {'titles': [str(index.get('title') or '')] if index.get('title') else [],
            'revision': str(index.get('revision', '')), 'entries': len(kanji) + len(frequencies),
            'format': 'kanji' if kanji else 'frequency'}
