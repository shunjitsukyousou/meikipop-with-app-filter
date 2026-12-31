# meikipop/dictionary/store.py
"""
The file format of the dictionaries: one SQLite database for each.

meikipop reads only the words that are looked up, so it starts at once and needs little memory.
Lists are stored as JSON, and the definitions also compressed, because no search looks inside them.
"""
import gc
import json
import os
import sqlite3
import zlib
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Dict, Iterable, List, Optional

FORMAT_VERSION = 1
NO_RANK = 999_999
_MAX_VARIABLES = 500  # in one query

_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE terms (key TEXT PRIMARY KEY, refs TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE entries (id INTEGER PRIMARY KEY, senses BLOB NOT NULL);
CREATE TABLE kanji (character TEXT PRIMARY KEY, data TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE frequencies (term TEXT, reading TEXT, rank INTEGER NOT NULL, PRIMARY KEY (term, reading)) WITHOUT ROWID;
"""


@contextmanager
def gc_paused():
    """For work that makes millions of objects: the garbage collector would look through them again and again."""
    was_on = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_on:
            gc.enable()


def _json(value) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    return text.encode('utf-8', 'replace').decode('utf-8')  # broken characters cannot go into the database


def _valid(text: str) -> bool:
    try:
        text.encode('utf-8')
        return True
    except UnicodeEncodeError:
        return False


def write(payload: dict, path: str) -> int:
    """
    Saves a dictionary with the keys of the old pickle files. Gives its number of entries.
    The file appears only when it is complete, also when the computer turns off in between.
    """
    part = path + '.part'
    if os.path.exists(part):
        os.remove(part)
    entries = payload.get('entries', {})
    terms = {key: refs for key, refs in payload.get('lookup_map', {}).items() if refs and _valid(key)}
    kanji = payload.get('kanji_entries', {})
    frequencies = {key: rank for key, rank in payload.get('frequencies', {}).items() if _valid(key[0] + key[1])}
    try:
        with closing(sqlite3.connect(part)) as db:
            db.executescript("PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF; PRAGMA page_size = 8192;" + _SCHEMA)
            with db:
                db.executemany("INSERT INTO meta VALUES (?, ?)", [
                    ('version', str(FORMAT_VERSION)), ('language', payload.get('language', 'japanese')),
                    ('rules', _json(payload.get('deconjugator_rules', []))),
                    ('has_kanji', '1' if kanji else ''), ('has_frequencies', '1' if frequencies else ''),
                    ('ranks_are_fallback', '1' if payload.get('ranks_are_fallback') else '')])
                # Sorted, because SQLite fills the file faster and smaller in the order of the key
                db.executemany("INSERT INTO terms VALUES (?, ?)", ((k, _json(terms[k])) for k in sorted(terms)))
                db.executemany("INSERT INTO entries VALUES (?, ?)", (
                    (i, zlib.compress(_json(entries[i]).encode('utf-8'), 6)) for i in sorted(entries)))
                db.executemany("INSERT INTO kanji VALUES (?, ?)", ((k, _json(kanji[k])) for k in sorted(kanji)))
                db.executemany("INSERT INTO frequencies VALUES (?, ?, ?)", (
                    (*k, frequencies[k]) for k in sorted(frequencies)))
            for table, expected in (('terms', terms), ('entries', entries), ('kanji', kanji),
                                    ('frequencies', frequencies)):
                count = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                if count != len(expected):
                    raise OSError(f"{table}: {count} of {len(expected)} rows were saved")
        with open(part, 'rb+') as f:
            os.fsync(f.fileno())
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)
    return len(entries) or len(kanji) + len(frequencies)


class DictionaryFile:
    """An open dictionary. One lookup runs at a time (the caller has a lock), but in any thread."""

    def __init__(self, path: str):
        self._db = sqlite3.connect(Path(path).absolute().as_uri() + '?mode=ro', uri=True, check_same_thread=False)
        try:
            meta = dict(self._db.execute("SELECT key, value FROM meta"))
            if int(meta['version']) > FORMAT_VERSION:
                raise ValueError("it was made by a newer version of meikipop")
        except Exception:
            self._db.close()
            raise
        self.rules: List[dict] = json.loads(meta['rules'])
        self.language: str = meta['language']
        # Ranks of a pruned dictionary: only for words that no frequency dictionary has
        self.ranks_are_fallback = bool(meta.get('ranks_are_fallback'))
        self.has_kanji, self.has_frequencies = bool(meta['has_kanji']), bool(meta['has_frequencies'])

    def close(self):
        self._db.close()

    def refs(self, keys: Iterable[str]) -> Dict[str, list]:
        """{surface form: [[written form, reading, frequency, entry id], ...]} for the keys that exist."""
        keys = [key for key in keys if _valid(key)]
        found = {}
        for i in range(0, len(keys), _MAX_VARIABLES):
            some = keys[i:i + _MAX_VARIABLES]
            marks = ','.join('?' * len(some))
            for key, refs in self._db.execute(f"SELECT key, refs FROM terms WHERE key IN ({marks})", some):
                found[key] = json.loads(refs)
        return found

    def senses(self, entry_id: int) -> list:
        row = self._db.execute("SELECT senses FROM entries WHERE id = ?", (entry_id,)).fetchone()
        return json.loads(zlib.decompress(row[0])) if row else []

    def kanji(self, character: str) -> Optional[dict]:
        if not self.has_kanji:
            return None
        row = self._db.execute("SELECT data FROM kanji WHERE character = ?", (character,)).fetchone()
        return json.loads(row[0]) if row else None

    def rank(self, term: str, reading: str) -> Optional[int]:
        if not self.has_frequencies:
            return None
        row = self._db.execute("SELECT rank FROM frequencies WHERE term = ? AND reading = ?",
                               (term, reading)).fetchone()
        return row[0] if row else None

    def all_refs(self):
        """(surface form, refs) of the whole dictionary."""
        for key, refs in self._db.execute("SELECT key, refs FROM terms"):
            yield key, json.loads(refs)

    def all_kanji(self) -> Dict[str, dict]:
        return {character: json.loads(data) for character, data in self._db.execute("SELECT * FROM kanji")}

    def all_ranks(self) -> Dict[tuple, int]:
        return {(term, reading): rank for term, reading, rank in self._db.execute("SELECT * FROM frequencies")}


def _hiragana(text: str) -> str:
    return ''.join(chr(ord(c) - 0x60) if 'ァ' <= c <= 'ヶ' else c for c in text)


def _katakana(text: str) -> str:
    return ''.join(chr(ord(c) + 0x60) if 'ぁ' <= c <= 'ゖ' else c for c in text)


def _is_kana(text: str) -> bool:
    return all('ぁ' <= c <= 'ヿ' for c in text)


def prune(source: str, covering: str, target: str) -> int:
    """
    Saves the dictionary `source` without the entries that `covering` also has: the same word with the
    same reading. Kanji stay, and so do the ranks, because they also sort the words of `covering`.
    Gives the number of entries that are left.
    """
    with closing(DictionaryFile(covering)) as other:
        known, words = set(), set()
        for key, refs in other.all_refs():
            known.add(key)
            for written, reading, _, _ in refs:
                written = written or key
                words.add((written, _hiragana(reading or written)))
                if not _is_kana(key):  # another spelling of the word
                    words.add((key, _hiragana(reading or written)))

    with closing(DictionaryFile(source)) as own:
        terms = dict(own.all_refs())
        ranks = own.all_ranks()
        covered = set()
        for key, refs in terms.items():
            for written, reading, rank, entry_id in refs:
                written = written or key
                if (written, _hiragana(reading or written)) in words:
                    covered.add(entry_id)
                name = (written, '' if not reading or reading == written else reading)
                if rank < NO_RANK and rank < ranks.get(name, NO_RANK):
                    ranks[name] = rank

        def is_known(key):  # a lookup also tries the word in the other kana
            return key in known or _hiragana(key) in known or _katakana(key) in known

        # A spelling that only this dictionary has still finds its entry.
        kept = {key: [ref for ref in refs if ref[3] not in covered or not is_known(key)]
                for key, refs in terms.items()}
        entries = {ref[3]: own.senses(ref[3]) for refs in kept.values() for ref in refs}
        return write({'entries': entries, 'lookup_map': kept, 'kanji_entries': own.all_kanji(), 'frequencies': ranks,
                      'ranks_are_fallback': True, 'deconjugator_rules': own.rules, 'language': own.language}, target)
