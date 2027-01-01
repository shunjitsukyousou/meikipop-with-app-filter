# meikipop/gui/anki_tab.py
"""Settings > Anki: where the cards go, and what goes into their fields."""
import threading

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import (QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                             QWidget)

from meikipop.anki.cards import AUDIO, SOURCES, NoteSettings, guess_fields
from meikipop.anki.connect import AnkiConnect, AnkiError
from meikipop.config.config import config, LANGUAGES


class _Relay(QObject):
    """Carries the answer of Anki to the GUI thread."""
    done = pyqtSignal(object, object, str)  # decks, note types, error


class _Combo(QComboBox):
    """Scrolling past it does not change it."""

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class AnkiTab(QWidget):
    def __init__(self, language: str, form_layouts: list, parent=None):
        super().__init__(parent)
        self.language = language
        self._settings = {key: NoteSettings.load(getattr(config, f'anki_note_{key}')) for key in LANGUAGES}
        self._note_types = {}  # {note type: fields}, known once Anki answered
        self._asked = False
        self._relay = _Relay(self)
        self._relay.done.connect(self._on_answer)

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.connect_button = QPushButton("Refresh")
        self.connect_button.setToolTip("Read the decks and note types from Anki again. Anki must be open.")
        self.connect_button.clicked.connect(self.ask_anki)
        top.addWidget(self.status, 1)
        top.addWidget(self.connect_button)
        layout.addLayout(top)

        self.group = QGroupBox()
        form = QFormLayout()
        form_layouts.append(form)
        self.deck_combo, self.type_combo = _Combo(), _Combo()
        self.deck_combo.currentIndexChanged.connect(self._on_deck)
        self.type_combo.currentIndexChanged.connect(self._on_type)
        form.addRow("Deck:", self.deck_combo)
        form.addRow("Note Type:", self.type_combo)
        self.group.setLayout(form)
        layout.addWidget(self.group)

        self.fields_group = QGroupBox("Fields")
        self.fields_form = QFormLayout()
        form_layouts.append(self.fields_form)
        self.fields_group.setLayout(self.fields_form)
        layout.addWidget(self.fields_group)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #d9822b;")
        layout.addWidget(self.hint)
        layout.addStretch()
        self._show_settings()

    @property
    def current(self) -> NoteSettings:
        return self._settings[self.language]

    def showEvent(self, event):
        super().showEvent(event)
        if not self._asked:
            self.ask_anki()

    # ── Anki ─────────────────────────────────────────────────────────────────
    def ask_anki(self):
        self._asked = True
        self.connect_button.setEnabled(False)
        self.status.setText("Asking Anki…")
        relay, url = self._relay, config.anki_url

        def work():
            try:
                anki = AnkiConnect(url)
                answer = anki.decks(), anki.note_types(), ''
            except AnkiError as e:
                answer = [], {}, str(e)
            try:
                relay.done.emit(*answer)
            except RuntimeError:
                pass  # the settings were closed in the meantime

        threading.Thread(target=work, daemon=True, name="AnkiSettings").start()

    def _on_answer(self, decks, note_types, error):
        self.connect_button.setEnabled(True)
        self.status.setText(f"✗ {error}" if error else "✓ Connected to Anki.")
        if error:
            return
        self._note_types = note_types
        for combo, names in ((self.deck_combo, decks), (self.type_combo, note_types)):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("(choose)", '')
            for name in names:
                combo.addItem(name, name)
            combo.blockSignals(False)
        self._show_settings()

    # ── the form ─────────────────────────────────────────────────────────────
    def set_language(self, language: str):
        self.language = language
        self._show_settings()

    def _show_settings(self):
        self.group.setTitle(f"{LANGUAGES[self.language]} Cards")
        for combo, name in ((self.deck_combo, self.current.deck), (self.type_combo, self.current.note_type)):
            combo.blockSignals(True)
            if combo.findData(name) == -1:  # keep what is saved, also while Anki is closed
                combo.addItem(name or "(choose)", name)
            combo.setCurrentIndex(combo.findData(name))
            combo.blockSignals(False)
        self._show_fields()

    def _on_deck(self):
        self.current.deck = self.deck_combo.currentData() or ''

    def _on_type(self):
        self.current.note_type = self.type_combo.currentData() or ''
        self.current.fields = guess_fields(self._note_types.get(self.current.note_type, []))
        self._show_fields()

    def _show_fields(self):
        names = self._note_types.get(self.current.note_type)
        if names is not None:  # the note type may have changed in Anki
            self.current.fields = {name: self.current.fields.get(name, '') for name in names}
        while self.fields_form.rowCount():
            self.fields_form.removeRow(0)
        for name, source in self.current.fields.items():
            combo = _Combo()
            for key, text in SOURCES.items():
                combo.addItem(text, key)
            combo.setCurrentIndex(combo.findData(source))
            combo.currentIndexChanged.connect(lambda _, c=combo, n=name: self._on_field(n, c.currentData()))
            self.fields_form.addRow(QLabel(name), combo)
        self.fields_group.setVisible(bool(self.current.fields))
        self._update_hint()

    def _on_field(self, name: str, source: str):
        self.current.fields[name] = source
        self._update_hint()

    def _update_hint(self):
        fields = self.current.fields
        problems = []
        if fields and not next(iter(fields.values())):
            problems.append("The first field is empty. Anki refuses such cards.")
        if fields and AUDIO not in fields.values():
            problems.append("No field is set to Audio, so the cards will have none.")
        self.hint.setText("\n".join(problems))
        self.hint.setVisible(bool(problems))

    def save(self):
        for key, settings in self._settings.items():
            setattr(config, f'anki_note_{key}', settings.dump())
