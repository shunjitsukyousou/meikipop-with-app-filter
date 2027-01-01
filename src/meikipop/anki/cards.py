# meikipop/anki/cards.py
"""Which part of a lookup goes to which field of a note, and the note itself."""
import base64
import html
import json
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

NO_RANK = 999_999
AUDIO = 'audio'
SOURCES = {
    '': '(empty)',
    'word': 'Word',
    'reading': 'Reading',
    'furigana': 'Word[Reading]',
    'definition': 'Definition',
    'sentence': 'Sentence',
    AUDIO: 'Audio',
    'frequency': 'Frequency',
}


@dataclass
class NoteSettings:
    """Where the cards of one language go."""
    deck: str = ''
    note_type: str = ''
    fields: Dict[str, str] = field(default_factory=dict)  # note field -> key of SOURCES

    @property
    def is_complete(self) -> bool:
        return bool(self.deck and self.note_type and any(self.fields.values()))

    def dump(self) -> str:
        text = json.dumps({'deck': self.deck, 'note_type': self.note_type, 'fields': self.fields})
        return text.replace('%', '\\u0025')  # config.ini gives % a meaning

    @classmethod
    def load(cls, text: str) -> 'NoteSettings':
        try:
            data = json.loads(text or '{}')
            return cls(str(data.get('deck', '')), str(data.get('note_type', '')),
                       {str(name): source for name, source in data.get('fields', {}).items() if source in SOURCES})
        except (ValueError, AttributeError):
            return cls()


def _guess(name: str) -> str:
    name = re.sub(r'[\W_]+', '', name.casefold())

    def has(*words):
        return any(word in name for word in words)

    if has('picture', 'image', 'translation', 'hint', 'pitch', 'note') or re.match(r'is[a-z]+card$', name):
        return ''
    in_sentence = has('sentence', 'context', 'example', '例文', '例句')
    if has('audio', 'sound', '音声', '发音'):
        return '' if in_sentence else AUDIO
    if has('furigana'):
        return '' if in_sentence else 'furigana'
    if has('reading', 'kana', 'pinyin', '読み', '拼音'):
        return '' if in_sentence else 'reading'
    if in_sentence:
        return 'sentence'
    if has('definition', 'glossary', 'meaning', 'back', '意味', '释义'):
        return 'definition'
    if has('freq'):
        return 'frequency'
    if has('expression', 'word', 'vocab', 'front', 'hanzi', 'simplified', '単語', '汉字'):
        return 'word'
    return ''


def guess_fields(names: List[str]) -> Dict[str, str]:
    """A first mapping from the names of the fields. Each source is used once."""
    result, used = {}, set()
    for name in names:
        source = _guess(name)
        result[name] = source if source not in used else ''
        used.add(source)
    if names and 'word' not in used:
        result[names[0]] = 'word'  # Anki refuses a note whose first field is empty
    return result


def _definition(entry) -> str:
    # The glosses may be HTML, as in the popup
    senses = ['; '.join(str(gloss) for gloss in sense.get('glosses') or []) for sense in entry.senses or []]
    senses = [sense for sense in senses if sense]
    if len(senses) < 2:
        return ''.join(senses)
    return '<ol>' + ''.join(f'<li>{sense}</li>' for sense in senses) + '</ol>'


def build_note(settings: NoteSettings, entry, sentence: str, audio_path: Optional[str]) -> dict:
    """The note for AnkiConnect, which also puts the audio file into the media of Anki."""
    word, reading = entry.written_form, entry.reading or ''
    values = {
        'word': html.escape(word),
        'reading': html.escape(reading or word),
        'furigana': html.escape(f'{word}[{reading}]' if reading and reading != word else word),
        'definition': _definition(entry),
        'sentence': html.escape((sentence or '').strip()),
        'frequency': str(entry.freq) if entry.freq < NO_RANK else '',
    }
    note = {
        'deckName': settings.deck,
        'modelName': settings.note_type,
        'fields': {name: values.get(source, '') for name, source in settings.fields.items()},
        'tags': ['meikipop'],
    }
    audio_fields = [name for name, source in settings.fields.items() if source == AUDIO]
    if audio_path and audio_fields:
        with open(audio_path, 'rb') as f:
            data = base64.b64encode(f.read()).decode('ascii')
        note['audio'] = [{'data': data, 'filename': 'meikipop_' + os.path.basename(audio_path),
                          'fields': audio_fields}]
    return note
