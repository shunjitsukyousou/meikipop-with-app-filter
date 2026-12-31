# meikipop/dictionary/library.py
"""
Dictionary library: keeps track of every dictionary meikipop can use.

  * The bundled JMdict+Kanjidic dictionary is a fixed, built-in
    Japanese entry. It can be disabled or re-downloaded, but never removed or
    overwritten by imports.
  * Every imported Yomitan zip is converted into its own database (store.py) inside
    <data_dir>/dictionaries/ and registered in library.json together with its
    language, so dictionaries can be enabled/disabled/removed individually.

Only the dictionaries whose language matches config.language are loaded.

The default dictionary is downloaded or built as a pickle (dictionary.pkl), and older
versions of meikipop kept every dictionary as one. `prepare` converts them.
"""
import gc
import io
import json
import logging
import os
import pickle
import re
import threading
import time
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass, asdict, field
from typing import Callable, List, Optional

from meikipop.config.config import LANGUAGES
from meikipop.dictionary import store
from meikipop.dictionary.yomitan_banks import has_terms, import_banks
from meikipop.utils.paths import paths

logger = logging.getLogger(__name__)

BUILTIN_ID = 'builtin-jmdict'
BUILTIN_TITLE = 'JMdict + Kanjidic (default)'
BUILTIN_URL = "https://github.com/rtr46/meikipop/releases/download/dictionary-latest/dictionary.zip"
LIBRARY_DIR = os.path.join(paths.data_dir, 'dictionaries')
MANIFEST_PATH = os.path.join(LIBRARY_DIR, 'library.json')
# The default dictionary keeps only the entries that this one does not have, while it is enabled.
COVERING_TITLE = re.compile(r'言ノ果テ Words \(English\)')
# Files without a dictionary are deleted after this time. A newer one can be an import that still runs.
ORPHAN_AGE_S = 3600

KANA_RE = re.compile(r'[぀-ヿ]')
LATIN_RE = re.compile(r'[A-Za-zÀ-ɏ]')


