import os
import sys
from unittest.mock import MagicMock

if sys.platform.startswith('linux'):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWidgets import QApplication, QDialogButtonBox

pytest.importorskip('meikipop.gui.settings_dialog', exc_type=ImportError)
from meikipop.gui.settings_dialog import SettingsDialog


@pytest.fixture
def dialog():
    app = QApplication.instance() or QApplication([])
    ocr, popup, reading = MagicMock(), MagicMock(), MagicMock()
    ocr.available_providers = {'meikiocr (local)': None}
    popup.audio.available_voices.return_value = []
    reading.games.all.return_value = []
    reading.words.top.return_value = []
    reading.tracker.last_result = ''
    window = SettingsDialog(ocr, popup, MagicMock(), MagicMock(), MagicMock(), reading)
    window.show()
    app.processEvents()
    yield window
    window.close()


def test_starts_inside_the_screen(dialog):
    available = dialog.screen().availableGeometry()
    assert dialog.width() <= available.width() and dialog.height() <= available.height()


def test_small_window_scrolls_to_the_last_setting(dialog):
    dialog.resize(700, 400)
    QApplication.processEvents()
    assert (dialog.width(), dialog.height()) == (700, 400)
    buttons = dialog.findChild(QDialogButtonBox)
    assert dialog.rect().contains(buttons.geometry())
    scroll = dialog._tab_scrolls[dialog.tab_general]
    assert scroll.verticalScrollBar().maximum() > 0
    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
    last = dialog.compact_check
    assert scroll.viewport().rect().contains(last.mapTo(scroll.viewport(), last.rect().center()))


def test_wheel_does_not_change_a_field_that_was_not_clicked(dialog):
    spin = dialog.max_lookup_spin
    spin.clearFocus()
    before = spin.value()
    center = QPointF(spin.rect().center())
    QApplication.sendEvent(spin, QWheelEvent(
        center, spin.mapToGlobal(center), QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
    assert spin.value() == before


def test_play_sample_shows_what_is_missing(monkeypatch):
    from PyQt6.QtCore import QObject, pyqtSignal
    from PyQt6.QtWidgets import QMessageBox

    class Audio(QObject):
        problem = pyqtSignal(str, bool)

        def play_entry(self, entry, language, report):
            self.problem.emit("The model is missing.", report)

        def available_voices(self, language):
            return []

    app = QApplication.instance() or QApplication([])  # noqa: F841 (keeps it alive)
    ocr, popup, reading, shown = MagicMock(), MagicMock(), MagicMock(), []
    ocr.available_providers, reading.tracker.last_result, popup.audio = {'meikiocr (local)': None}, '', Audio()
    reading.games.all.return_value = []
    monkeypatch.setattr(QMessageBox, 'exec', lambda box: shown.append((box.text(), len(box.buttons()))))
    window = SettingsDialog(ocr, popup, MagicMock(), MagicMock(), MagicMock(), reading)
    window.show()
    window.audio_test_button.click()
    assert shown == [("The model is missing.", 2)]
    window.close()
    popup.audio.problem.emit("closed", False)
    assert len(shown) == 1
