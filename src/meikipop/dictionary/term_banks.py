# meikipop/dictionary/term_banks.py
"""
Reads the words of a Yomitan zip and converts their definitions, on several CPU cores for a large one.

This process always converts too. The others are helpers: each is this file, run on its own with low priority.
A helper that is slow to start does less, and the banks of one that fails are converted here, so helpers can
only make an import faster, never break it.
"""
import gc
import json
import logging
import marshal
import os
import re
import struct
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable, Iterator, List, Optional

logger = logging.getLogger(__name__)

HELPER_ARGUMENT = '--import-helper'  # main.py runs the helper when it sees this
MAX_AUTOMATIC_CORES = 4
# Helpers need a moment to start, which small dictionaries do not make up for
MIN_BANKS = 4
MIN_BYTES = 30_000_000
STALLED_AFTER_S = 60

_BANK = re.compile(r'term_bank_\d+\.json')
_SIZE = struct.Struct('<Q')


def automatic_cores() -> int:
    return max(1, min(MAX_AUTOMATIC_CORES, (os.cpu_count() or 1) // 2))


def configured_cores() -> int:
    from meikipop.config.config import config  # not needed in a helper
    if config.import_cores <= 0:
        return automatic_cores()
    return min(config.import_cores, os.cpu_count() or 1)


def _converter(fmt: str, use_ruby: bool) -> Callable[[list], list]:
    if fmt == 'text':
        from meikipop.scripts.import_yomitan_dict_text import extract_glosses
        return extract_glosses
    from meikipop.scripts.import_yomitan_dict_html import StructuredContentConverter
    return StructuredContentConverter(use_ruby=use_ruby).extract_glosses


def _read_bank(zf: zipfile.ZipFile, name: str, convert: Callable[[list], list]) -> list:
    with zf.open(name) as f:
        rows = json.load(f)
    for row in rows:
        if len(row) >= 6:
            row[5] = convert(row[5])  # the converted text is much smaller than the parsed definition
    return rows


def read_rows(zf: zipfile.ZipFile, fmt: str, use_ruby: bool = True, cores: Optional[int] = None) -> Iterator[list]:
    """The rows of every term bank in order, with the definitions converted to a list of texts."""
    convert = _converter(fmt, use_ruby)
    names = sorted(n for n in zf.namelist() if _BANK.match(os.path.basename(n)))
    cores = min(configured_cores() if cores is None else cores, len(names))
    size = sum(zf.getinfo(n).file_size for n in names)
    if cores <= 1 or len(names) < MIN_BANKS or size < MIN_BYTES or not zf.filename:
        for name in names:
            yield from _read_bank(zf, name, convert)
        return
    banks = _Job(zf, names, convert, [os.path.abspath(zf.filename), fmt, '1' if use_ruby else '']).run(cores - 1)
    for i in range(len(banks)):
        rows, banks[i] = banks[i], None
        yield from rows


class _Job:
    def __init__(self, zf, names: List[str], convert, helper_arguments: List[str]):
        self._zf, self._names, self._convert, self._arguments = zf, names, convert, helper_arguments
        self._changed = threading.Condition()
        self._waiting = list(range(len(names)))[::-1]
        self._banks: List[Optional[list]] = [None] * len(names)
        self._processes: List[subprocess.Popen] = []
        self._over = False

    def run(self, helpers: int) -> List[list]:
        for n in range(helpers):
            threading.Thread(target=self._use_helper, daemon=True, name=f"ImportHelper{n}").start()
        try:
            while (i := self._next_here()) is not None:
                rows = _read_bank(self._zf, self._names[i], self._convert)
                self._finish(i, rows)
            return self._banks
        finally:
            with self._changed:
                self._over = True
                processes = list(self._processes)
            for process in processes:
                process.kill()

    def _next_here(self) -> Optional[int]:
        """The next bank for this process. Waits for the helpers at the end, in case one of them fails."""
        with self._changed:
            last_change, missing = time.monotonic(), None
            while True:
                if self._waiting:
                    return self._waiting.pop()
                still_missing = [i for i, rows in enumerate(self._banks) if rows is None]
                if not still_missing:
                    return None
                if still_missing != missing:
                    last_change, missing = time.monotonic(), still_missing
                elif time.monotonic() - last_change > STALLED_AFTER_S:
                    logger.warning("An import helper does not answer, its part is done without it.")
                    return missing[0]
                self._changed.wait(1)

    def _finish(self, i: int, rows: list):
        with self._changed:
            if self._banks[i] is None and not self._over:
                self._banks[i] = rows
            self._changed.notify_all()

    def _use_helper(self):
        i = None
        try:
            process = subprocess.Popen(
                helper_command() + self._arguments, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                env=helper_environment(),
                creationflags=(getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                               | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)))
            with process:
                try:
                    with self._changed:
                        self._processes.append(process)
                    while True:
                        with self._changed:
                            if self._over or not self._waiting:
                                return
                            i = self._waiting.pop()
                        process.stdin.write(json.dumps(self._names[i]).encode('ascii') + b'\n')
                        process.stdin.flush()
                        size = _SIZE.unpack(_read_exactly(process.stdout, _SIZE.size))[0]
                        self._finish(i, marshal.loads(_read_exactly(process.stdout, size)))
                        i = None
                finally:
                    process.kill()
        except Exception as e:
            with self._changed:
                if self._over:
                    return
                if i is not None:
                    self._waiting.append(i)
                self._changed.notify_all()
            logger.warning(f"An import helper stopped, the import goes on without it: {e!r}")


def _read_exactly(stream, size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise EOFError("it ended early")
    return data


def helper_command() -> List[str]:
    if getattr(sys, 'frozen', False):
        return [sys.executable, HELPER_ARGUMENT]
    return [sys.executable, '-m', 'meikipop.dictionary.term_banks']


def helper_environment() -> dict:
    """A helper must run the same meikipop as this process, not another one that is installed."""
    if getattr(sys, 'frozen', False):
        return dict(os.environ)
    source = str(Path(__file__).resolve().parents[2])
    return {**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, [source, os.environ.get('PYTHONPATH')]))}


def helper_main(arguments: List[str]) -> int:
    """Gets names of banks on stdin and answers with the converted rows. Ends together with the app."""
    path, fmt, use_ruby = arguments
    output, sys.stdout = sys.stdout.buffer, sys.stderr  # a stray print must not get between the answers
    if hasattr(os, 'nice'):
        os.nice(10)
    gc.disable()  # see store.gc_paused
    convert = _converter(fmt, bool(use_ruby))
    with zipfile.ZipFile(path) as zf:
        for line in sys.stdin.buffer:
            data = marshal.dumps(_read_bank(zf, json.loads(line), convert))
            output.write(_SIZE.pack(len(data)))
            output.write(data)
            output.flush()
    return 0


if __name__ == '__main__':
    sys.exit(helper_main(sys.argv[1:]))
