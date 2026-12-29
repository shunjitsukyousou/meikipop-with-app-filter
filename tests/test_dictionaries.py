import json
import os
import pickle
import threading
import time
import zipfile
from types import SimpleNamespace

import pytest
import requests

from meikipop.dictionary import library as library_module
from meikipop.dictionary import recommended, store
from meikipop.dictionary.customdict import Dictionary
from meikipop.dictionary.library import BUILTIN_ID, DictionaryLibrary
from meikipop.dictionary.lookup import Lookup
from meikipop.dictionary.recommended import RECOMMENDED, check, install
from meikipop.dictionary.yomitan_banks import import_banks

WORDS, KANJI, GRAMMAR, JITEN, CEDICT = RECOMMENDED


def make_zip(path, title, **banks):
    with zipfile.ZipFile(path, 'w') as zf:
        zf.writestr('index.json', json.dumps({'title': title, 'format': 3, 'revision': '1'}))
        for name, rows in banks.items():
            zf.writestr(f'{name}_bank_1.json', json.dumps(rows))
    return str(path)


def ranks(term, reading, *values):
    return [[term, 'freq', {'reading': reading, 'frequency': {'value': v, 'displayValue': shown}}] for v, shown in values]


def test_frequencies(tmp_path):
    source = make_zip(tmp_path / 'jiten.zip', 'Jiten', term_meta=[
        *ranks('食べる', 'たべる', (90, '90㋕'), (150, '150')), *ranks('ほんと', 'ほんと', (40, '40㋕'))])
    check(JITEN, source)
    assert import_banks(source, str(tmp_path / 'jiten.db'), 'japanese')['format'] == 'frequency'
    dictionary = Dictionary()
    assert dictionary.open(str(tmp_path / 'jiten.db'))
    assert dictionary.frequency('食べる', 'たべる', 999) == 150, "the rank of the kanji spelling"
    assert dictionary.frequency('ほんと', '', 999) == 40
    assert dictionary.frequency('本', 'ほん', 999) == 999


@pytest.mark.parametrize('imported_first', [True, False])
def test_imported_kanji_keep_the_extras_of_the_default(tmp_path, imported_first):
    imported = {'character': '本', 'readings': ['ホン'], 'meanings': ['The root of a thing'], 'components': [],
                'examples': [], 'imported': True}
    builtin = {'character': '本', 'readings': ['ホン'], 'meanings': ['book'], 'components': [{'c': '木'}], 'examples': []}
    dictionary = Dictionary()
    for n, kanji in enumerate((imported, builtin) if imported_first else (builtin, imported)):
        store.write({'kanji_entries': {'本': kanji}}, str(tmp_path / f'{n}.db'))
        assert dictionary.open(str(tmp_path / f'{n}.db'))
    result = dictionary.kanji('本')
    assert (result['meanings'], result['components']) == (['The root of a thing'], [{'c': '木'}])


def test_yomitan_word_classes():
    assert Lookup._has_pos('v5k', {'v5'})
    assert Lookup._has_pos('v5k', {'v5k', 'vt'})
    assert not Lookup._has_pos('v5k', {'v1'})
    assert not Lookup._has_pos('adj-i', {'v5'})


def test_check_names_the_problem(tmp_path):
    with pytest.raises(ValueError, match='another dictionary'):
        check(WORDS, make_zip(tmp_path / 'a.zip', 'Jitendex', term=[['a'] * 8]))
    with pytest.raises(ValueError, match='empty'):
        check(KANJI, make_zip(tmp_path / 'b.zip', '言ノ果テ Kanji (English)'))
    with pytest.raises(ValueError, match='SHA-256'):
        check(CEDICT, make_zip(tmp_path / 'c.zip', 'CC-CEDICT [2026-12-28]', term=[['a'] * 8]), '0' * 64)
    (tmp_path / 'd.zip').write_text('<html>')
    with pytest.raises(ValueError, match='not a zip'):
        check(CEDICT, str(tmp_path / 'd.zip'))


class FakeLibrary:
    def __init__(self, *titles):
        self.titles, self.imported = titles, []

    def for_language(self, language):
        return [type('Info', (), {'title': title}) for title in self.titles]

    def import_dictionary(self, path, language, fmt):
        self.imported.append(language)
        return type('Info', (), {'entries': 3})


