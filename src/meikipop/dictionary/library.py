# meikipop/dictionary/library.py
"""
Dictionary library: keeps track of every dictionary meikipop can use.

  * The bundled JMdict+Kanjidic dictionary (dictionary.pkl) is a fixed, built-in
    Japanese entry. It can be disabled or re-downloaded, but never removed or
    overwritten by imports.
  * Every imported Yomitan zip is converted into its own pickle inside
    <data_dir>/dictionaries/ and registered in library.json together with its
    language, so dictionaries can be enabled/disabled/removed individually.

Only the dictionaries whose language matches config.language are loaded.
"""
import json
import logging
import os
import re
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, asdict, field
from typing import List, Optional

from meikipop.config.config import LANGUAGES
from meikipop.utils.paths import paths

logger = logging.getLogger(__name__)

BUILTIN_ID = 'builtin-jmdict'
BUILTIN_TITLE = 'JMdict + Kanjidic (default)'
LIBRARY_DIR = os.path.join(paths.data_dir, 'dictionaries')
MANIFEST_PATH = os.path.join(LIBRARY_DIR, 'library.json')

KANA_RE = re.compile(r'[぀-ヿ]')
LATIN_RE = re.compile(r'[A-Za-zÀ-ɏ]')


@dataclass
class DictInfo:
    id: str
    title: str
    language: str
    file: str  # file name inside LIBRARY_DIR (ignored for the built-in dictionary)
    enabled: bool = True
    format: str = 'html'  # 'html' | 'text' | 'builtin'
    revision: str = ''
    entries: int = 0
    imported_at: float = field(default_factory=time.time)

    @property
    def is_builtin(self) -> bool:
        return self.id == BUILTIN_ID

    @property
    def path(self) -> str:
        if self.is_builtin:
            return paths.dictionary_path
        return os.path.join(LIBRARY_DIR, self.file)


def _language_from_code(code: str) -> Optional[str]:
    code = (code or '').lower()
    if code.startswith('ja') or code == 'jpn':
        return 'japanese'
    if code.startswith('zh') or code in ('cmn', 'chi', 'zho'):
        return 'chinese'
    return None


def detect_language(zip_path: str) -> str:
    """Best-effort guess of a Yomitan zip's language ('japanese' or 'chinese')."""
    try:
        with zipfile.ZipFile(zip_path, 'r') as zf:
            names = zf.namelist()
            if 'index.json' in names:
                with zf.open('index.json') as f:
                    idx = json.load(f)
                lang = _language_from_code(idx.get('sourceLanguage', ''))
                if lang:
                    return lang

            # Heuristic: look at the first term bank. Japanese headwords/readings
            # contain kana; Chinese readings are pinyin (latin letters).
            bank = next((n for n in sorted(names) if re.match(r'term_bank_\d+\.json', os.path.basename(n))), None)
            if bank:
                with zf.open(bank) as f:
                    rows = json.load(f)
                kana = latin = 0
                for row in rows[:2000]:
                    if len(row) < 2:
                        continue
                    term, reading = str(row[0]), str(row[1])
                    if KANA_RE.search(term) or KANA_RE.search(reading):
                        kana += 1
                    elif LATIN_RE.search(reading):
                        latin += 1
                if latin > kana:
                    return 'chinese'
    except Exception as e:
        logger.warning(f"Could not detect language of '{zip_path}': {e}")
    return 'japanese'


def read_zip_title(zip_path: str) -> str:
    try:
        with zipfile.ZipFile(zip_path, 'r') as zf:
            if 'index.json' in zf.namelist():
                with zf.open('index.json') as f:
                    title = json.load(f).get('title')
                if title:
                    return str(title)
    except Exception:
        pass
    return os.path.splitext(os.path.basename(zip_path))[0]


