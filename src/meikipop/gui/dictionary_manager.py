# meikipop/gui/dictionary_manager.py
"""Settings widget for importing / enabling / removing dictionaries per language."""
import logging
import os

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem,
                             QPushButton, QHeaderView, QAbstractItemView, QFileDialog, QDialog,
                             QFormLayout, QComboBox, QCheckBox, QDialogButtonBox, QLabel,
                             QProgressDialog, QMessageBox)

from meikipop.config.config import LANGUAGES, config
from meikipop.dictionary.library import library, detect_language, read_zip_title
from meikipop.dictionary.term_banks import automatic_cores
from meikipop.gui.recommended_dialog import RecommendedDialog

logger = logging.getLogger(__name__)


class ImportWorker(QThread):
    progress = pyqtSignal(str)
    done = pyqtSignal(list, list)  # imported DictInfo list, error strings

    def __init__(self, files, language, fmt, use_ruby):
        super().__init__()
        self.files, self.language, self.fmt, self.use_ruby = files, language, fmt, use_ruby

    def run(self):
        imported, errors = [], []
        for n, path in enumerate(self.files, 1):
            name = os.path.basename(path)
            self.progress.emit(f"Importing {name} ({n}/{len(self.files)})…\nLarge dictionaries can take a minute.")
            try:
                language = self.language if self.language != 'auto' else detect_language(path)
                imported.append(library.import_dictionary(path, language=language, fmt=self.fmt,
                                                          use_ruby=self.use_ruby))
            except Exception as e:
                logger.exception(f"Failed to import '{path}'")
                errors.append(f"{name}: {e}")
        self.done.emit(imported, errors)


class RedownloadWorker(QThread):
    done = pyqtSignal(bool)

    def run(self):
        self.done.emit(library.download_default() and not library.prepare('japanese'))