def test_one_failure_does_not_stop_the_others(tmp_path, monkeypatch):
    monkeypatch.setattr(recommended, '_newest_file', lambda item: (item.name, None))

    def download(url, path, progress, stop):
        if url == JITEN.name:
            raise requests.ConnectionError()
        make_zip(path, 'CC-CEDICT [2026-12-28]' if url == CEDICT.name else 'wrong', term=[['a'] * 8])

    monkeypatch.setattr(recommended, '_download', download)
    library = FakeLibrary('言ノ果テ Words (English)')
    results = install([WORDS, GRAMMAR, JITEN, CEDICT], library, threading.Event(), lambda *_: None)
    assert [r.status for r in results] == ['skipped', 'failed', 'failed', 'installed']
    assert 'another dictionary' in results[1].detail
    assert 'internet' in results[2].detail
    assert library.imported == ['chinese']


RULES = [{'type': 'stdrule', 'con_end': 'いた', 'dec_end': 'く', 'con_tag': 'x', 'dec_tag': 'v5k', 'detail': 'past'}]


def payload(meaning, **more):
    sense = {'glosses': [meaning], 'pos': ['v5k'], 'tags': []}
    return {'entries': {7: [sense]}, 'lookup_map': {'書く': [('書く', 'かく', 50, 7)], 'かく': [('書く', 'かく', 50, 7)]},
            'kanji_entries': {}, 'deconjugator_rules': RULES, 'language': 'japanese', **more}


@pytest.fixture
def library(tmp_path, monkeypatch):
    """A library in its own folder, with the pickles of an older version."""
    folder = tmp_path / 'dictionaries'
    folder.mkdir()
    default = tmp_path / 'dictionary.pkl'
    default.write_bytes(pickle.dumps(payload('to write')))
    (folder / 'abc.pkl').write_bytes(pickle.dumps(payload('to draw letters')))
    (folder / 'library.json').write_text(json.dumps({'dictionaries': [
        {'id': BUILTIN_ID, 'title': 'x', 'language': 'japanese', 'file': ''},
        {'id': 'abc', 'title': 'Imported', 'language': 'japanese', 'file': 'abc.pkl'}]}))
    monkeypatch.setattr(library_module, 'LIBRARY_DIR', str(folder))
    monkeypatch.setattr(library_module, 'MANIFEST_PATH', str(folder / 'library.json'))
    monkeypatch.setattr(library_module, 'paths', SimpleNamespace(dictionary_path=str(default), data_dir=str(tmp_path)))
    result = DictionaryLibrary()
    monkeypatch.setattr('meikipop.dictionary.lookup.library', result)
    monkeypatch.setattr(result, 'download_default', lambda: False)
    result.folder, result.default = folder, default
    return result


def databases(library):
    return sorted(name for name in os.listdir(library.folder) if name != 'library.json')


def glosses(lookup, text):
    return [sense['glosses'][0] for entry in lookup.lookup(text) for sense in entry.senses]


def test_old_pickles_are_converted_once(library):
    assert library.needs_preparation('japanese')
    assert library.prepare('japanese') == []
    assert not library.needs_preparation('japanese')
    assert not library.default.exists()
    assert len(databases(library)) == 2 and all(name.endswith('.db') for name in databases(library))
    again = DictionaryLibrary()
    assert [(i.file, i.entries) for i in again.all()] == [(i.file, 1) for i in library.all()]

    lookup = Lookup(SimpleNamespace(running=True), None)
    assert glosses(lookup, '書いた') == ['to write', 'to draw letters']
    assert glosses(lookup, 'カク') == ['to write', 'to draw letters']
    assert lookup.lookup('ない') == []
    lookup.dictionary.close()


def test_a_damaged_pickle_stays_and_does_not_stop_the_others(library):
    (library.folder / 'abc.pkl').write_bytes(b'damaged')
    problems = library.prepare('japanese')
    assert len(problems) == 1 and 'Imported' in problems[0]
    assert (library.folder / 'abc.pkl').read_bytes() == b'damaged'
    assert library.get(BUILTIN_ID).file.endswith('.db')