@dataclass
class DictInfo:
    id: str
    title: str
    language: str
    file: str  # file name inside LIBRARY_DIR ('' until the built-in dictionary is there)
    enabled: bool = True
    format: str = 'html'  # 'html' | 'text' | 'kanji' | 'frequency' | 'builtin'
    revision: str = ''
    entries: int = 0
    imported_at: float = field(default_factory=time.time)
    pruned_by: str = ''  # built-in only: the id of the dictionary that has the entries that are missing here

    @property
    def is_builtin(self) -> bool:
        return self.id == BUILTIN_ID

    @property
    def path(self) -> str:
        if not self.file:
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
        self._prepare_lock = threading.Lock()
        self._removed: List[str] = []  # files to delete when no lookup uses them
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
            self._removed.append(info.path)
        self.delete_removed()

    # ── files ────────────────────────────────────────────────────────────────
    def delete_removed(self):
        """Deletes the files of removed dictionaries. Windows refuses while a lookup has them open."""
        with self._lock:
            waiting, self._removed = self._removed, []
            for path in waiting:
                try:
                    if os.path.exists(path):
                        os.remove(path)
                except OSError:
                    self._removed.append(path)  # again after the next reload

    def _delete_orphans(self):
        """Files that an earlier run could not delete, or did not finish."""
        with self._lock:
            known = {i.file for i in self._items}
        try:
            for name in os.listdir(LIBRARY_DIR):
                path = os.path.join(LIBRARY_DIR, name)
                if name.endswith(('.db', '.part')) and name not in known \
                        and time.time() - os.path.getmtime(path) > ORPHAN_AGE_S:
                    os.remove(path)
        except OSError:
            pass

    def _outdated(self) -> List[DictInfo]:
        """Dictionaries that are still a pickle."""
        return [i for i in self.all() if not i.is_builtin and i.file.endswith('.pkl') and os.path.exists(i.path)]

    def _needs_default(self, language: str) -> bool:
        builtin = self.get(BUILTIN_ID)
        return (language == builtin.language and builtin.enabled
                and not (builtin.file and os.path.exists(builtin.path)))

    def _pruning(self, language: str) -> tuple:
        """('prune', dictionary) or ('restore', None) when the default dictionary has the wrong entries."""
        builtin = self.get(BUILTIN_ID)
        if language != builtin.language or not builtin.enabled or not builtin.file:
            return None, None
        covering = next((i for i in self.active(language) if COVERING_TITLE.match(i.title)), None)
        if covering and covering.id != builtin.pruned_by:
            return 'prune', covering
        return ('restore', None) if builtin.pruned_by and not covering else (None, None)

    def needs_preparation(self, language: str) -> bool:
        return (os.path.exists(paths.dictionary_path) or bool(self._outdated()) or self._needs_default(language)
                or self._pruning(language)[0] is not None)

    def prepare(self, language: str, on_step: Callable[[str], None] = lambda text: None) -> List[str]:
        """
        Makes every dictionary ready to open: downloads the default one when it is missing, and converts
        pickles. One that fails keeps its file. Gives the problems as texts for the user.
        """
        problems = []
        with self._prepare_lock:
            must_restore = self._pruning(language)[0] == 'restore'
            if (self._needs_default(language) or must_restore) and not os.path.exists(paths.dictionary_path):
                on_step("Downloading the default dictionary…")
                if not self.download_default():
                    problems.append("The default dictionary could not be downloaded. Check your internet connection."
                                    + (" Until then, it only has the words that Kotonohate lacks." if must_restore
                                       else ""))
            if os.path.exists(paths.dictionary_path):
                on_step(f"Converting {BUILTIN_TITLE}…")
                try:
                    self._convert(self.get(BUILTIN_ID), paths.dictionary_path)
                except Exception as e:
                    logger.exception("The default dictionary could not be converted.")
                    problems.append(f"The default dictionary could not be converted: {e}")
                    if isinstance(e, (pickle.UnpicklingError, EOFError, KeyError)):  # damaged: download it again
                        os.replace(paths.dictionary_path, paths.dictionary_path + '.broken')
            for info in self._outdated():
                on_step(f"Converting {info.title}…")
                try:
                    self._convert(info, info.path)
                except Exception as e:
                    logger.exception(f"'{info.title}' could not be converted.")
                    problems.append(f"{info.title} could not be converted: {e}")
            action, covering = self._pruning(language)
            if action == 'prune':
                on_step(f"Removing what {covering.title} also has from the default dictionary…")
                try:
                    self._prune(self.get(BUILTIN_ID), covering)
                except Exception as e:
                    logger.exception("The default dictionary could not be pruned.")
                    problems.append(f"The default dictionary still has the entries of {covering.title}: {e}")
            self._delete_orphans()
        return problems

    def _replace_file(self, info: DictInfo, file_name: str, entries: int, pruned_by: str = '', also_remove=()):
        with self._lock:
            old, info.file, info.entries, info.pruned_by = info.path, file_name, entries, pruned_by
            self.save()
            self._removed += {old, *also_remove}
        self.delete_removed()

    def _prune(self, builtin: DictInfo, covering: DictInfo):
        file_name = f"default-{uuid.uuid4().hex[:6]}.db"
        before = builtin.entries
        entries = store.prune(builtin.path, covering.path, os.path.join(LIBRARY_DIR, file_name))
        self._replace_file(builtin, file_name, entries, pruned_by=covering.id)
        logger.info(f"The default dictionary keeps {entries:,} of {before:,} entries. "
                    f"'{covering.title}' has the others.")

    def _convert(self, info: DictInfo, source: str):
        started = time.perf_counter()
        gc_was_on = gc.isenabled()
        gc.disable()  # it would look through millions of new objects again and again
        try:
            with open(source, 'rb') as f:
                payload = pickle.load(f)
            payload['lookup_map'], payload['entries']  # a KeyError here means that this is no dictionary
            os.makedirs(LIBRARY_DIR, exist_ok=True)
            file_name = f"{'default' if info.is_builtin else info.id}-{uuid.uuid4().hex[:6]}.db"
            entries = store.write(payload, os.path.join(LIBRARY_DIR, file_name))
        finally:
            payload = None
            if gc_was_on:
                gc.enable()
        self._replace_file(info, file_name, entries, also_remove=[source])
        logger.info(f"Converted '{info.title}' in {time.perf_counter() - started:.1f}s.")

    @staticmethod
    def download_default() -> bool:
        """Downloads dictionary.pkl. `prepare` converts it."""
        try:
            with urllib.request.urlopen(BUILTIN_URL) as response:
                data = response.read()
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                zf.extract("dictionary.pkl", path=paths.data_dir)
            logger.info("Default dictionary downloaded.")
            return True
        except Exception as e:
            logger.error(f"Failed to download the default dictionary: {e}")
            return False

    @staticmethod
    def _import(zip_path: str, out_path: str, language: str, fmt: Optional[str], use_ruby: bool) -> dict:
        """Converts the zip. Without a format it has no words, only kanji or frequencies."""
        if fmt is None:
            return import_banks(zip_path, out_path, language)
        if fmt == 'text':
            from meikipop.scripts.import_yomitan_dict_text import import_zips
            return import_zips([zip_path], out_path, language=language)
        from meikipop.scripts.import_yomitan_dict_html import import_zips
        return import_zips([zip_path], out_path, language=language, use_ruby=use_ruby)

    def import_dictionary(self, zip_path: str, language: Optional[str] = None, fmt: str = 'html',
                          use_ruby: bool = True, title: Optional[str] = None) -> DictInfo:
        """
        Convert a Yomitan zip into its own database in the library and register it.
        Never touches the built-in dictionary.
        """
        if language is None or language == 'auto':
            language = detect_language(zip_path)
        if language not in LANGUAGES:
            raise ValueError(f"Unsupported language: {language}")

        dict_id = uuid.uuid4().hex[:12]
        file_name = f"{dict_id}.db"
        out_path = os.path.join(LIBRARY_DIR, file_name)
        os.makedirs(LIBRARY_DIR, exist_ok=True)

        with zipfile.ZipFile(zip_path) as zf:
            is_word_list = has_terms(zf)
        with store.gc_paused():
            summary = self._import(zip_path, out_path, language, fmt if is_word_list else None, use_ruby)
        fmt = fmt if is_word_list else summary['format']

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