class ImportOptionsDialog(QDialog):
    def __init__(self, files, default_language, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Import Dictionaries")
        layout = QVBoxLayout(self)

        names = "\n".join(f"• {read_zip_title(f)}" for f in files[:8])
        if len(files) > 8:
            names += f"\n… and {len(files) - 8} more"
        layout.addWidget(QLabel(f"Importing {len(files)} dictionar{'y' if len(files) == 1 else 'ies'}:\n{names}"))

        form = QFormLayout()
        self.language_combo = QComboBox()
        detected = {detect_language(f) for f in files}
        auto_label = "Auto-detect"
        if len(detected) == 1:
            auto_label += f" ({LANGUAGES[next(iter(detected))]})"
        self.language_combo.addItem(auto_label, 'auto')
        for key, name in LANGUAGES.items():
            self.language_combo.addItem(name, key)
        form.addRow("Language:", self.language_combo)

        self.format_combo = QComboBox()
        self.format_combo.addItem("Rich (HTML formatting)", 'html')
        self.format_combo.addItem("Plain text", 'text')
        self.format_combo.currentIndexChanged.connect(self._update_ruby)
        form.addRow("Definition Format:", self.format_combo)

        self.ruby_check = QCheckBox()
        self.ruby_check.setChecked(True)
        self.ruby_check.setToolTip("Keep furigana/ruby annotations inside definitions (rich format only).")
        form.addRow("Keep Ruby Annotations:", self.ruby_check)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Import")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _update_ruby(self):
        self.ruby_check.setEnabled(self.format_combo.currentData() == 'html')

    def options(self):
        return (self.language_combo.currentData(), self.format_combo.currentData(),
                self.ruby_check.isChecked())


class DictionaryManagerWidget(QWidget):
    """Lists the dictionaries of one language. Every change is saved to the library immediately."""
    changed = pyqtSignal()

    COL_ENABLED, COL_NAME, COL_ENTRIES, COL_FORMAT = range(4)

    def __init__(self, language, parent=None):
        super().__init__(parent)
        self.language = language
        self._worker = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["On", "Dictionary", "Entries", "Format"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(self.COL_ENABLED, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_ENTRIES, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_FORMAT, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(160)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self.table)

        buttons = QHBoxLayout()
        self.import_button = QPushButton("Import…")
        self.import_button.setToolTip("Import Yomitan dictionary .zip files. The default dictionary is never overwritten.")
        self.import_button.clicked.connect(self._import)
        self.recommended_button = QPushButton("Recommended…")
        self.recommended_button.setToolTip("Download dictionaries that work well with meikipop.")
        self.recommended_button.clicked.connect(self._recommended)
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self._remove)
        self.up_button = QPushButton("▲")
        self.up_button.setToolTip("Move up (wins ties when results are ranked)")
        self.up_button.setFixedWidth(32)
        self.up_button.clicked.connect(lambda: self._move(-1))
        self.down_button = QPushButton("▼")
        self.down_button.setToolTip("Move down")
        self.down_button.setFixedWidth(32)
        self.down_button.clicked.connect(lambda: self._move(1))
        self.redownload_button = QPushButton("Re-download Default")
        self.redownload_button.setToolTip("Restore the bundled JMdict + Kanjidic dictionary from the internet.")
        self.redownload_button.clicked.connect(self._redownload)
        for b in (self.recommended_button, self.import_button, self.remove_button, self.up_button, self.down_button):
            buttons.addWidget(b)
        buttons.addStretch()
        buttons.addWidget(self.redownload_button)
        layout.addLayout(buttons)

        cores_row = QHBoxLayout()
        self.cores_combo = QComboBox()
        self.cores_combo.addItem(f"Automatic ({automatic_cores()})", 0)
        for n in range(1, (os.cpu_count() or 1) + 1):
            self.cores_combo.addItem(str(n), n)
        self.cores_combo.setCurrentIndex(max(0, self.cores_combo.findData(config.import_cores)))
        self.cores_combo.setToolTip("More cores import large dictionaries faster, but need more memory and can slow "
                                    "down a game in the meantime.\nChoose 1 if imports make problems.")
        self.cores_combo.currentIndexChanged.connect(self._on_cores_changed)
        cores_row.addWidget(QLabel("CPU Cores for Importing:"))
        cores_row.addWidget(self.cores_combo)
        cores_row.addStretch()
        layout.addLayout(cores_row)

        self.empty_label = QLabel()
        self.empty_label.setWordWrap(True)
        layout.addWidget(self.empty_label)

        self.refresh()

    # ── helpers ──────────────────────────────────────────────────────────────
    def set_language(self, language):
        self.language = language
        self.refresh()

    def _selected_id(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.table.item(rows[0].row(), self.COL_NAME)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def refresh(self, select_id=None):
        select_id = select_id or self._selected_id()
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for info in library.for_language(self.language):
            row = self.table.rowCount()
            self.table.insertRow(row)

            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            check.setCheckState(Qt.CheckState.Checked if info.enabled else Qt.CheckState.Unchecked)
            check.setData(Qt.ItemDataRole.UserRole, info.id)
            self.table.setItem(row, self.COL_ENABLED, check)

            title = info.title + (f"  (rev. {info.revision})" if info.revision else "")
            if info.pruned_by:
                title += "  — only what Kotonohate lacks"
            name = QTableWidgetItem(title)
            name.setData(Qt.ItemDataRole.UserRole, info.id)
            missing = not info.file or not os.path.exists(info.path)
            if missing:
                name.setText(title + ("  — not downloaded yet" if info.is_builtin else "  — file missing"))
            name.setToolTip(info.path)
            self.table.setItem(row, self.COL_NAME, name)

            entries = QTableWidgetItem(f"{info.entries:,}" if info.entries else "—")
            entries.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, self.COL_ENTRIES, entries)
            fmt = {'builtin': 'Built-in', 'html': 'Rich', 'text': 'Plain', 'kanji': 'Kanji',
                   'frequency': 'Frequency'}.get(info.format, info.format)
            self.table.setItem(row, self.COL_FORMAT, QTableWidgetItem(fmt))

            if info.id == select_id:
                self.table.selectRow(row)
        self.table.blockSignals(False)

        has_any = self.table.rowCount() > 0
        if not has_any:
            self.empty_label.setText(f"No {LANGUAGES[self.language]} dictionaries yet. "
                                     f"Click “Recommended…” to download one, or “Import…” to choose Yomitan "
                                     f".zip files.")
        elif not library.active(self.language):
            self.empty_label.setText("All dictionaries for this language are disabled — lookups will show nothing.")
        else:
            self.empty_label.setText("")
        self.empty_label.setVisible(bool(self.empty_label.text()))
        self.redownload_button.setVisible(self.language == 'japanese')
        self._update_buttons()

    def _update_buttons(self):
        info = library.get(self._selected_id()) if self._selected_id() else None
        busy = self._worker is not None
        self.import_button.setEnabled(not busy)
        self.recommended_button.setEnabled(not busy)
        self.remove_button.setEnabled(bool(info) and not info.is_builtin and not busy)
        self.up_button.setEnabled(bool(info) and not busy)
        self.down_button.setEnabled(bool(info) and not busy)
        self.redownload_button.setEnabled(not busy)

    # ── actions ──────────────────────────────────────────────────────────────
    def _on_item_changed(self, item):
        if item.column() != self.COL_ENABLED:
            return
        library.set_enabled(item.data(Qt.ItemDataRole.UserRole), item.checkState() == Qt.CheckState.Checked)
        self.refresh()
        self.changed.emit()

    def _move(self, delta):
        dict_id = self._selected_id()
        if dict_id:
            library.move(dict_id, delta)
            self.refresh(select_id=dict_id)
            self.changed.emit()

    def _remove(self):
        info = library.get(self._selected_id() or '')
        if not info or info.is_builtin:
            return
        reply = QMessageBox.question(self, "Remove Dictionary",
                                     f"Remove “{info.title}”?\nIts converted file will be deleted; "
                                     f"you can re-import the original .zip later.")
        if reply != QMessageBox.StandardButton.Yes:
            return
        library.remove(info.id)
        self.refresh()
        self.changed.emit()

    def _recommended(self):
        dialog = RecommendedDialog(self.language, self)
        dialog.exec()
        if dialog.any_installed:
            self.refresh()
            self.changed.emit()

    def _on_cores_changed(self):
        config.import_cores = self.cores_combo.currentData()
        config.save()

    def _import(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Import Yomitan Dictionaries", "",
                                                "Yomitan dictionary (*.zip);;All files (*)")
        if not files:
            return
        opts = ImportOptionsDialog(files, self.language, self)
        if opts.exec() != QDialog.DialogCode.Accepted:
            return
        language, fmt, use_ruby = opts.options()

        progress = QProgressDialog("Preparing import…", None, 0, 0, self)
        progress.setWindowTitle("Importing Dictionaries")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setCancelButton(None)
        progress.show()

        worker = ImportWorker(files, language, fmt, use_ruby)
        worker.progress.connect(progress.setLabelText)

        def finished(imported, errors):
            progress.close()
            self._worker = None
            self.refresh(select_id=imported[-1].id if imported else None)
            if imported:
                self.changed.emit()
            lines = []
            for info in imported:
                where = "" if info.language == self.language else f" — added to the {LANGUAGES[info.language]} list"
                lines.append(f"✓ {info.title} ({info.entries:,} entries){where}")
            lines += [f"✗ {e}" for e in errors]
            box = QMessageBox.warning if errors else QMessageBox.information
            box(self, "Import Finished", "\n".join(lines) or "Nothing was imported.")

        worker.done.connect(finished)
        self._worker = worker
        self._update_buttons()
        worker.start()

    def _redownload(self):
        reply = QMessageBox.question(self, "Re-download Default Dictionary",
                                     "Download the default JMdict + Kanjidic dictionary again?\n"
                                     "Use this if it was overwritten by an older import.")
        if reply != QMessageBox.StandardButton.Yes:
            return
        progress = QProgressDialog("Downloading default dictionary…", None, 0, 0, self)
        progress.setWindowTitle("Downloading")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setCancelButton(None)
        progress.show()

        worker = RedownloadWorker()

        def finished(ok):
            progress.close()
            self._worker = None
            self.refresh()
            if ok:
                self.changed.emit()
                QMessageBox.information(self, "Download Finished", "The default dictionary was restored.")
            else:
                QMessageBox.warning(self, "Download Failed",
                                    "Could not download the default dictionary. Check your connection and try again.")

        worker.done.connect(finished)
        self._worker = worker
        self._update_buttons()
        worker.start()