def test_a_damaged_default_dictionary_is_downloaded_again(library, monkeypatch):
    library.default.write_bytes(b'damaged')
    assert library.prepare('japanese')
    assert not library.default.exists()

    def download():
        library.default.write_bytes(pickle.dumps(payload('to write')))
        return True

    monkeypatch.setattr(library, 'download_default', download)
    assert library.prepare('japanese') == []
    assert library.get(BUILTIN_ID).file.endswith('.db')


def test_no_download_for_a_language_that_does_not_need_it(library):
    library.default.unlink()
    library.prepare('chinese')
    assert not library.needs_preparation('chinese')
    assert library.needs_preparation('japanese')


def test_a_full_disk_leaves_the_old_file(library, monkeypatch):
    def full(*_):
        raise OSError("No space left")

    monkeypatch.setattr(store, 'write', full)
    assert len(library.prepare('japanese')) == 2
    assert library.default.exists() and (library.folder / 'abc.pkl').exists()


def test_files_in_use_are_deleted_after_the_reload(library):
    library.prepare('japanese')
    lookup = Lookup(SimpleNamespace(running=True), None)
    glosses(lookup, '書く')
    # Restoring the default dictionary and removing another one, both while lookups use them
    library.default.write_bytes(pickle.dumps(payload('new meaning')))
    library.prepare('japanese')
    library.remove('abc')
    assert glosses(lookup, '書いた') == ['to write', 'to draw letters'], "the old files still work"

    done = threading.Event()
    lookup.reload(on_done=lambda ok, titles: done.set())
    assert done.wait(10)
    assert glosses(lookup, '書いた') == ['new meaning']
    assert databases(library) == [library.get(BUILTIN_ID).file]
    lookup.dictionary.close()


def test_unfinished_files_go_away(library):
    library.prepare('japanese')
    for name, age in (('old.db', 9999), ('half.db.part', 9999), ('running.db.part', 0)):
        (library.folder / name).write_bytes(b'')
        os.utime(library.folder / name, (time.time() - age,) * 2)
    before = databases(library)
    library.prepare('japanese')
    assert set(before) - set(databases(library)) == {'old.db', 'half.db.part'}


def test_a_file_that_is_no_dictionary(tmp_path):
    (tmp_path / 'x.db').write_bytes(b'nonsense' * 500)
    assert not Dictionary().open(str(tmp_path / 'x.db'))
    assert not Dictionary().open(str(tmp_path / 'missing.db'))


def test_special_characters_in_the_path(tmp_path):
    folder = tmp_path / 'ドキュメント #1 100%?'.rstrip('?')
    folder.mkdir()
    store.write(payload('to write'), str(folder / 'a.db'))
    dictionary = Dictionary()
    assert dictionary.open(str(folder / 'a.db'))
    assert list(dictionary.find(['書く', 'ない', '\ud800'])) == ['書く']
    dictionary.close()


@pytest.mark.parametrize('fmt', ['html', 'text'])
def test_import_a_zip(library, tmp_path, fmt):
    library.prepare('japanese')
    source = make_zip(tmp_path / 'w.zip', 'Words', term=[['泳ぐ', 'およぐ', '', 'v5', 0, ['to swim'], 1, '']])
    info = library.import_dictionary(source, language='japanese', fmt=fmt)
    assert info.file.endswith('.db') and info.entries == 1
    lookup = Lookup(SimpleNamespace(running=True), None)
    assert glosses(lookup, '泳ぐ') == ['to swim']
    lookup.dictionary.close()


def entry(meaning):
    return [{'glosses': [meaning], 'pos': ['n'], 'tags': []}]


KOTONOHATE = '言ノ果テ Words (English)'


