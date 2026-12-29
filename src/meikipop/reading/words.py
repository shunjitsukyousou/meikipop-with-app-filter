# meikipop/reading/words.py
"""The words that the user looks up on many days. The file stays on this computer."""
import datetime
import logging
import os
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass
from typing import List

logger = logging.getLogger(__name__)

MAX_SENTENCE = 300
_ENDS = '。！？!?\n'
_CLOSING = '」』）)】”’"'


def sentence_at(line: str, index: int) -> str:
    """The sentence of `line` with the character at `index`."""
    start = 0
    for i in range(min(index, len(line)) - 1, -1, -1):
        if line[i] in _ENDS:
            start = i + 1
            while start < index and line[start] in _CLOSING + _ENDS:
                start += 1
            break
    end = len(line)
    for i in range(index, len(line)):
        if line[i] in _ENDS:
            end = i + 1
            while end < len(line) and line[end] in _CLOSING + _ENDS:
                end += 1
            break
    return line[start:end].strip()[:MAX_SENTENCE]


@dataclass(frozen=True)
class FrequentWord:
    language: str
    word: str
    reading: str
    days: int
    last_day: str
    sentence: str


class WordStore:
    def __init__(self, file: str):
        self.file = file
        self._lock = threading.Lock()

    def _connect(self):
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        db = sqlite3.connect(self.file, timeout=5)
        db.execute("""CREATE TABLE IF NOT EXISTS words (
            language TEXT NOT NULL, word TEXT NOT NULL, reading TEXT NOT NULL,
            days INTEGER NOT NULL, last_day TEXT NOT NULL, sentence TEXT NOT NULL,
            PRIMARY KEY (language, word, reading))""")
        return db

    def add(self, language: str, word: str, reading: str, sentence: str, day: str = ''):
        """Counts a word one time per day and keeps its newest sentence."""
        day = day or datetime.date.today().isoformat()
        with self._lock, closing(self._connect()) as db, db:
            db.execute("""INSERT INTO words VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT (language, word, reading) DO UPDATE SET
                    days = days + (last_day <> excluded.last_day),
                    last_day = excluded.last_day,
                    sentence = CASE WHEN excluded.sentence = '' THEN sentence ELSE excluded.sentence END""",
                       (language, word, reading or '', day, sentence))

    def all(self, language: str) -> List[FrequentWord]:
        if not os.path.exists(self.file):
            return []
        with self._lock, closing(self._connect()) as db:
            rows = db.execute("SELECT language, word, reading, days, last_day, sentence FROM words "
                              "WHERE language = ? ORDER BY days DESC, last_day DESC, word", (language,))
            return [FrequentWord(*row) for row in rows]

    def remove(self, language: str, word: str, reading: str):
        with self._lock, closing(self._connect()) as db, db:
            db.execute("DELETE FROM words WHERE language = ? AND word = ? AND reading = ?", (language, word, reading))

    def clear(self):
        """Deletes the whole list, for all languages."""
        with self._lock:
            for suffix in ('', '-journal'):
                if os.path.exists(self.file + suffix):
                    os.remove(self.file + suffix)
