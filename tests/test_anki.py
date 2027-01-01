import base64
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock

if sys.platform.startswith('linux'):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PyQt6.QtWidgets import QApplication

from meikipop.anki.cards import NoteSettings, build_note, guess_fields
from meikipop.anki.connect import AnkiConnect, AnkiError
from meikipop.anki.maker import CardMaker
from meikipop.config.config import config
from meikipop.dictionary.lookup import DictionaryEntry
from meikipop.gui.anki_tab import AnkiTab

LAPIS = ['Expression', 'ExpressionFurigana', 'ExpressionReading', 'ExpressionAudio', 'SelectionText',
         'MainDefinition', 'DefinitionPicture', 'Sentence', 'SentenceFurigana', 'SentenceAudio', 'Picture',
         'Glossary', 'IsWordAndSentenceCard', 'IsAudioCard', 'PitchPosition', 'Frequency', 'FreqSort']


def entry(word='食べる', reading='たべる'):
    return DictionaryEntry(1, word, reading, [{'glosses': ['to eat', 'to live on'], 'pos': []},
                                              {'glosses': ['to dine'], 'pos': []}], 500, ())


class FakeAnki(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        params, error, result = request['params'], None, None
        if request['action'] == 'deckNames':
            result = ['Mining', '100% Kanji']
        elif request['action'] == 'modelNames':
            result = ['Lapis', 'Basic']
        elif request['action'] == 'multi':
            result = [{'Lapis': LAPIS, 'Basic': ['Front', 'Back']}[a['params']['modelName']]
                      for a in params['actions']]
        elif request['action'] == 'addNote':
            word = params['note']['fields']['Expression']
            if any(n['fields']['Expression'] == word for n in self.server.notes):
                error = 'cannot create note because it is a duplicate'
            else:
                self.server.notes.append(params['note'])
                result = 1
        body = json.dumps({'result': result, 'error': error}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


@pytest.fixture
def anki(monkeypatch):
    server = HTTPServer(('127.0.0.1', 0), FakeAnki)
    server.notes = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, 'anki_url', f'http://127.0.0.1:{server.server_port}')
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def wait(app, condition):
    end = time.monotonic() + 10
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert condition()


def test_guesses_the_fields_of_common_note_types():
    fields = {name: source for name, source in guess_fields(LAPIS).items() if source}
    assert fields == {'Expression': 'word', 'ExpressionFurigana': 'furigana', 'ExpressionReading': 'reading',
                      'ExpressionAudio': 'audio', 'MainDefinition': 'definition', 'Sentence': 'sentence',
                      'Frequency': 'frequency'}
    assert guess_fields(['Front', 'Back']) == {'Front': 'word', 'Back': 'definition'}
    assert guess_fields(['Foo', 'Bar'])['Foo'] == 'word'


def test_settings_survive_config_ini(monkeypatch):
    settings = NoteSettings('100% 漢字', 'Lapis', {'a%b': 'word'})
    monkeypatch.setattr(config, 'anki_note_japanese', settings.dump())
    config.save()
    config._load()
    assert NoteSettings.load(config.anki_note_japanese) == settings
    assert NoteSettings.load('broken') == NoteSettings()


def test_note_has_word_sentence_and_audio(tmp_path):
    audio = tmp_path / 'kokoro_x.wav'
    audio.write_bytes(b'RIFF')
    note = build_note(NoteSettings('D', 'Lapis', guess_fields(LAPIS)), entry(), 'a < b 食べた', str(audio))
    assert note['fields']['Expression'] == '食べる'
    assert note['fields']['Sentence'] == 'a &lt; b 食べた'
    assert note['fields']['MainDefinition'] == '<ol><li>to eat; to live on</li><li>to dine</li></ol>'
    assert base64.b64decode(note['audio'][0]['data']) == b'RIFF'
    assert note['audio'][0]['fields'] == ['ExpressionAudio']


def test_makes_a_card_once_and_says_when_audio_is_missing(app, anki, monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'language', 'japanese')
    monkeypatch.setattr(config, 'anki_note_japanese', NoteSettings('D', 'Lapis', guess_fields(LAPIS)).dump())
    wav = tmp_path / 'a.wav'
    wav.write_bytes(b'RIFF')
    audio, messages = MagicMock(), []
    maker = CardMaker(audio)
    maker.message.connect(lambda text, warning: messages.append((text, warning)))
    audio.file_maker.return_value = lambda: (str(wav), '')
    maker.add(entry(), 'line')
    wait(app, lambda: len(messages) == 1)
    maker.add(entry(), 'line')
    wait(app, lambda: len(messages) == 2)
    audio.file_maker.return_value = lambda: (None, 'No model.')
    maker.add(entry('犬', 'いぬ'), 'line')
    wait(app, lambda: len(messages) == 3)
    assert messages == [('Added 食べる to D.', False), ('食べる is already in Anki.', False),
                        ('Added 犬 to D, but without audio. No model.', True)]
    assert [('audio' in note) for note in anki.notes] == [True, False]


def test_says_when_anki_is_closed_or_nothing_is_set_up(app, monkeypatch):
    with pytest.raises(AnkiError, match="doesn't answer"):
        AnkiConnect('http://127.0.0.1:1').decks()
    with pytest.raises(AnkiError, match="on this computer"):
        AnkiConnect('http://example.com').decks()
    monkeypatch.setattr(config, 'anki_note_japanese', '')
    monkeypatch.setattr(config, 'language', 'japanese')
    messages = []
    maker = CardMaker(MagicMock())
    maker.message.connect(lambda *m: messages.append(m))
    maker.add(None, '')  # the keys were typed without a popup
    assert messages == []
    maker.add(entry(), '')
    assert 'Choose a deck' in messages[0][0]


def test_settings_tab_keeps_each_language_apart(app, anki, monkeypatch):
    monkeypatch.setattr(config, 'anki_note_japanese', '')
    monkeypatch.setattr(config, 'anki_note_chinese', NoteSettings('Gone', 'Old', {'X': 'word'}).dump())
    tab = AnkiTab('japanese', [])
    tab.show()
    wait(app, lambda: tab.status.text().startswith('✓'))
    tab.deck_combo.setCurrentIndex(tab.deck_combo.findData('100% Kanji'))
    tab.type_combo.setCurrentIndex(tab.type_combo.findData('Basic'))
    assert not tab.hint.isHidden() and 'Audio' in tab.hint.text()
    tab.type_combo.setCurrentIndex(tab.type_combo.findData('Lapis'))
    assert tab.hint.isHidden()
    tab.set_language('chinese')
    assert tab.deck_combo.currentData() == 'Gone'
    tab.save()
    assert NoteSettings.load(config.anki_note_japanese) == NoteSettings('100% Kanji', 'Lapis', guess_fields(LAPIS))
    assert NoteSettings.load(config.anki_note_chinese) == NoteSettings('Gone', 'Old', {'X': 'word'})
    tab.close()


def test_hotkey_takes_the_word_only_while_the_popup_shows_it(app, monkeypatch):
    popup_module = pytest.importorskip('meikipop.gui.popup', exc_type=ImportError)
    from meikipop.ocr.hit import Hit
    now = [100.0]
    monkeypatch.setattr(popup_module.time, 'monotonic', lambda: now[0])
    monkeypatch.setattr(config, 'audio_mode', 'off')
    monkeypatch.setattr(config, 'copy_lookup_to_clipboard', False)
    keys = MagicMock()
    keys.is_virtual_hotkey_down.return_value = True
    popup = popup_module.Popup(MagicMock(), keys)
    popup.timer.stop()
    assert popup.last_word() == (None, '')
    popup.set_latest_data([entry()], '食べる', Hit('私は食べる', 2))
    popup.process_latest_data_loop()
    assert popup.last_word() == (entry(), '私は食べる')
    keys.is_virtual_hotkey_down.return_value = False
    now[0] += 1
    popup.process_latest_data_loop()
    assert popup.last_word() == (None, '')
