import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

from meikipop.utils.version import read_commit

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not shutil.which('git'), reason="needs git")


def git(folder, *arguments):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false',
                    *arguments], cwd=folder, check=True, capture_output=True)


def commit(folder, text):
    (folder / 'file.txt').write_text(text)
    git(folder, 'add', '.')
    git(folder, 'commit', '-m', text)


@pytest.fixture
def folders(tmp_path):
    remote, local = tmp_path / 'remote', tmp_path / 'local'
    remote.mkdir()
    git(remote, 'init')
    commit(remote, 'one')
    git(tmp_path, 'clone', str(remote), str(local))
    return remote, local


@pytest.fixture
def build(folders, monkeypatch):
    spec = importlib.util.spec_from_file_location('build_script', ROOT / 'build.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'ROOT', folders[1])
    return module


def test_gets_new_commits(folders, build):
    remote, local = folders
    assert build.pull() is False
    commit(remote, 'two')
    assert build.pull() is True
    assert (local / 'file.txt').read_text() == 'two'


def test_does_not_build_old_code_when_the_pull_fails(folders, build):
    remote, local = folders
    commit(remote, 'two')
    (local / 'file.txt').write_text('my own change')
    with pytest.raises(SystemExit, match='--no-pull'):
        build.pull()
    assert (local / 'file.txt').read_text() == 'my own change'


def test_commit_of_a_folder(folders, tmp_path):
    local = folders[1]
    clean = read_commit(local)
    assert clean and 'changed' not in clean
    (local / 'file.txt').write_text('edited')
    assert read_commit(local) == f'{clean}, changed'
    assert read_commit(tmp_path) == ''
