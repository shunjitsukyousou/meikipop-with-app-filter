# meikipop/dictionary/recommended.py
"""The dictionaries that meikipop offers to download."""
import hashlib
import logging
import os
import re
import tempfile
import zipfile
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

import requests

from meikipop.dictionary.yomitan_banks import contents, read_index

logger = logging.getLogger(__name__)

MAX_DOWNLOAD = 400 * 1024 * 1024
MAX_UNPACKED = 3 * 1024 ** 3


@dataclass(frozen=True)
class Recommended:
    name: str
    description: str
    language: str
    kind: str  # 'term' | 'kanji' | 'freq': the file must have it
    title: str  # pattern of the title in the file, with any date
    page: str
    license: str
    megabytes: int
    repository: str = ''  # GitHub: the newest release has `file`
    file: str = ''
    url: str = ''

    @property
    def download_url(self) -> str:
        return self.url or f'https://github.com/{self.repository}/releases/latest/download/{self.file}'

    def matches(self, title: str) -> bool:
        return re.fullmatch(self.title, title or '') is not None


RECOMMENDED = (
    Recommended("言ノ果テ (Kotonohate) Words", "One short explanation in English for each word, name and saying",
                'japanese', 'term', r'言ノ果テ Words \(English\).*', 'https://github.com/friedrich-de/kotonohate',
                'CC BY-NC-SA 4.0', 48, 'friedrich-de/kotonohate', 'terms-en.zip'),
    Recommended("言ノ果テ (Kotonohate) Kanji", "One short explanation in English for each kanji",
                'japanese', 'kanji', r'言ノ果テ Kanji \(English\).*', 'https://github.com/friedrich-de/kotonohate',
                'CC BY-NC-SA 4.0', 2, 'friedrich-de/kotonohate', 'kanji-en.zip'),
    Recommended("Bee's Ultimate Grammar Dictionary", "Grammar points from many sources",
                'japanese', 'term', r"Bee's Ultimate Grammar Dictionary.*",
                'https://github.com/bee-san/bees-ultimate-grammar-dictionary', 'see its page', 35,
                'bee-san/bees-ultimate-grammar-dictionary', 'bees-ultimate-grammar-dictionary.zip'),
    Recommended("Jiten Frequency Dictionary", "How common a word is in Japanese media. It also sorts the results",
                'japanese', 'freq', r'Jiten( \[.*\])?', 'https://jiten.moe/frequency-dictionaries',
                'CC BY-SA 4.0', 10,
                url='https://api.jiten.moe/api/frequency-list/download?downloadType=yomitan'),
    Recommended("CC-CEDICT", "Chinese to English, with pinyin",
                'chinese', 'term', r'CC-CEDICT( \[.*\])?', 'https://github.com/MarvNC/cc-cedict-yomitan',
                'CC BY-SA 4.0', 8, 'MarvNC/cc-cedict-yomitan', 'CC-CEDICT.zip'),
)


class Cancelled(Exception):
    pass


@dataclass
class Result:
    item: Recommended
    status: str  # 'installed' | 'skipped' | 'failed'
    detail: str = ''


def is_installed(item: Recommended, library) -> bool:
    return any(item.matches(info.title) for info in library.for_language(item.language))


def _newest_file(item: Recommended) -> Tuple[str, Optional[str]]:
    """
    The address of the file and its SHA-256, or None when GitHub cannot tell it. Both come from one
    release, because a new release can come out between two requests.
    """
    if not item.repository:
        return item.download_url, None
    try:
        response = requests.get(f'https://api.github.com/repos/{item.repository}/releases/latest', timeout=15)
        response.raise_for_status()
        for asset in response.json().get('assets', []):
            if asset.get('name') == item.file and str(asset.get('digest') or '').startswith('sha256:'):
                return asset['browser_download_url'], asset['digest'][len('sha256:'):]
    except (requests.RequestException, ValueError, KeyError) as e:
        logger.warning(f"No SHA-256 for {item.name}: {e}")
    return item.download_url, None


def check(item: Recommended, path: str, sha256: Optional[str] = None):
    """Raises ValueError with the reason when the file is not the dictionary that it should be."""
    if sha256:
        digest = hashlib.sha256()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                digest.update(chunk)
        if digest.hexdigest() != sha256:
            raise ValueError("the download is damaged (its SHA-256 is different)")
    try:
        with zipfile.ZipFile(path) as zf:
            if sum(i.file_size for i in zf.infolist()) > MAX_UNPACKED:
                raise ValueError("the file is too large")
            broken = zf.testzip()
            if broken:
                raise ValueError(f"the zip is damaged ({broken})")
            if 'index.json' not in zf.namelist():
                raise ValueError("this is not a Yomitan dictionary")
            index = read_index(zf)
            if (index.get('format') or index.get('version')) != 3:
                raise ValueError("its Yomitan format is not supported")
            if not item.matches(str(index.get('title', ''))):
                raise ValueError(f"it is another dictionary (“{index.get('title')}”)")
            if item.kind not in contents(zf):
                raise ValueError("the dictionary is empty")
    except zipfile.BadZipFile:
        raise ValueError("the server did not send a dictionary (not a zip file)") from None


def _download(url: str, path: str, progress: Callable[[int, int], None], stop):
    done = 0
    with requests.get(url, stream=True, timeout=30) as response:
        response.raise_for_status()
        total = int(response.headers.get('Content-Length') or 0)
        with open(path, 'wb') as f:
            for chunk in response.iter_content(256 * 1024):
                if stop.is_set():
                    raise Cancelled()
                f.write(chunk)
                done += len(chunk)
                if done > MAX_DOWNLOAD:
                    raise ValueError("the file is too large")
                progress(done, total)


def install(items: List[Recommended], library, stop, on_step: Callable[[str, int, int], None]) -> List[Result]:
    """
    Downloads, checks and imports each dictionary. One that fails does not stop the others.
    `on_step(text, done, total)` reports the progress. A total of 0 means unknown.
    """
    results = []
    with tempfile.TemporaryDirectory(prefix='meikipop-') as folder:
        for number, item in enumerate(items, 1):
            if stop.is_set():
                break
            if is_installed(item, library):
                results.append(Result(item, 'skipped', "already installed"))
                continue
            label = f"{item.name} ({number}/{len(items)})"
            path = os.path.join(folder, f'{number}.zip')
            try:
                on_step(f"Downloading {label}…", 0, 0)
                url, sha256 = _newest_file(item)
                _download(url, path, lambda done, total: on_step(f"Downloading {label}…", done, total), stop)
                on_step(f"Checking {label}…", 0, 0)
                check(item, path, sha256)
                on_step(f"Importing {label}…\nLarge dictionaries can take some minutes.", 0, 0)
                info = library.import_dictionary(path, language=item.language, fmt='html')
                results.append(Result(item, 'installed', f"{info.entries:,} entries"))
            except Cancelled:
                break
            except requests.RequestException as e:
                logger.warning(f"{item.name}: {e}")
                status = getattr(e.response, 'status_code', None)
                results.append(Result(item, 'failed', f"the server answered with error {status}" if status
                                      else "the download failed. Check your internet connection"))
            except Exception as e:
                logger.exception(f"Could not install {item.name}")
                results.append(Result(item, 'failed', str(e) or type(e).__name__))
            finally:
                if os.path.exists(path):
                    os.remove(path)
    return results