class DictionaryLibrary:
    def __init__(self):
        self._lock = threading.RLock()
        self._items: List[DictInfo] = []
        self.load()

    # ── persistence ──────────────────────────────────────────────────────────
    def load(self):
        with self._lock:
            items = []
            if os.path.exists(MANIFEST_PATH):
                try:
                    with open(MANIFEST_PATH, 'r', encoding='utf-8') as f:
                        raw = json.load(f)
                    known = set(DictInfo.__dataclass_fields__)
                    for d in raw.get('dictionaries', []):
                        items.append(DictInfo(**{k: v for k, v in d.items() if k in known}))
                except Exception as e:
                    logger.error(f"Failed to read dictionary library '{MANIFEST_PATH}': {e}")

            if not any(i.is_builtin for i in items):
                items.insert(0, DictInfo(id=BUILTIN_ID, title=BUILTIN_TITLE, language='japanese',
                                         file='', format='builtin'))
            for i in items:
                if i.is_builtin:  # keep the built-in entry consistent across versions
                    i.title, i.language, i.format = BUILTIN_TITLE, 'japanese', 'builtin'
            self._items = items

    def save(self):
        with self._lock:
            os.makedirs(LIBRARY_DIR, exist_ok=True)
            tmp = MANIFEST_PATH + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump({'version': 1, 'dictionaries': [asdict(i) for i in self._items]},
                          f, ensure_ascii=False, indent=2)
            os.replace(tmp, MANIFEST_PATH)

    # ── queries ──────────────────────────────────────────────────────────────
    def all(self) -> List[DictInfo]:
        with self._lock:
            return list(self._items)

    def for_language(self, language: str) -> List[DictInfo]:
        return [i for i in self.all() if i.language == language]

    def active(self, language: str) -> List[DictInfo]:
        return [i for i in self.for_language(language) if i.enabled]

    def get(self, dict_id: str) -> Optional[DictInfo]:
        return next((i for i in self.all() if i.id == dict_id), None)

    # ── mutations ────────────────────────────────────────────────────────────
    def set_enabled(self, dict_id: str, enabled: bool):
        with self._lock:
            info = self.get(dict_id)
            if info and info.enabled != enabled:
                info.enabled = enabled
                self.save()

    def move(self, dict_id: str, delta: int):
        """Change a dictionary's position (earlier = wins ties when results are sorted)."""
        with self._lock:
            idx = next((n for n, i in enumerate(self._items) if i.id == dict_id), None)
            if idx is None:
                return
            same_lang = [n for n, i in enumerate(self._items) if i.language == self._items[idx].language]
            pos = same_lang.index(idx)
            new_pos = pos + delta
            if 0 <= new_pos < len(same_lang):
                other = same_lang[new_pos]
                self._items[idx], self._items[other] = self._items[other], self._items[idx]
                self.save()

    def remove(self, dict_id: str):
        with self._lock:
            info = self.get(dict_id)
            if not info:
                return
            if info.is_builtin:
                raise ValueError("The built-in dictionary cannot be removed (disable it instead).")
            self._items = [i for i in self._items if i.id != dict_id]
            self.save()
        try:
            if os.path.exists(info.path):
                os.remove(info.path)
        except OSError as e:
            logger.warning(f"Could not delete dictionary file '{info.path}': {e}")

    def import_dictionary(self, zip_path: str, language: Optional[str] = None, fmt: str = 'html',
                          use_ruby: bool = True, title: Optional[str] = None) -> DictInfo:
        """
        Convert a Yomitan zip into its own pickle in the library and register it.
        Never touches the built-in dictionary.
        """
        if language is None or language == 'auto':
            language = detect_language(zip_path)
        if language not in LANGUAGES:
            raise ValueError(f"Unsupported language: {language}")

        dict_id = uuid.uuid4().hex[:12]
        file_name = f"{dict_id}.pkl"
        out_path = os.path.join(LIBRARY_DIR, file_name)
        os.makedirs(LIBRARY_DIR, exist_ok=True)

        if fmt == 'text':
            from meikipop.scripts.import_yomitan_dict_text import import_zips
            summary = import_zips([zip_path], out_path, language=language)
        else:
            from meikipop.scripts.import_yomitan_dict_html import import_zips
            summary = import_zips([zip_path], out_path, language=language, use_ruby=use_ruby)

        info = DictInfo(
            id=dict_id,
            title=title or (summary['titles'][0] if summary.get('titles') else read_zip_title(zip_path)),
            language=language,
            file=file_name,
            enabled=True,
            format=fmt,
            revision=summary.get('revision', ''),
            entries=summary.get('entries', 0),
        )
        with self._lock:
            self._items.append(info)
            self.save()
        logger.info(f"Imported dictionary '{info.title}' ({language}, {info.entries} entries).")
        return info


library = DictionaryLibrary()
