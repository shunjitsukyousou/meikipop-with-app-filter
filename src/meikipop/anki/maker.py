# meikipop/anki/maker.py
"""Makes an Anki card of the word in the popup, without blocking the popup."""
import logging
import threading

from PyQt6.QtCore import QObject, pyqtSignal

from meikipop.anki.cards import AUDIO, NoteSettings, build_note
from meikipop.anki.connect import AnkiConnect, AnkiError, DuplicateNote
from meikipop.config.config import config, LANGUAGES

logger = logging.getLogger(__name__)


class CardMaker(QObject):
    message = pyqtSignal(str, bool)  # text, is a warning

    def __init__(self, audio, parent=None):
        super().__init__(parent)
        self._audio = audio
        self._lock = threading.Lock()  # one card at a time, so a quick second press finds the duplicate

    def add(self, entry, sentence: str):
        """Call from the GUI thread. The outcome arrives as a message."""
        language = config.language
        if entry is None:
            self.message.emit("Show a word in the popup first, then press the Anki hotkey.", True)
            return
        settings = NoteSettings.load(getattr(config, f'anki_note_{language}'))
        if not settings.is_complete:
            self.message.emit(f"Choose a deck and a note type for {LANGUAGES[language]} in Settings → Anki first.",
                              True)
            return
        make_audio = self._audio.file_maker(entry, language) if AUDIO in settings.fields.values() else None
        threading.Thread(target=self._work, args=(entry, sentence, settings, make_audio, config.anki_url),
                         daemon=True, name="AnkiCard").start()

    def _work(self, entry, sentence, settings, make_audio, url):
        word = entry.written_form
        try:
            with self._lock:
                path, problem = make_audio() if make_audio else (None, '')
                AnkiConnect(url).add_note(build_note(settings, entry, sentence, path))
            if problem:
                self.message.emit(f"Added {word} to {settings.deck}, but without audio. {problem}", True)
            else:
                self.message.emit(f"Added {word} to {settings.deck}.", False)
        except DuplicateNote:
            self.message.emit(f"{word} is already in Anki.", False)
        except AnkiError as e:
            self.message.emit(f"{word} was not added. {e}", True)
        except Exception as e:
            logger.exception("Could not make the Anki card.")
            self.message.emit(f"{word} was not added. {e}", True)
