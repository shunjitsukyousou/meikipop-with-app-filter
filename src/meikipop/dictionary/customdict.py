# customdict.py
"""The enabled dictionaries of one language, searched as one."""
import logging
import sqlite3
from functools import lru_cache
from typing import Dict, Iterable, List, Optional

from meikipop.dictionary.store import NO_RANK, DictionaryFile

logger = logging.getLogger(__name__)

DEFAULT_FREQ = NO_RANK

# MapEntry field indices: (written_form, reading, freq, entry_id)
WRITTEN_FORM_INDEX = 0
READING_INDEX = 1
FREQUENCY_INDEX = 2
ENTRY_ID_INDEX = 3

# Entry IDs of the n-th dictionary are shifted by n * ID_STRIDE
ID_STRIDE = 10 ** 12


class Dictionary:
    def __init__(self):
        # In the order of the list: an earlier dictionary wins ties
        self._files: List[DictionaryFile] = []
        self.deconjugator_rules: List[dict] = []
        self.senses = lru_cache(maxsize=2000)(self._read_senses)

    def open(self, path: str) -> bool:
        """Adds a dictionary after the others."""
        try:
            file = DictionaryFile(path)
        except (sqlite3.Error, OSError, ValueError, KeyError) as e:
            logger.error(f"Failed to open dictionary '{path}': {e}")
            return False
        self._files.append(file)
        self.deconjugator_rules = self.deconjugator_rules or file.rules
        return True

    def close(self):
        """Lets go of the files. On Windows, an open file cannot be deleted."""
        for file in self._files:
            file.close()
        self._files = []

    def find(self, keys: Iterable[str]) -> Dict[str, list]:
        """{surface form: [map entry, ...]} of all dictionaries, for the keys that exist."""
        keys = list(keys)
        found: Dict[str, list] = {}
        for n, file in enumerate(self._files):
            for key, refs in file.refs(keys).items():
                found.setdefault(key, []).extend(
                    (written, reading, freq, entry_id + n * ID_STRIDE) for written, reading, freq, entry_id in refs)
        return found

    def _read_senses(self, entry_id: int) -> list:
        """The senses of an entry. The list is shared, so callers must not change it."""
        n, own_id = divmod(entry_id, ID_STRIDE)
        return self._files[n].senses(own_id)

    def kanji(self, character: str) -> Optional[dict]:
        """An imported kanji dictionary replaces the meanings of the built-in one, but not its extras."""
        result = None
        for new in filter(None, (file.kanji(character) for file in self._files)):
            if result is None:
                result = new
            elif bool(result.get('imported')) != bool(new.get('imported')):
                imported, builtin = (result, new) if result.get('imported') else (new, result)
                result = {**imported, **{key: imported.get(key) or builtin.get(key, [])
                                         for key in ('readings', 'components', 'examples')}}
        return result

    def frequency(self, term: str, reading: str, default: int) -> int:
        """The rank of a word in the first frequency dictionary that has it, or `default`, its own rank."""
        reading = '' if reading == term else reading or ''
        for is_fallback in (False, True):
            for key in ((reading, '') if reading else ('',)):
                for file in self._files:
                    if file.ranks_are_fallback == is_fallback:
                        rank = file.rank(term, key)
                        if rank is not None:
                            return rank
            if default < DEFAULT_FREQ:
                break
        return default
