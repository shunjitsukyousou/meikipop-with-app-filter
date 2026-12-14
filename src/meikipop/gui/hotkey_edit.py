# meikipop/gui/hotkey_edit.py
"""A field that records a hotkey by pressing it, producing strings like 'ctrl+alt+l' or 'shift'."""
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import QLineEdit, QWidget, QHBoxLayout, QToolButton

MODIFIER_KEYS = {
    Qt.Key.Key_Control: 'ctrl', Qt.Key.Key_Shift: 'shift', Qt.Key.Key_Alt: 'alt',
    Qt.Key.Key_Meta: 'windows', Qt.Key.Key_AltGr: 'alt',
}
MODIFIER_ORDER = ['ctrl', 'shift', 'alt', 'windows']

# Qt key -> name understood by the 'keyboard' library (Windows hotkey backend)
SPECIAL_KEYS = {
    Qt.Key.Key_Space: 'space', Qt.Key.Key_Tab: 'tab', Qt.Key.Key_Return: 'enter', Qt.Key.Key_Enter: 'enter',
    Qt.Key.Key_Backspace: 'backspace', Qt.Key.Key_Delete: 'delete', Qt.Key.Key_Insert: 'insert',
    Qt.Key.Key_Home: 'home', Qt.Key.Key_End: 'end', Qt.Key.Key_PageUp: 'page up', Qt.Key.Key_PageDown: 'page down',
    Qt.Key.Key_Left: 'left', Qt.Key.Key_Right: 'right', Qt.Key.Key_Up: 'up', Qt.Key.Key_Down: 'down',
    Qt.Key.Key_Pause: 'pause', Qt.Key.Key_Print: 'print screen', Qt.Key.Key_ScrollLock: 'scroll lock',
    Qt.Key.Key_CapsLock: 'caps lock', Qt.Key.Key_NumLock: 'num lock',
}


def _mods_from_flags(flags) -> set:
    mods = set()
    if flags & Qt.KeyboardModifier.ControlModifier:
        mods.add('ctrl')
    if flags & Qt.KeyboardModifier.ShiftModifier:
        mods.add('shift')
    if flags & Qt.KeyboardModifier.AltModifier:
        mods.add('alt')
    if flags & Qt.KeyboardModifier.MetaModifier:
        mods.add('windows')
    return mods


def format_hotkey(mods, key=None) -> str:
    parts = [m for m in MODIFIER_ORDER if m in mods]
    if key:
        parts.append(key)
    return '+'.join(parts)


class HotkeyEdit(QWidget):
    """Click the field and press a key combination. Esc cancels, the ✕ button clears."""
    changed = pyqtSignal(str)

    def __init__(self, hotkey: str = '', allow_keys: bool = True, allow_empty: bool = True, parent=None):
        super().__init__(parent)
        self._hotkey = hotkey or ''
        self.allow_keys = allow_keys  # False: modifier-only combinations (non-Windows backends)
        self._recording = False
        self._mods_seen = set()
        self._pressed_mods = set()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.field = QLineEdit()
        self.field.setReadOnly(True)
        self.field.setPlaceholderText("Not set")
        self.field.installEventFilter(self)
        layout.addWidget(self.field, 1)
        self.clear_button = QToolButton()
        self.clear_button.setText("✕")
        self.clear_button.setToolTip("Clear (disable this hotkey)")
        self.clear_button.clicked.connect(lambda: self.set_hotkey(''))
        self.clear_button.setVisible(allow_empty)
        layout.addWidget(self.clear_button)
        self._show()

    # ── public ───────────────────────────────────────────────────────────────
    def hotkey(self) -> str:
        return self._hotkey

    def set_hotkey(self, hotkey: str):
        self._hotkey = hotkey or ''
        self._recording = False
        self._show()
        self.changed.emit(self._hotkey)

    # ── recording ────────────────────────────────────────────────────────────
    def _show(self, text=None):
        self.field.setText(text if text is not None else self._hotkey)

    def eventFilter(self, obj, event):
        et = event.type()
        if obj is self.field:
            if et == event.Type.FocusIn:
                self._recording = True
                self._mods_seen, self._pressed_mods = set(), set()
                self._show("")
                self.field.setPlaceholderText("Press keys…")
            elif et == event.Type.FocusOut:
                self._recording = False
                self.field.setPlaceholderText("Not set")
                self._show()
            elif et == event.Type.KeyPress and self._recording:
                self._key_press(event)
                return True
            elif et == event.Type.KeyRelease and self._recording:
                self._key_release(event)
                return True
            elif et == event.Type.ShortcutOverride and self._recording:
                event.accept()  # keep Alt/Ctrl combos from triggering dialog shortcuts
                return True
        return super().eventFilter(obj, event)

    def _finish(self, hotkey):
        self._recording = False
        self.set_hotkey(hotkey)
        self.field.clearFocus()

    def _key_press(self, event):
        if event.isAutoRepeat():
            return
        key = event.key()
        if key == Qt.Key.Key_Escape and not self._pressed_mods:
            self._finish(self._hotkey)  # cancel
            return
        if key in MODIFIER_KEYS:
            self._pressed_mods.add(MODIFIER_KEYS[key])
            self._mods_seen |= self._pressed_mods
            self._show(format_hotkey(self._mods_seen) + "+…")
            return
        if not self.allow_keys:
            self._show("Only ctrl / shift / alt work here")
            return
        mods = _mods_from_flags(event.modifiers()) | self._pressed_mods
        if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24:
            name = f"f{key - Qt.Key.Key_F1 + 1}"
        elif key in SPECIAL_KEYS:
            name = SPECIAL_KEYS[key]
        else:
            name = QKeySequence(key).toString().lower()
        if not name:
            return
        self._finish(format_hotkey(mods, name))

    def _key_release(self, event):
        if event.isAutoRepeat():
            return
        key = event.key()
        if key in MODIFIER_KEYS:
            self._pressed_mods.discard(MODIFIER_KEYS[key])
            if not self._pressed_mods and self._mods_seen:
                # all modifiers released without another key: a modifier-only hotkey
                self._finish(format_hotkey(self._mods_seen))
