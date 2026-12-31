import json
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

from meikipop.config.config import config
from meikipop.dictionary import term_banks

BANKS = 12


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(term_banks, 'MIN_BYTES', 0)
    path = tmp_path / 'words ä 言.zip'
    with zipfile.ZipFile(path, 'w') as zf:
        for bank in range(1, BANKS + 1):
            zf.writestr(f'term_bank_{bank}.json', json.dumps([
                [f'語{bank}-{n}', 'ご', '', '', 0, [{'type': 'structured-content', 'content': [
                    {'tag': 'span', 'style': {'color': 'red'}, 'content': f'<{n}>'}]}], bank * 1000 + n, '']
                for n in range(50)] + [['short']]))
    return path


def rows(path, cores, fmt='html'):
    with zipfile.ZipFile(path) as zf:
        return list(term_banks.read_rows(zf, fmt, cores=cores))


@pytest.fixture
def helper_banks(monkeypatch):
    """Counts the banks that helpers read. This process waits for the first of them."""
    count, finish, next_here = [], term_banks._Job._finish, term_banks._Job._next_here
    first = threading.Event()

    def counting(job, i, result):
        if threading.current_thread().name.startswith('ImportHelper'):
            count.append(i)
            first.set()
        finish(job, i, result)

    monkeypatch.setattr(term_banks._Job, '_finish', counting)
    monkeypatch.setattr(term_banks._Job, '_next_here', lambda job: next_here(job) if first.wait(20) else pytest.fail('no helper'))
    return count


@pytest.mark.parametrize('fmt', ['html', 'text'])
def test_several_cores_give_the_same_rows(source, helper_banks, fmt):
    expected = rows(source, 1, fmt)
    assert not helper_banks and len(expected) == BANKS * 51
    assert rows(source, 3, fmt) == expected
    assert helper_banks


def test_packaged_app_starts_a_helper(source, helper_banks, monkeypatch):
    main = str(Path(term_banks.__file__).parents[1] / 'main.py')
    monkeypatch.setattr(term_banks, 'helper_command', lambda: [sys.executable, main, term_banks.HELPER_ARGUMENT])
    assert rows(source, 2) == rows(source, 1)
    assert helper_banks


@pytest.fixture
def helper_goes_first(monkeypatch):
    """This process waits until a helper has a bank, so that the bank is lost when the helper fails."""
    next_here, seen = term_banks._Job._next_here, []

    def wait(job):
        end = time.monotonic() + 10
        while not seen and time.monotonic() < end:
            if len(job._waiting) < BANKS:
                seen.append(True)
            time.sleep(0.01)
        assert seen, "no helper took a bank"
        return next_here(job)

    monkeypatch.setattr(term_banks._Job, '_next_here', wait)


def test_helper_that_does_not_start(source, monkeypatch):
    expected = rows(source, 1)
    monkeypatch.setattr(term_banks, 'helper_command', lambda: ['/does/not/exist'])
    assert rows(source, 4) == expected


@pytest.mark.parametrize('command', [
    [sys.executable, '-c', 'raise SystemExit(1)'],
    [sys.executable, '-c', 'import sys; sys.stdin.readline(); sys.stdout.write("x" * 5)'],
])
def test_broken_helpers_do_not_matter(source, helper_goes_first, monkeypatch, command):
    expected = rows(source, 1)
    monkeypatch.setattr(term_banks, 'helper_command', lambda: command)
    assert rows(source, 4) == expected


def test_helper_that_hangs(source, helper_goes_first, monkeypatch):
    expected = rows(source, 1)
    monkeypatch.setattr(term_banks, 'STALLED_AFTER_S', 0.5)
    monkeypatch.setattr(term_banks, 'helper_command',
                        lambda: [sys.executable, '-c', 'import time; time.sleep(60)'])
    assert rows(source, 2) == expected


def test_small_dictionaries_use_one_core(source, monkeypatch):
    monkeypatch.setattr(term_banks, 'MIN_BYTES', 10 ** 9)
    monkeypatch.setattr(term_banks, '_Job', None)
    assert len(rows(source, 4)) == BANKS * 51


def test_cores(monkeypatch):
    monkeypatch.setattr(term_banks.os, 'cpu_count', lambda: 6)
    for setting, cores in ((0, 3), (1, 1), (5, 5), (64, 6)):
        monkeypatch.setattr(config, 'import_cores', setting)
        assert term_banks.configured_cores() == cores
    monkeypatch.setattr(term_banks.os, 'cpu_count', lambda: 32)
    assert term_banks.automatic_cores() == 4
