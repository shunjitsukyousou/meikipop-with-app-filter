# meikipop/gui/words_tab.py
"""Settings > Frequent Words: the words that the user looked up on the most days."""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                             QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from meikipop.config.config import config


class WordsTab(QWidget):
    COL_WORD, COL_READING, COL_DAYS, COL_SENTENCE = range(4)

    def __init__(self, store, language: str, parent=None):
        super().__init__(parent)
        self.store, self.language = store, language
        layout = QVBoxLayout(self)
        self.check = QCheckBox("Remember the words that I look up")
        self.check.setChecked(config.frequent_words)
        layout.addWidget(self.check)
        hint = QLabel("A word counts once a day, when its popup stays open for a second. The list and the sentences "
                      "stay on this computer.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        layout.addWidget(hint)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Word", "Reading", "Days", "Last Sentence"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        for column in (self.COL_WORD, self.COL_READING, self.COL_DAYS):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_SENTENCE, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self._remove)
        self.clear_button = QPushButton("Clear All…")
        self.clear_button.clicked.connect(self._clear)
        buttons.addWidget(self.remove_button)
        buttons.addWidget(self.clear_button)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.refresh()

    def set_language(self, language: str):
        self.language = language
        self.refresh()

    def refresh(self):
        words = self.store.all(self.language)
        self.table.setRowCount(len(words))
        for row, word in enumerate(words):
            for column, text in ((self.COL_WORD, word.word), (self.COL_READING, word.reading),
                                 (self.COL_DAYS, str(word.days)), (self.COL_SENTENCE, word.sentence)):
                item = QTableWidgetItem(text)
                item.setToolTip(word.sentence if column == self.COL_SENTENCE else f"Last time: {word.last_day}")
                self.table.setItem(row, column, item)
            self.table.item(row, self.COL_WORD).setData(Qt.ItemDataRole.UserRole, (word.word, word.reading))
        self._update_buttons()

    def _update_buttons(self):
        self.remove_button.setEnabled(bool(self.table.selectionModel().selectedRows()))
        self.clear_button.setEnabled(self.table.rowCount() > 0)

    def _remove(self):
        for index in self.table.selectionModel().selectedRows():
            word, reading = self.table.item(index.row(), self.COL_WORD).data(Qt.ItemDataRole.UserRole)
            self.store.remove(self.language, word, reading)
        self.refresh()

    def _clear(self):
        answer = QMessageBox.question(self, "Clear All Words",
                                      "Delete the whole list, for all languages? This cannot be undone.")
        if answer == QMessageBox.StandardButton.Yes:
            self.store.clear()
            self.refresh()

    def save(self):
        config.frequent_words = self.check.isChecked()
