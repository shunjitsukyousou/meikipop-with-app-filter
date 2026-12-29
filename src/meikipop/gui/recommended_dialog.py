# meikipop/gui/recommended_dialog.py
"""Offers the recommended dictionaries, and downloads and imports the chosen ones."""
import threading

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QLabel, QMessageBox, QProgressDialog, QVBoxLayout)

from meikipop.config.config import LANGUAGES
from meikipop.dictionary.library import library
from meikipop.dictionary.recommended import RECOMMENDED, install, is_installed


class _Worker(QThread):
    step = pyqtSignal(str, int, int)  # text, percent (-1: unknown), megabytes
    done = pyqtSignal(list)

    def __init__(self, items, stop):
        super().__init__()
        self.items, self.stop = items, stop
        self._last = None

    def _on_step(self, text, done, total):
        now = (text, int(done * 100 / total) if total else -1, done // 1048576)
        if now != self._last:
            self._last = now
            self.step.emit(*now)

    def run(self):
        self.done.emit(install(self.items, library, self.stop, self._on_step))


class RecommendedDialog(QDialog):
    def __init__(self, language: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Recommended Dictionaries")
        self.setMinimumWidth(520)
        self.any_installed = False
        self._worker = None
        layout = QVBoxLayout(self)
        self.checks = []
        shown_language = None
        for item in sorted(RECOMMENDED, key=lambda i: i.language != language):
            if item.language != shown_language:
                shown_language = item.language
                layout.addWidget(QLabel(f"<b>{LANGUAGES[item.language]}</b>"))
            installed = is_installed(item, library)
            check = QCheckBox(f"{item.name}  —  {'installed' if installed else f'about {item.megabytes} MB'}")
            check.setEnabled(not installed)
            check.setChecked(not installed and item.language == language)
            check.toggled.connect(self._update_button)
            layout.addWidget(check)
            about = QLabel(f'{item.description}. License: {item.license}. <a href="{item.page}">Page</a>')
            about.setOpenExternalLinks(True)
            about.setWordWrap(True)
            about.setIndent(24)
            layout.addWidget(about)
            self.checks.append((item, check))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText("Download")
        buttons.accepted.connect(self._start)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._update_button()

    def _update_button(self):
        self.ok_button.setEnabled(any(check.isChecked() for _, check in self.checks))

    def _start(self):
        items = [item for item, check in self.checks if check.isChecked()]
        stop = threading.Event()
        progress = QProgressDialog("Preparing…", "Cancel", 0, 0, self)
        progress.setWindowTitle("Recommended Dictionaries")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)

        def cancel():
            stop.set()
            # Keep a window until the worker stops: it finishes the import that runs now.
            progress.setLabelText("Stopping after this step…")
            progress.setCancelButton(None)
            progress.show()

        progress.canceled.connect(cancel)

        def show_step(text, percent, megabytes):
            if stop.is_set():
                return
            progress.setLabelText(text + (f" {megabytes} MB" if megabytes else ""))
            progress.setMaximum(100 if percent >= 0 else 0)
            progress.setValue(max(0, percent))

        def finished(results):
            progress.canceled.disconnect(cancel)
            progress.close()
            self._worker.wait()
            self.any_installed = any(r.status == 'installed' for r in results)
            marks = {'installed': '✓', 'skipped': '–', 'failed': '✗'}
            text = "\n".join(f"{marks[r.status]} {r.item.name}: {r.detail}" for r in results)
            has_failed = any(r.status == 'failed' for r in results)
            box = QMessageBox.warning if has_failed else QMessageBox.information
            box(self, "Some Dictionaries Failed" if has_failed else "Recommended Dictionaries",
                text or "Nothing was installed.")
            self.accept()

        self._worker = _Worker(items, stop)
        self._worker.step.connect(show_step)
        self._worker.done.connect(finished)
        self._worker.start()
        progress.show()
