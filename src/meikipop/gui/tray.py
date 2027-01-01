# meikipop/gui/tray.py
import os

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QIcon, QAction, QActionGroup
from PyQt6.QtWidgets import QSystemTrayIcon, QMenu, QApplication

from meikipop.config.config import APP_NAME, config, IS_WINDOWS, LANGUAGES
from meikipop.anki.maker import CardMaker
from meikipop.gui.settings_dialog import SettingsDialog
from meikipop.gui.audio import AUDIO_MODES
from meikipop.gui.hook_picker import HookPicker
from meikipop.gui.region_selector import RegionSelector
from meikipop.hook.games import OCR_ONLY
from meikipop.ocr.ocr import OcrProcessor
from meikipop.utils.paths import paths


class TrayIcon(QSystemTrayIcon):
    # emitted from the dictionary reload thread: (success, loaded dictionary titles)
    dictionaries_reloaded = pyqtSignal(bool, list)
    # emitted from the input thread when the language hotkey is pressed
    language_hotkey_pressed = pyqtSignal()
    # emitted from the threads of the hook manager: text, is a warning
    hook_message = pyqtSignal(str, bool)
    # emitted from the input thread when the Anki hotkey is pressed
    anki_hotkey_pressed = pyqtSignal()

    def __init__(self, screen_manager, ocr_processor: OcrProcessor, popup_window, input_loop, lookup, reading,
                 parent=None):
        # Resolve icon paths using
        icon_path = paths.get_resource_path('icon.ico')
        icon_inactive_path = paths.get_resource_path('icon.inactive.ico')

        if os.path.exists(icon_path):
            self.icon = QIcon(icon_path)
            self.icon_inactive = QIcon(icon_inactive_path)
        else:
            # print(f"Warning: Custom icon not found at '{icon_path}'. Using default.")
            from PyQt6.QtWidgets import QStyle
            self.icon = QIcon(QApplication.style().standardIcon(
                QStyle.StandardPixmap.SP_ComputerIcon
            ))
            self.icon_inactive = self.icon
        super().__init__(self.icon, parent)

        self.screen_manager = screen_manager
        self.ocr_processor = ocr_processor
        self.popup_window = popup_window
        self.input_loop = input_loop
        self.lookup = lookup
        self.reading = reading
        self.hook_picker = None
        self.scan_area_actions = []

        self.menu = QMenu()

        # Settings Action
        self.menu.addAction("Settings").triggered.connect(self.show_settings)

        # Language Selection
        language_menu = self.menu.addMenu("Language")
        self.language_action_group = QActionGroup(self)
        self.language_action_group.setExclusive(True)
        self.language_action_group.triggered.connect(self._on_language_selected)
        for key, name in LANGUAGES.items():
            action = language_menu.addAction(name)
            action.setCheckable(True)
            action.setData(key)
            action.setChecked(key == config.language)
            self.language_action_group.addAction(action)
        self.dictionaries_reloaded.connect(self._on_dictionaries_reloaded)
        language_menu.addSeparator()
        self.switch_language_action = language_menu.addAction("Switch to Next Language")
        self.switch_language_action.triggered.connect(self.cycle_language)
        self._update_language_hotkey_hint()
        self.language_hotkey_pressed.connect(self.cycle_language)
        self.input_loop.on_language_hotkey = self.language_hotkey_pressed.emit

        # Anki
        self.cards = CardMaker(popup_window.audio, self)
        self.cards.message.connect(lambda text, is_warning: self.showMessage(
            APP_NAME, text, QSystemTrayIcon.MessageIcon.Warning if is_warning
            else QSystemTrayIcon.MessageIcon.Information, 5000 if is_warning else 2000))
        self.anki_hotkey_pressed.connect(lambda: self.cards.add(*self.popup_window.last_word()))
        self.input_loop.on_anki_hotkey = self.anki_hotkey_pressed.emit

        # Word Audio
        audio_menu = self.menu.addMenu("Word Audio")
        self.audio_action_group = QActionGroup(self)
        self.audio_action_group.setExclusive(True)
        self.audio_action_group.triggered.connect(self._on_audio_mode_selected)
        for key, name in AUDIO_MODES.items():
            action = audio_menu.addAction(name)
            action.setCheckable(True)
            action.setData(key)
            action.setChecked(key == config.audio_mode)
            self.audio_action_group.addAction(action)

        if IS_WINDOWS:
            self._add_game_menu()

        self.menu.addSeparator()

        # OCR Provider Selection
        ocr_menu = self.menu.addMenu("OCR Provider")
        self.ocr_action_group = QActionGroup(self)
        self.ocr_action_group.setExclusive(True)
        self.ocr_action_group.triggered.connect(self._on_ocr_provider_selected)

        for provider_name in self.ocr_processor.available_providers.keys():
            action = ocr_menu.addAction(provider_name)
            action.setCheckable(True)
            if provider_name == config.ocr_provider:
                action.setChecked(True)
            self.ocr_action_group.addAction(action)

        self.menu.addSeparator()

        # Scan Mode Selection
        scan_mode_menu = self.menu.addMenu("Scan Mode")
        self.scan_mode_action_group = QActionGroup(self)
        self.scan_mode_action_group.setExclusive(True)
        self.scan_mode_action_group.triggered.connect(self._on_scan_mode_selected)

        manual_action = scan_mode_menu.addAction("Manual")
        manual_action.setCheckable(True)
        manual_action.setChecked(not config.auto_scan_mode)
        self.scan_mode_action_group.addAction(manual_action)

        auto_action = scan_mode_menu.addAction("Auto")
        auto_action.setCheckable(True)
        auto_action.setChecked(config.auto_scan_mode)
        self.scan_mode_action_group.addAction(auto_action)

        # Scan Area Selection
        scan_area_menu = self.menu.addMenu("Scan Area")
        self.scan_area_action_group = QActionGroup(self)
        self.scan_area_action_group.setExclusive(True)
        self.scan_area_action_group.triggered.connect(self._on_scan_area_selected)

        region_action = scan_area_menu.addAction("Custom Region")
        region_action.setCheckable(True)
        region_action.setData('region')
        self.scan_area_action_group.addAction(region_action)
        self.scan_area_actions.append(region_action)

        for i, res in enumerate(self.screen_manager.get_screens()):
            action = scan_area_menu.addAction(f"Screen {i} ({res['width']}x{res['height']})")
            action.setCheckable(True)
            action.setData(i)
            self.scan_area_action_group.addAction(action)
            self.scan_area_actions.append(action)

        self.update_scan_area_check()

        self.menu.addSeparator()

        self.enable_action = self.menu.addAction("Pause meikipop")
        self.enable_action.setCheckable(True)
        self.enable_action.triggered.connect(self.toggle_enabled_state)
        self.activated.connect(self.on_tray_activated)

        self.menu.addSeparator()

        self.menu.addAction("Quit").triggered.connect(QApplication.instance().quit)

        self.setContextMenu(self.menu)
        self.setToolTip(f"{APP_NAME} — {LANGUAGES[config.language]}")

        self.prevent_ghost_icon_on_win()

        self.show()

    # ── games ────────────────────────────────────────────────────────────────
    def _add_game_menu(self):
        hook = self.reading.hook
        self.game_menu = self.menu.addMenu("Game")
        self.game_status_action = self.game_menu.addAction("")
        self.game_status_action.setEnabled(False)
        self.game_count_action = self.game_menu.addAction("")
        self.game_count_action.setEnabled(False)
        self.game_menu.addSeparator()
        self.hook_action = self.game_menu.addAction("")
        self.hook_action.triggered.connect(hook.hook_focused)
        self.wrong_text_action = self.game_menu.addAction("Wrong Text?…")
        self.wrong_text_action.triggered.connect(self.show_hook_picker)
        self.forget_action = self.game_menu.addAction("Forget This Game's Text")
        self.forget_action.triggered.connect(lambda: hook.forget(hook.current_path()))
        self.ocr_only_action = self.game_menu.addAction("OCR Only (for anti-cheat games)")
        self.ocr_only_action.setCheckable(True)
        self.ocr_only_action.triggered.connect(self._toggle_ocr_only)
        self.game_menu.addSeparator()
        self.draw_box_action = self.game_menu.addAction("Draw Text Box…")
        self.draw_box_action.setToolTip("For the character counter in games without a hook")
        self.draw_box_action.triggered.connect(self.draw_text_box)
        self.menu.aboutToShow.connect(self._update_game_menu)
        self._update_game_menu()

        self.hook_message.connect(lambda text, is_warning: self.showMessage(
            APP_NAME, text, QSystemTrayIcon.MessageIcon.Warning if is_warning
            else QSystemTrayIcon.MessageIcon.Information, 5000))
        hook.on_message = self.hook_message.emit
        self.input_loop.on_hook_hotkey = hook.hook_focused

    def _update_game_menu(self):
        hook, window = self.reading.hook, self.reading.hook.last_game_window
        path = window.path if window else None
        game = self.reading.games.get(path)
        self.game_status_action.setText(hook.status(path))
        count = self.reading.counts.today(path) if path else 0
        self.game_count_action.setText(f"{count:,} characters today")
        hotkey = f"\t{config.hook_hotkey}" if config.hook_hotkey else ""
        self.hook_action.setText((f"Hook {window.name}" if window else "Hook Focused Game") + hotkey)
        self.hook_action.setEnabled(window is not None)
        hooked = hook.current_path()
        self.wrong_text_action.setEnabled(hooked is not None)
        self.forget_action.setEnabled(hooked is not None)
        self.ocr_only_action.setEnabled(window is not None)
        self.ocr_only_action.setChecked(bool(game and game.mode == OCR_ONLY))
        self.draw_box_action.setEnabled(window is not None)

    def show_hook_picker(self):
        path = self.reading.hook.current_path()
        if not path:
            return
        if self.hook_picker:
            self.hook_picker.close()
        self.hook_picker = HookPicker(self.reading.hook, path)
        self.hook_picker.setWindowIcon(self.icon)
        self.hook_picker.show()
        self.hook_picker.activateWindow()

    def _toggle_ocr_only(self, checked: bool):
        window = self.reading.hook.last_game_window
        if window:
            self.reading.hook.set_ocr_only(window.path, checked)

    def draw_text_box(self):
        window = self.reading.hook.last_game_window
        if not window:
            return
        rect = RegionSelector.get_region()
        if rect is None:
            return
        if self.reading.set_box(window, (rect.x(), rect.y(), rect.width(), rect.height())):
            self.hook_message.emit(f"meikipop counts the characters in this box of {window.name} "
                                   f"when the game is not hooked.", False)
        else:
            self.hook_message.emit(f"The box is not over {window.name}. Draw it around the text of the game.", True)

    def on_tray_activated(self, reason):
        """Handles clicks on the tray icon."""
        # QSystemTrayIcon.ActivationReason.Trigger is the enum for a normal left-click.
        if reason == self.ActivationReason.Trigger:
            self.toggle_enabled_state()

    def toggle_enabled_state(self):
        """Toggles the enabled/paused state of the application."""
        self.enable_action.setChecked(config.is_enabled)
        config.is_enabled = not config.is_enabled
        if config.is_enabled:
            # App is active/unpaused
            self.setIcon(self.icon)
        else:
            # App is inactive/paused
            self.setIcon(self.icon_inactive)

    def update_scan_area_check(self):
        current_region = config.scan_region
        action_to_check = None
        for action in self.scan_area_actions:
            if str(action.data()) == str(current_region):
                action_to_check = action
                break

        if not action_to_check:
            # If no specific match is found, default to checking the 'Custom Region' action.
            action_to_check = self.scan_area_actions[0]

        action_to_check.setChecked(True)

    def _on_scan_mode_selected(self, action: QAction):
        is_auto = action.text() == "Auto"
        if is_auto != config.auto_scan_mode:
            config.auto_scan_mode = is_auto
            config.save()

    def _on_scan_area_selected(self, action: QAction):
        selected_id = action.data()
        if selected_id == 'region':
            if self.screen_manager.set_scan_region():
                if config.scan_region != 'region':
                    config.scan_region = 'region'
                    config.save()
            else:
                self.update_scan_area_check()
        else:  # It's a screen index
            index = int(selected_id)
            if str(index) != config.scan_region:
                self.screen_manager.set_scan_screen(index)
                config.scan_region = str(index)
                config.save()

    def _on_ocr_provider_selected(self, action):
        provider_name = action.text()
        if provider_name != config.ocr_provider:
            self.ocr_processor.switch_provider(provider_name)

    def _on_language_selected(self, action: QAction):
        self.switch_language(action.data())

    def switch_language(self, language: str):
        if language == config.language or language not in LANGUAGES:
            return
        config.language = language
        config.save()
        for action in self.language_action_group.actions():
            action.setChecked(action.data() == language)
        self.popup_window.reapply_settings()  # popup font is per language
        self.popup_window.forget_last_word()
        self.reload_dictionaries()
        self.reading.hook.restart()  # the text encoding of old games depends on the language

    def cycle_language(self):
        """Switch to the next language (Japanese <-> Chinese)."""
        keys = list(LANGUAGES)
        idx = keys.index(config.language) if config.language in keys else -1
        self.switch_language(keys[(idx + 1) % len(keys)])

    def _update_language_hotkey_hint(self):
        hotkey = (config.language_hotkey or '').strip()
        self.switch_language_action.setText(
            "Switch to Next Language" + (f"\t{hotkey}" if hotkey else ""))

    def _on_audio_mode_selected(self, action: QAction):
        mode = action.data()
        if mode != config.audio_mode:
            config.audio_mode = mode
            config.save()
            self.popup_window.reapply_settings()

    def reload_dictionaries(self):
        """Reload the dictionaries for config.language in the background."""
        self.setToolTip(f"{APP_NAME} — loading {LANGUAGES[config.language]} dictionaries…")
        self.lookup.reload(on_done=lambda ok, loaded: self.dictionaries_reloaded.emit(ok, loaded))

    def _on_dictionaries_reloaded(self, ok: bool, loaded: list):
        language_name = LANGUAGES.get(self.lookup.language, self.lookup.language)
        self.setToolTip(f"{APP_NAME} — {language_name}")
        if not ok:
            self.showMessage(APP_NAME, "Failed to load dictionaries. See the log for details.",
                             QSystemTrayIcon.MessageIcon.Warning)
        elif not loaded:
            self.showMessage(APP_NAME, f"{language_name}: no dictionaries enabled.\n"
                                       f"Import one in Settings → Language & Dictionaries.",
                             QSystemTrayIcon.MessageIcon.Warning)
        else:
            self.showMessage(APP_NAME, f"{language_name}: {', '.join(loaded)}",
                             QSystemTrayIcon.MessageIcon.Information, 3000)

    def reapply_settings(self):
        """Updates the tray menu's checkmarks to reflect the current config."""
        self._update_language_hotkey_hint()
        for action in self.language_action_group.actions():
            if action.data() == config.language:
                action.setChecked(True)
                break
        for action in self.audio_action_group.actions():
            if action.data() == config.audio_mode:
                action.setChecked(True)
                break

        # Update OCR Provider selection
        for action in self.ocr_action_group.actions():
            if action.text() == config.ocr_provider:
                action.setChecked(True)
                break

        # Update Scan Mode selection
        for action in self.scan_mode_action_group.actions():
            is_auto_action = action.text() == "Auto"
            if is_auto_action == config.auto_scan_mode:
                action.setChecked(True)
                break

    def show_settings(self):
        settings_dialog = SettingsDialog(self.ocr_processor, self.popup_window, self.input_loop, self.lookup, self,
                                         self.reading)
        settings_dialog.exec()

    def prevent_ghost_icon_on_win(self):
        if IS_WINDOWS:
            import ctypes
            from ctypes import wintypes
            def win_console_handler(ctrl_type):
                # 2 = CTRL_CLOSE_EVENT (Closing the console window)
                if ctrl_type == 2:
                    try:
                        self.hide()
                    except:
                        pass
                    return False
                return False

            HandlerRoutine = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
            self._win_handler_ref = HandlerRoutine(win_console_handler)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(self._win_handler_ref, True)