@pytest.fixture
def pruned(library, tmp_path):
    """The default dictionary, and a Kotonohate that has some of its words."""
    library.default.write_bytes(pickle.dumps({
        'entries': {1: entry('book'), 2: entry('like this'), 3: entry('to nobody'), 4: entry('to draw')},
        'lookup_map': {
            '本': [('本', 'ほん', 500, 1)], 'ほん': [('本', 'ほん', 500, 1)],
            'こんなん': [('こんなん', None, 3000, 2)],
            '誰にも': [('誰にも', 'だれにも', 800, 3)], 'だれにも': [('誰にも', 'だれにも', 800, 3)],
            '画く': [('画く', 'かく', 999999, 4)], '畫く': [('畫く', 'かく', 999999, 4)], 'かく': [('画く', 'かく', 999999, 4)]},
        'kanji_entries': {'本': {'character': '本', 'readings': ['ホン'], 'meanings': ['book'],
                                'components': [{'c': '木', 'm': 'tree'}], 'examples': []}},
        'deconjugator_rules': [], 'language': 'japanese'}))
    (library.folder / 'abc.pkl').unlink()
    library.remove('abc')
    source = make_zip(tmp_path / 'k.zip', KOTONOHATE, term=[
        ['本', 'ホン', '', '', 0, ['Pages bound together'], 1, ''], ['困難', 'こんなん', '', '', 0, ['Hard to do'], 2, ''],
        ['画く', 'かく', '', '', 0, ['To make a picture'], 3, '']])
    library.kotonohate = library.import_dictionary(source, language='japanese').id
    assert library.prepare('japanese') == []
    return library


def open_lookup():
    return Lookup(SimpleNamespace(running=True), None)


def test_the_default_dictionary_keeps_only_unique_entries(pruned):
    assert pruned.get(BUILTIN_ID).entries == 3
    assert not pruned.needs_preparation('japanese')
    lookup = open_lookup()
    assert glosses(lookup, '誰にも') == ['to nobody'], "Kotonohate does not have it"
    assert sorted(glosses(lookup, 'こんなん')) == ['Hard to do', 'like this'], "another word with the same sound"
    assert glosses(lookup, '画く') == ['To make a picture']
    assert glosses(lookup, '畫く') == ['to draw'], "a spelling that Kotonohate does not have"
    word, kanji = lookup.lookup('本')
    assert [s['glosses'] for s in word.senses] == [['Pages bound together']]
    assert kanji.components == [{'c': '木', 'm': 'tree'}]
    lookup.dictionary.close()


def test_ranks_stay_but_a_frequency_dictionary_comes_first(pruned, tmp_path):
    lookup = open_lookup()
    assert lookup.dictionary.frequency('本', 'ほん', 999999) == 500
    lookup.dictionary.close()
    pruned.import_dictionary(make_zip(tmp_path / 'j.zip', 'Jiten', term_meta=ranks('本', 'ほん', (7, '7'))),
                             language='japanese')
    lookup = open_lookup()
    assert lookup.dictionary.frequency('本', 'ほん', 999999) == 7
    assert lookup.dictionary.frequency('誰にも', 'だれにも', 999999) == 800
    lookup.dictionary.close()


@pytest.mark.parametrize('is_removed', [True, False])
def test_the_entries_come_back_without_kotonohate(pruned, monkeypatch, is_removed):
    if is_removed:
        pruned.remove(pruned.kotonohate)
    else:
        pruned.set_enabled(pruned.kotonohate, False)
    assert pruned.needs_preparation('japanese')
    problems = pruned.prepare('japanese')
    assert len(problems) == 1 and 'downloaded' in problems[0], "offline: it says so and goes on"
    assert pruned.get(BUILTIN_ID).entries == 3

    def download():
        pruned.default.write_bytes(pickle.dumps(payload('to write')))
        return True

    monkeypatch.setattr(pruned, 'download_default', download)
    assert pruned.prepare('japanese') == []
    assert not pruned.get(BUILTIN_ID).pruned_by
    assert not pruned.needs_preparation('japanese')


def test_restoring_the_default_dictionary_prunes_it_again(pruned):
    pruned.default.write_bytes(pickle.dumps(payload('to write')))
    assert pruned.prepare('japanese') == []
    assert pruned.get(BUILTIN_ID).pruned_by == pruned.kotonohate


def test_a_default_dictionary_that_is_off_is_left_alone(pruned):
    pruned.set_enabled(BUILTIN_ID, False)
    pruned.set_enabled(pruned.kotonohate, False)
    assert not pruned.needs_preparation('japanese')
