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


def test_new_thread_limit_reloads_the_ocr(dialog, monkeypatch):
    from meikipop.config.config import config
    monkeypatch.setattr(config, 'ocr_threads', 2)
    monkeypatch.setattr(config, 'ocr_provider', 'meikiocr (local)')
    dialog.tab_games.problem = lambda: None
    dialog.ocr_threads_spin.setValue(1)
    dialog.save_and_accept()
    assert config.ocr_threads == 1
    dialog.ocr_processor.switch_provider.assert_called_once_with('meikiocr (local)', reload=True)
