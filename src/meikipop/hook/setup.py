# meikipop/hook/setup.py
"""Gets the LunaHook files: from one pinned LunaTranslator release, or from a LunaTranslator folder."""
import hashlib
import logging
import os
import re
import shutil
import tempfile
import uuid
import zipfile

from meikipop.utils.paths import paths

logger = logging.getLogger(__name__)

# The release that meikipop was tested with. Change the three values together.
VERSION = '12.1.4.12'
DOWNLOAD_URL = f'https://github.com/HIllya51/LunaTranslator/releases/download/v{VERSION}/LunaTranslator_x64.zip'
DOWNLOAD_SHA256 = '3141fd435e6418b040fef09297a170eb9814722550a3bbdacc2927d7a97e83ce'
DOWNLOAD_SIZE = 66977043

# The functions of LunaHost64.dll keep the same parameters in all of version 12.
SUPPORTED_MAJOR_VERSION = 12

REQUIRED_FILES = ('LunaHost64.dll', 'LunaHook32.dll', 'LunaHook64.dll', 'LunaSubprocess32.exe',
                  'LunaSubprocess64.exe')
# Helpers for some engines, and the licenses that must stay with the files.
OPTIONAL_FILES = ('BakinClrHelper.dll', 'LunaTmpFontLoader.dll', 'LICENSE.LunaTranslator',
                  'LICENSE.Artikash.Textractor', 'LICENSE.TsudaKageyu.minhook', 'LICENSE.uchardet.uchardet')
_WANTED = {name.casefold(): name for name in REQUIRED_FILES + OPTIONAL_FILES}

_EXPORTS = (b'Luna_Start', b'Luna_Settings', b'Luna_SettingsEx', b'Luna_ConnectProcess', b'Luna_DetachProcess',
            b'Luna_CheckIfNeedInject', b'Luna_InsertPCHooks')

INSTALL_ROOT = os.path.join(paths.data_dir, 'lunahook')


class SetupError(Exception):
    """The message is for the user."""


class Cancelled(Exception):
    pass


def missing_files(folder: str) -> list:
    return [name for name in REQUIRED_FILES if not os.path.isfile(os.path.join(folder, name))] if folder \
        else list(REQUIRED_FILES)


def is_ready(folder: str) -> bool:
    return bool(folder) and not missing_files(folder)


def file_version(file: str) -> str:
    """The version in the resources of a Windows file, such as '12.1.4.12', or ''."""
    with open(file, 'rb') as f:
        data = f.read()
    at = data.find('FileVersion\0'.encode('utf-16-le'))
    if at < 0:
        return ''
    text = data[at + 24:at + 24 + 80].decode('utf-16-le', 'replace').lstrip('\0')
    found = re.match(r'\d+(\.\d+)*', text)
    return found.group(0) if found else ''


def _check(folder: str) -> str:
    """Gives the version of the files in `folder`, or says why meikipop cannot use them."""
    missing = missing_files(folder)
    if missing:
        raise SetupError("These files are missing: " + ", ".join(missing))
    host = os.path.join(folder, 'LunaHost64.dll')
    version = file_version(host)
    if not version or int(version.split('.')[0]) != SUPPORTED_MAJOR_VERSION:
        raise SetupError(f"This is LunaTranslator {version or '(unknown version)'}. "
                         f"meikipop works with version {SUPPORTED_MAJOR_VERSION}.")
    with open(host, 'rb') as f:
        data = f.read()
    if any(name + b'\0' not in data for name in _EXPORTS):
        raise SetupError(f"LunaTranslator {version} has a different LunaHook, which meikipop cannot use.")
    if file_version(os.path.join(folder, 'LunaHook64.dll')) != version:
        raise SetupError("The LunaHook files are from different versions of LunaTranslator.")
    return version


def _install(staging: str) -> str:
    """Checks the files in `staging` and gives them their final folder."""
    version = _check(staging)
    # A game that is still open keeps LunaHook64.dll locked, so each install gets its own folder.
    folder = os.path.join(INSTALL_ROOT, f"{version}-{uuid.uuid4().hex[:6]}")
    os.rename(staging, folder)
    return folder


def _staging() -> str:
    os.makedirs(INSTALL_ROOT, exist_ok=True)
    return tempfile.mkdtemp(prefix='new-', dir=INSTALL_ROOT)


def download(progress=None, stop=None, get=None) -> str:
    """Downloads the pinned release, checks it, and keeps only the hook files. Gives their folder."""
    if get is None:
        import requests
        get = requests.get
    staging = _staging()
    archive = os.path.join(staging, 'download.zip')
    try:
        digest, done = hashlib.sha256(), 0
        with get(DOWNLOAD_URL, stream=True, timeout=30) as response:
            response.raise_for_status()
            with open(archive, 'wb') as f:
                for chunk in response.iter_content(256 * 1024):
                    if stop is not None and stop.is_set():
                        raise Cancelled()
                    f.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    if done > DOWNLOAD_SIZE:
                        break
                    if progress:
                        progress(done, DOWNLOAD_SIZE)
        if done != DOWNLOAD_SIZE or digest.hexdigest() != DOWNLOAD_SHA256:
            raise SetupError("The download is not the file that meikipop expects (its SHA-256 is different), "
                             "so nothing was installed. Try again later.")
        with zipfile.ZipFile(archive) as zf:
            for item in zf.infolist():
                name = _WANTED.get(item.filename.rsplit('/', 1)[-1].casefold())
                if name and not item.is_dir():
                    with zf.open(item) as source, open(os.path.join(staging, name), 'wb') as target:
                        shutil.copyfileobj(source, target)
        os.remove(archive)
        return _install(staging)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def use_folder(folder: str) -> str:
    """Copies the hook files out of a LunaTranslator folder. Gives the folder of the copy."""
    candidates = [folder, os.path.join(folder, 'files'), os.path.join(folder, 'files', 'LunaHook'),
                  os.path.join(folder, 'LunaHook'), os.path.dirname(os.path.abspath(folder)),
                  os.path.join(folder, 'LICENSES')]
    found = {}
    for candidate in candidates:
        if os.path.isdir(candidate):
            for name in os.listdir(candidate):
                wanted = _WANTED.get(name.casefold())
                if wanted and wanted not in found:
                    found[wanted] = os.path.join(candidate, name)
    missing = [name for name in REQUIRED_FILES if name not in found]
    if len(missing) == len(REQUIRED_FILES):
        raise SetupError("This folder has no LunaHook files. Choose the folder with LunaTranslator.exe in it. "
                         "The source code of LunaTranslator does not have them.")
    if missing:
        raise SetupError("These files are missing: " + ", ".join(missing)
                         + "\nAn antivirus program may have removed them.")
    staging = _staging()
    try:
        for name, source in found.items():
            shutil.copyfile(source, os.path.join(staging, name))
        return _install(staging)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def remove_old(current: str):
    """Deletes earlier installs. One that an open game still uses goes the next time."""
    try:
        names = os.listdir(INSTALL_ROOT)
    except OSError:
        return
    for name in names:
        folder = os.path.join(INSTALL_ROOT, name)
        if os.path.isdir(folder) and os.path.normcase(folder) != os.path.normcase(current or ''):
            shutil.rmtree(folder, ignore_errors=True)
