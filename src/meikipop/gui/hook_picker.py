# meikipop/gui/hook_picker.py
"""The "Wrong text?" window: shows every text stream of the hooked game and lets the user choose one."""
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                             QTableWidget, QTableWidgetItem, QVBoxLayout)

from meikipop.config.config import APP_NAME

REFRESH_MS = 700


class HookPicker(QDialog):
    COL_TEXT, COL_MATCH, COL_LINES, COL_NAME = range(4)

    def __init__(self, hook, path: str, parent=None):
        super().__init__(parent)
        self.hook, self.path = hook, path
        self.setWindowTitle(f"{APP_NAME} — Wrong Text?")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.resize(760, 420)

        layout = QVBoxLayout(self)
        self.status = QLabel()
        layout.addWidget(self.status)
        hint = QLabel("Go to the next line in the game, then choose the row that shows exactly that line.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Newest Text", "Like the Screen", "Lines", "Source"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(self.COL_TEXT, QHeaderView.ResizeMode.Stretch)
        for column in (self.COL_MATCH, self.COL_LINES, self.COL_NAME):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemDoubleClicked.connect(lambda _: self._use())
        layout.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        self.use_button = QPushButton("Use This Text")
        self.use_button.setDefault(True)
        self.use_button.clicked.connect(self._use)
        search_button = QPushButton("Search Again")
        search_button.setToolTip("Forget the saved text and compare all of them with the screen again.")
        search_button.clicked.connect(self._search)
        forget_button = QPushButton("Forget")
        forget_button.setToolTip("Remove the hook and stop hooking this game when it starts.")
        forget_button.clicked.connect(self._forget)
        ocr_button = QPushButton("OCR Only")
        ocr_button.setToolTip("Never hook this game. Use this for games with anti-cheat.")
        ocr_button.clicked.connect(self._ocr_only)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.close)
        for button in (self.use_button, search_button, forget_button, ocr_button):
            buttons.addWidget(button)
        buttons.addStretch()
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(REFRESH_MS)
        self.refresh()

    def _selected(self):
        rows = self.table.selectionModel().selectedRows()
        item = self.table.item(rows[0].row(), self.COL_TEXT) if rows else None
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def refresh(self):
        self.status.setText(self.hook.status(self.path))
        keep = self._selected()
        scroll = self.table.verticalScrollBar().value()
        streams = self.hook.streams(self.path)
        self.table.blockSignals(True)
        self.table.setRowCount(len(streams))
        self.table.clearSelection()
        for row, stream in enumerate(streams):
            text = stream.text.replace('\n', ' ')
            item = QTableWidgetItem(("● " if stream.selected else "") + text[:200])
            item.setData(Qt.ItemDataRole.UserRole, stream.identity)
            item.setToolTip(stream.text[:1000])
            if stream.selected:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            self.table.setItem(row, self.COL_TEXT, item)
            for column, value in ((self.COL_MATCH, f"{stream.matches}%" if stream.matches else "—"),
                                  (self.COL_LINES, str(stream.count)), (self.COL_NAME, stream.name)):
                self.table.setItem(row, column, QTableWidgetItem(value))
            if stream.identity == keep:
                self.table.selectRow(row)
        self.table.blockSignals(False)
        self.table.verticalScrollBar().setValue(scroll)
        self._update_buttons()

    def _update_buttons(self):
        self.use_button.setEnabled(self._selected() is not None)

    def _use(self):
        identity = self._selected()
        if identity is not None:
            self.hook.choose_stream(self.path, tuple(identity))
            self.refresh()

    def _search(self):
        self.hook.search_again(self.path)
        self.refresh()

    def _forget(self):
        self.hook.forget(self.path)
        self.close()

    def _ocr_only(self):
        self.hook.set_ocr_only(self.path, True)
        self.close()
