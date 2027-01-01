import os
import sys
import time

if sys.platform.startswith('linux'):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
import pytest
from PyQt6.QtWidgets import QApplication

from meikipop.config.config import config
from meikipop.dictionary.lookup import DictionaryEntry
from meikipop.gui import audio
from meikipop.tts import kokoro

WORD = DictionaryEntry(0, '日本語', 'にほんご', [], 0, ())


class FakeEngine:
    sample_rate = 24000

    def __init__(self, folder):
        pass

    def synthesize(self, text, *_):
        return np.full(2400, 0.5, dtype=np.float32)


@pytest.fixture
def player(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(audio, 'AUDIO_CACHE_DIR', str(tmp_path / 'cache'))
    monkeypatch.setattr(config, 'audio_source', 'kokoro')
    monkeypatch.setattr(config, 'kokoro_model_dir', str(tmp_path / 'no-model'))
    monkeypatch.setattr(kokoro, 'KokoroEngine', FakeEngine)
    p = audio.WordAudioPlayer()
    monkeypatch.setattr(p, 'speak', lambda *a: False)
    p.problems, p.played = [], []
    p.problem.connect(lambda *a: p.problems.append(a))
    monkeypatch.setattr(p, '_play_file', lambda path, *a: p.played.append(path))
    yield p
    del app  # Qt delivers signals of other threads only while it exists


def install_model(folder):
    folder.mkdir()
    for name in kokoro.MODEL_FILES:
        (folder / name).touch()
    return str(folder)


def wait(condition):
    end = time.monotonic() + 10
    while not condition() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert condition()


def test_sample_reports_a_missing_kokoro_model(player):
    player.play_entry(WORD, 'japanese', report=True)
    (text, needs_kokoro), = player.problems
    assert 'not installed' in text and 'nothing was played' in text and needs_kokoro


def test_a_normal_lookup_does_not_report(player):
    player.play_entry(WORD, 'japanese')
    assert player.problems == []


def test_sample_reports_a_missing_system_voice(player, monkeypatch):
    monkeypatch.setattr(config, 'audio_source', 'tts')
    player.play_entry(WORD, 'japanese', report=True)
    assert 'No Japanese system voice' in player.problems[0][0]


def test_sample_reports_jpod_offline_with_the_settings_of_the_sample(player, monkeypatch):
    def offline(*_):
        raise OSError('offline')
    monkeypatch.setattr(player, '_jpod_file', offline)
    monkeypatch.setattr(config, 'audio_source', 'jpod101')
    player.play_entry(WORD, 'japanese', report=True)
    config.audio_source = 'tts'  # Play Sample puts the saved settings back at once
    wait(lambda: player.problems)
    assert 'could not be reached' in player.problems[0][0] and 'Kokoro voice model' in player.problems[0][0]


def test_sample_uses_a_folder_that_is_not_saved_yet(player, monkeypatch, tmp_path):
    saved = config.kokoro_model_dir
    config.kokoro_model_dir = install_model(tmp_path / 'model')
    player.play_entry(WORD, 'japanese', report=True)
    config.kokoro_model_dir = saved
    wait(lambda: player.played or player.problems)
    assert player.played and not player.problems


def test_card_audio_falls_back_to_the_other_source(player, monkeypatch, tmp_path):
    monkeypatch.setattr(player, '_jpod_file', lambda *_: 'x.mp3')
    assert player.file_maker(WORD, 'japanese')() == ('x.mp3', '')
    path, problem = player.file_maker(WORD, 'chinese')()
    assert path is None and 'not installed' in problem
    monkeypatch.setattr(config, 'kokoro_model_dir', install_model(tmp_path / 'model'))
    path, problem = player.file_maker(WORD, 'japanese')()
    assert path.endswith('.wav') and os.path.getsize(path) > 44 and not problem
