# meikipop/gui/settings_dialog.py
import threading

from PyQt6.QtCore import QEvent, Qt, pyqtSignal, QObject
from PyQt6.QtGui import QColor, QIcon, QFontDatabase
from PyQt6.QtWidgets import (QFileDialog, QMessageBox, QProgressDialog, QWidget, QDialog, QFormLayout, QComboBox,
                             QSpinBox, QCheckBox, QPushButton, QColorDialog, QVBoxLayout, QHBoxLayout,
                             QGroupBox, QDialogButtonBox, QLabel, QSlider, QDoubleSpinBox,
                             QTabWidget, QSizePolicy, QFontComboBox, QListWidget, QListWidgetItem,
                             QAbstractSpinBox, QFrame, QScrollArea)

from meikipop.dictionary.lookup import Lookup
from meikipop.config.config import config, APP_NAME, APP_VERSION, IS_WINDOWS, LANGUAGES
from meikipop.gui.dictionary_manager import DictionaryManagerWidget
from meikipop.gui.anki_tab import AnkiTab
from meikipop.gui.games_tab import GamesTab
from meikipop.gui.hotkey_edit import HotkeyEdit
from meikipop.gui.audio import (AUDIO_MODES, AUDIO_SOURCES, voice_config_key, DEFAULT_KOKORO_PARENT)
from meikipop.tts import kokoro
from meikipop.dictionary.lookup import DictionaryEntry
from meikipop.gui.input import InputLoop
from meikipop.gui.popup import Popup
from meikipop.gui.words_tab import WordsTab
from meikipop.ocr.ocr import OcrProcessor
from meikipop.utils.foreground_app import list_visible_applications
from meikipop.utils.version import commit

THEMES = {
    "Nazeka": {
        "color_background": "#2E2E2E", "color_foreground": "#F0F0F0",
        "color_highlight_word": "#88D8FF", "color_highlight_reading": "#90EE90",
        "background_opacity": 245,
    },
    "Celestial Indigo": {
        "color_background": "#281E50", "color_foreground": "#EAEFF5",
        "color_highlight_word": "#D4C58A", "color_highlight_reading": "#B5A2D4",
        "background_opacity": 245,
    },
    "Neutral Slate": {
        "color_background": "#5D5C5B", "color_foreground": "#EFEBE8",
        "color_highlight_word": "#A3B8A3", "color_highlight_reading": "#A3B8A3",
        "background_opacity": 245,
    },
    "Academic": {
        "color_background": "#FDFBF7", "color_foreground": "#212121",
        "color_highlight_word": "#8C2121", "color_highlight_reading": "#005A9C",
        "background_opacity": 245,
    },
    "Custom": {}
}


class _DownloadRelay(QObject):
    """Carries progress from the download thread to the GUI thread."""
    progress = pyqtSignal(int, int)
    done = pyqtSignal(str)


class SettingsDialog(QDialog):
    def __init__(self, ocr_processor: OcrProcessor, popup_window: Popup, input_loop: InputLoop, lookup: Lookup,
                 tray_icon, reading, parent=None):
        super().__init__(parent)
        self.ocr_processor = ocr_processor
        self.popup_window = popup_window
        self.input_loop = input_loop
        self.tray_icon = tray_icon
        self.lookup = lookup
        self.reading = reading

        build = f" ({commit()})" if commit() else ""
        self.setWindowTitle(f"{APP_NAME} Settings – {APP_VERSION}{build}")
        self.setWindowIcon(QIcon("icon.ico"))
        self.setMinimumSize(480, 320)  # smaller than the content, the tabs scroll
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.setSizeGripEnabled(True)

        # Keep track of all form layouts to unify their spacing later
        self.form_layouts = []

        # Dictionary-library changes are applied immediately; language switches on Save.
        self._dicts_changed = False
        self._language_changed = False
        # Popup font is stored per language
        self._pending_fonts = {'japanese': config.font_family, 'chinese': config.font_family_chinese}
        self._font_language = config.language
        # TTS voice is stored per language too
        # Voices are stored per language and per source (system voice / Kokoro)
        self._pending_voices = {voice_config_key(lang, src): getattr(config, voice_config_key(lang, src), '')
                                for lang in LANGUAGES for src in ('tts', 'kokoro')}
        self._voice_key = None
        self._pending_model_dir = config.kokoro_model_dir

        # Main vertical layout for the Dialog
        main_layout = QVBoxLayout(self)

        # Create the Tab Widget
        self.tabs = QTabWidget()
        self._tab_scrolls = {}  # tab content -> the scroll area around it

        # ==========================================
        # TAB 1: General
        # ==========================================
        self.tab_general = QWidget()
        self.tab_general_layout = QVBoxLayout(self.tab_general)

        # --- Group 1: Core Settings ---
        core_group = QGroupBox("Core Settings")
        core_layout = QFormLayout()
        self.form_layouts.append(core_layout)

        self.ocr_provider_combo = QComboBox()
        self.ocr_provider_combo.addItems(self.ocr_processor.available_providers.keys())
        self.ocr_provider_combo.setCurrentText(config.ocr_provider)
        self.ocr_provider_combo.currentTextChanged.connect(self._update_glens_state)
        self._set_expanding(self.ocr_provider_combo)
        core_layout.addRow("OCR Provider:", self.ocr_provider_combo)

        # Google Lens specific option
        self.glens_compression_check_label = QLabel("Google Lens Compression:")
        self.glens_compression_check = QCheckBox()
        self.glens_compression_check.setChecked(config.glens_low_bandwidth)
        self.glens_compression_check.setToolTip(
            "Compresses screenshots before sending them to Google Lens\nSignificantly improves ocr latency on slow internet connections, but slightly worsens ocr accuracy and system load"
        )
        core_layout.addRow(self.glens_compression_check_label, self.glens_compression_check)

        self.max_lookup_spin = QSpinBox()
        self.max_lookup_spin.setRange(5, 100)
        self.max_lookup_spin.setValue(config.max_lookup_length)
        core_layout.addRow("Max Lookup Length:", self.max_lookup_spin)

        self.copy_clipboard_check = QCheckBox()
        self.copy_clipboard_check.setChecked(config.copy_lookup_to_clipboard)
        self.copy_clipboard_check.setToolTip("Copy the text being looked up to the clipboard whenever the popup appears.")
        core_layout.addRow("Copy Lookup to Clipboard:", self.copy_clipboard_check)

        self.open_texthooker_check = QCheckBox()
        self.open_texthooker_check.setChecked(config.open_texthooker)
        self.open_texthooker_check.setToolTip(f"Open {config.texthooker_url} in your browser when meikipop starts.")
        core_layout.addRow("Open Texthooker Page on Start:", self.open_texthooker_check)

        if IS_WINDOWS:
            self.magpie_check = QCheckBox()
            self.magpie_check.setChecked(config.magpie_compatibility)
            self.magpie_check.setToolTip("Enable transformations for compatibility with Magpie game scaler.")
            core_layout.addRow("Magpie Compatibility:", self.magpie_check)

        core_group.setLayout(core_layout)
        self.tab_general_layout.addWidget(core_group)

        # --- Group 2: Auto Scan Mode ---
        auto_group = QGroupBox("Auto Scan Mode")
        auto_layout = QFormLayout()
        self.form_layouts.append(auto_layout)

        self.auto_scan_check = QCheckBox()
        self.auto_scan_check.setChecked(config.auto_scan_mode)
        self.auto_scan_check.setToolTip(
            "Permanently ocr screen region\nImproves perceived latency, but worsens system load")
        self.auto_scan_check.toggled.connect(self._update_auto_scan_state)
        auto_layout.addRow("Enable Auto Scan:", self.auto_scan_check)

        self.auto_scan_mouse_move_check_label = QLabel("Only Scan on Mouse Move:")
        self.auto_scan_mouse_move_check = QCheckBox()
        self.auto_scan_mouse_move_check.setChecked(config.auto_scan_on_mouse_move)
        self.auto_scan_mouse_move_check.setToolTip(
            "Prevents auto ocr to occur, if mouse is not moved\nCan reduce system load, but worsen perceived latency")
        auto_layout.addRow(self.auto_scan_mouse_move_check_label, self.auto_scan_mouse_move_check)

        self.auto_scan_interval_spin_label = QLabel("Scan Interval (Cooldown):")
        self.auto_scan_interval_spin = QDoubleSpinBox()
        self.auto_scan_interval_spin.setRange(0.0, 60.0)
        self.auto_scan_interval_spin.setDecimals(1)
        self.auto_scan_interval_spin.setSingleStep(0.1)
        self.auto_scan_interval_spin.setValue(config.auto_scan_interval_seconds)
        self.auto_scan_interval_spin.setSuffix(" s")
        self.auto_scan_interval_spin.setToolTip(
            "Prevents auto ocr to occur with a high frequency\nCan reduce system load, but worsens perceived latency")
        auto_layout.addRow(self.auto_scan_interval_spin_label, self.auto_scan_interval_spin)

        self.auto_scan_no_hotkey_check_label = QLabel("Show Popup without Hotkey:")
        self.auto_scan_no_hotkey_check = QCheckBox()
        self.auto_scan_no_hotkey_check.setChecked(config.auto_scan_mode_lookups_without_hotkey)
        auto_layout.addRow(self.auto_scan_no_hotkey_check_label, self.auto_scan_no_hotkey_check)

        auto_group.setLayout(auto_layout)
        self.tab_general_layout.addWidget(auto_group)

        # --- Group 3: Foreground Application Filter ---
        focus_group = QGroupBox("Foreground Application Filter")
        focus_layout = QFormLayout()
        self.form_layouts.append(focus_layout)

        self.focus_scan_check = QCheckBox()
        self.focus_scan_check.setChecked(config.focus_scan_only)
        self.focus_scan_check.setToolTip(
            "Only capture the screen and run OCR while the selected application has keyboard focus.")
        self.focus_scan_check.toggled.connect(self._update_focus_filter_state)
        focus_layout.addRow("Scan Only When Focused:", self.focus_scan_check)

        self.focus_process_container = QWidget()
        focus_process_layout = QVBoxLayout(self.focus_process_container)
        focus_process_layout.setContentsMargins(0, 0, 0, 0)
        self.focus_process_list = QListWidget()
        self.focus_process_list.setToolTip("meikipop scans while any of these programs has focus.")
        self.focus_process_list.setMaximumHeight(110)
        self.focus_process_list.itemSelectionChanged.connect(self._update_focus_buttons)
        for name in config.focus_scan_processes:
            self.focus_process_list.addItem(name)
        focus_process_layout.addWidget(self.focus_process_list)

        add_row = QHBoxLayout()
        self.focus_process_combo = QComboBox()
        self.focus_process_combo.setEditable(True)
        self.focus_process_combo.setToolTip(
            "Choose a running application, or type an executable name such as game.exe, then click Add.")
        self.focus_process_combo.lineEdit().setPlaceholderText("Pick a running program or type game.exe")
        self.focus_process_combo.lineEdit().returnPressed.connect(self._add_focus_process)
        self._set_expanding(self.focus_process_combo)
        self.focus_add_button = QPushButton("Add")
        self.focus_add_button.clicked.connect(self._add_focus_process)
        self.focus_remove_button = QPushButton("Remove")
        self.focus_remove_button.clicked.connect(self._remove_focus_process)
        self.focus_refresh_button = QPushButton("Refresh")
        self.focus_refresh_button.setToolTip("Reload the list of running programs")
        self.focus_refresh_button.clicked.connect(self._refresh_running_apps)
        focus_process_layout.addWidget(self.focus_process_combo)
        add_row.addWidget(self.focus_add_button)
        add_row.addWidget(self.focus_remove_button)
        add_row.addStretch()
        add_row.addWidget(self.focus_refresh_button)
        focus_process_layout.addLayout(add_row)
        focus_layout.addRow("Target Programs:", self.focus_process_container)

        self._refresh_running_apps()

        focus_group.setLayout(focus_layout)
        self.tab_general_layout.addWidget(focus_group)

        # --- Group 4: Popup Behavior ---
        behavior_group = QGroupBox("Popup Behavior")
        behavior_layout = QFormLayout()
        self.form_layouts.append(behavior_layout)

        self.popup_position_combo = QComboBox()
        self.popup_position_combo.addItems(["Flip Both", "Flip Vertically", "Flip Horizontally", "Visual Novel Mode"])
        self.popup_mode_map = {
            "Flip Both": "flip_both",
            "Flip Vertically": "flip_vertically",
            "Flip Horizontally": "flip_horizontally",
            "Visual Novel Mode": "visual_novel_mode"
        }
        current_friendly_name = next(
            (k for k, v in self.popup_mode_map.items() if v == config.popup_position_mode), "Flip Vertically"
        )
        self.popup_position_combo.setCurrentText(current_friendly_name)
        self._set_expanding(self.popup_position_combo)
        behavior_layout.addRow("Position Mode:", self.popup_position_combo)

        self.compact_check = QCheckBox()
        self.compact_check.setChecked(config.compact_mode)
        behavior_layout.addRow("Compact Mode:", self.compact_check)

        behavior_group.setLayout(behavior_layout)
        self.tab_general_layout.addWidget(behavior_group)
        self.tab_general_layout.addStretch()

        # ==========================================
        # TAB 2: Popup Content
        # ==========================================
        self.tab_content = QWidget()
        self.tab_content_layout = QVBoxLayout(self.tab_content)

        # --- Group 1: Vocab Entry Content ---
        vocab_group = QGroupBox("Vocab Entry Content")
        vocab_layout = QFormLayout()
        self.form_layouts.append(vocab_layout)

        self.show_glosses_check = QCheckBox()
        self.show_glosses_check.setChecked(config.show_all_glosses)
        vocab_layout.addRow("Show All Glosses:", self.show_glosses_check)

        self.show_deconj_check = QCheckBox()
        self.show_deconj_check.setChecked(config.show_deconjugation)
        vocab_layout.addRow("Show Deconjugation:", self.show_deconj_check)

        self.show_pos_check = QCheckBox()
        self.show_pos_check.setChecked(config.show_pos)
        vocab_layout.addRow("Show Part of Speech:", self.show_pos_check)

        self.show_tags_check = QCheckBox()
        self.show_tags_check.setChecked(config.show_tags)
        vocab_layout.addRow("Show Tags:", self.show_tags_check)

        self.show_frequency_check = QCheckBox()
        self.show_frequency_check.setChecked(config.show_frequency)
        vocab_layout.addRow("Show Frequency:", self.show_frequency_check)

        vocab_group.setLayout(vocab_layout)
        self.tab_content_layout.addWidget(vocab_group)

        # --- Group 2: Kanji Entry Content ---
        kanji_group = QGroupBox("Kanji Entry Content")
        kanji_layout = QFormLayout()
        self.form_layouts.append(kanji_layout)

        self.show_kanji_check = QCheckBox()
        self.show_kanji_check.setChecked(config.show_kanji)
        self.show_kanji_check.toggled.connect(self._update_kanji_options_state)
        kanji_layout.addRow("Show Kanji Entries:", self.show_kanji_check)

        self.show_examples_check = QCheckBox()
        self.show_examples_check.setChecked(config.show_examples)
        kanji_layout.addRow("Show Examples:", self.show_examples_check)

        self.show_components_check = QCheckBox()
        self.show_components_check.setChecked(config.show_components)
        kanji_layout.addRow("Show Components:", self.show_components_check)

        kanji_group.setLayout(kanji_layout)
        self.tab_content_layout.addWidget(kanji_group)
        self.tab_content_layout.addStretch()

        # ==========================================
        # TAB 3: Popup Appearance
        # ==========================================
        self.tab_appearance = QWidget()
        self.tab_appearance_layout = QVBoxLayout(self.tab_appearance)

        # --- Group 1: Theme ---
        theme_group = QGroupBox("Theme")
        theme_layout = QFormLayout()
        self.form_layouts.append(theme_layout)

        self.theme_combo = QComboBox()
        self.theme_combo.addItems(THEMES.keys())
        self.theme_combo.setCurrentText(config.theme_name if config.theme_name in THEMES else "Custom")
        self.theme_combo.currentTextChanged.connect(self._apply_theme)
        self._set_expanding(self.theme_combo)
        theme_layout.addRow("Preset:", self.theme_combo)

        self.opacity_slider_container = QWidget()
        opacity_layout = QHBoxLayout(self.opacity_slider_container)
        opacity_layout.setContentsMargins(0, 0, 0, 0)
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(50, 255)
        self.opacity_slider.setValue(config.background_opacity)
        self.opacity_label = QLabel(f"{config.background_opacity}")
        self.opacity_label.setMinimumWidth(30)
        self.opacity_slider.valueChanged.connect(lambda val: self.opacity_label.setText(str(val)))
        self.opacity_slider.valueChanged.connect(self._mark_as_custom)
        opacity_layout.addWidget(self.opacity_slider)
        opacity_layout.addWidget(self.opacity_label)
        theme_layout.addRow("Background Opacity:", self.opacity_slider_container)

        theme_group.setLayout(theme_layout)
        self.tab_appearance_layout.addWidget(theme_group)

        # --- Group 2: Typography ---
        typo_group = QGroupBox("Typography")
        typo_layout = QFormLayout()
        self.form_layouts.append(typo_layout)

        self.font_family_combo = QFontComboBox()
        self._set_expanding(self.font_family_combo)
        self.font_family_label = QLabel()
        self._load_font_for_language(config.language)
        typo_layout.addRow(self.font_family_label, self.font_family_combo)

        self.font_size_header_spin = QSpinBox()
        self.font_size_header_spin.setRange(8, 72)
        self.font_size_header_spin.setValue(config.font_size_header)
        typo_layout.addRow("Font Size (Header):", self.font_size_header_spin)

        self.font_size_def_spin = QSpinBox()
        self.font_size_def_spin.setRange(8, 72)
        self.font_size_def_spin.setValue(config.font_size_definitions)
        typo_layout.addRow("Font Size (Definitions):", self.font_size_def_spin)

        typo_group.setLayout(typo_layout)
        self.tab_appearance_layout.addWidget(typo_group)

        # --- Group 3: Colors ---
        color_group = QGroupBox("Colors")
        color_layout = QFormLayout()
        self.form_layouts.append(color_layout)

        self.color_widgets = {}
        color_settings_map = {"Background": "color_background", "Foreground": "color_foreground",
                              "Highlight Word": "color_highlight_word", "Highlight Reading": "color_highlight_reading"}
        for name, key in color_settings_map.items():
            btn = QPushButton(getattr(config, key))
            btn.clicked.connect(lambda _, k=key, b=btn: self.pick_color(k, b))
            self.color_widgets[key] = btn
            color_layout.addRow(f"{name}:", btn)

        color_group.setLayout(color_layout)
        self.tab_appearance_layout.addWidget(color_group)
        self.tab_appearance_layout.addStretch()

        # ==========================================
        # TAB: Language & Dictionaries
        # ==========================================
        self.tab_dicts = QWidget()
        self.tab_dicts_layout = QVBoxLayout(self.tab_dicts)

        lang_group = QGroupBox("Language")
        lang_layout = QFormLayout()
        self.form_layouts.append(lang_layout)
        self.language_combo = QComboBox()
        for key, name in LANGUAGES.items():
            self.language_combo.addItem(name, key)
        self.language_combo.setCurrentIndex(max(0, self.language_combo.findData(config.language)))
        self.language_combo.setToolTip("Which language to look up. Only dictionaries of this language are loaded.")
        self._set_expanding(self.language_combo)
        self.language_combo.currentIndexChanged.connect(self._on_language_changed)
        lang_layout.addRow("Lookup Language:", self.language_combo)
        lang_group.setLayout(lang_layout)
        self.tab_dicts_layout.addWidget(lang_group)

        self.language_hint = QLabel()
        self.language_hint.setWordWrap(True)
        self.tab_dicts_layout.addWidget(self.language_hint)

        self.dict_group = QGroupBox()
        dict_layout = QVBoxLayout()
        self.dict_manager = DictionaryManagerWidget(config.language)
        self.dict_manager.changed.connect(self._on_dicts_changed)
        dict_layout.addWidget(self.dict_manager)
        note = QLabel("Dictionary changes are saved immediately. Imports are stored separately and never replace "
                      "the default dictionary.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        dict_layout.addWidget(note)
        self.dict_group.setLayout(dict_layout)
        self.tab_dicts_layout.addWidget(self.dict_group, 1)
        self._update_language_texts()

        # ==========================================
        # TAB: Audio
        # ==========================================
        self.tab_audio = QWidget()
        self.tab_audio_layout = QVBoxLayout(self.tab_audio)
        audio_group = QGroupBox("Word Audio")
        audio_layout = QFormLayout()
        self.form_layouts.append(audio_layout)

        self.audio_mode_combo = QComboBox()
        for key, name in AUDIO_MODES.items():
            self.audio_mode_combo.addItem(name, key)
        self.audio_mode_combo.setCurrentIndex(max(0, self.audio_mode_combo.findData(config.audio_mode)))
        self.audio_mode_combo.setToolTip("Automatic: speak the word as soon as the popup shows it.\n"
                                         "Hotkey: speak the word under the cursor when you press the audio hotkey.")
        self.audio_mode_combo.currentIndexChanged.connect(self._update_audio_state)
        self._set_expanding(self.audio_mode_combo)
        audio_layout.addRow("Play Audio:", self.audio_mode_combo)

        self.audio_source_label = QLabel("Audio Source:")
        self.audio_source_combo = QComboBox()
        for key, name in AUDIO_SOURCES.items():
            self.audio_source_combo.addItem(name, key)
        self.audio_source_combo.setCurrentIndex(max(0, self.audio_source_combo.findData(config.audio_source)))
        self.audio_source_combo.setToolTip(
            "Kokoro: a neural voice that runs on your CPU, Japanese and Chinese, no internet needed.\n"
            "System voice: the text-to-speech voices installed in your operating system.\n"
            "JapanesePod101: native-speaker recordings for Japanese (needs internet); "
            "other words use Kokoro.")
        self.audio_source_combo.currentIndexChanged.connect(self._on_audio_source_changed)
        self._set_expanding(self.audio_source_combo)
        audio_layout.addRow(self.audio_source_label, self.audio_source_combo)

        self.kokoro_label = QLabel("Kokoro Model:")
        self.kokoro_container = QWidget()
        kokoro_layout = QHBoxLayout(self.kokoro_container)
        kokoro_layout.setContentsMargins(0, 0, 0, 0)
        self.kokoro_status = QLabel()
        self.kokoro_status.setWordWrap(True)
        self.kokoro_folder_button = QPushButton("Choose Folder…")
        self.kokoro_folder_button.setToolTip("Use an existing kokoro-multi-lang-v1_0 folder "
                                             "(needs model.onnx, voices.bin, tokens.txt, lexicon-zh.txt).")
        self.kokoro_folder_button.clicked.connect(self._choose_kokoro_folder)
        self.kokoro_download_button = QPushButton("Download")
        self.kokoro_download_button.setToolTip("Download the Kokoro model (about 350 MB, only once).")
        self.kokoro_download_button.clicked.connect(self._download_kokoro)
        kokoro_layout.addWidget(self.kokoro_status, 1)
        kokoro_layout.addWidget(self.kokoro_folder_button)
        kokoro_layout.addWidget(self.kokoro_download_button)
        audio_layout.addRow(self.kokoro_label, self.kokoro_container)

        self.voice_label = QLabel()
        self.voice_combo = QComboBox()
        self._set_expanding(self.voice_combo)
        audio_layout.addRow(self.voice_label, self.voice_combo)

        self.kokoro_speed_label = QLabel("Speaking Speed:")
        self.kokoro_speed_spin = QDoubleSpinBox()
        self.kokoro_speed_spin.setRange(0.6, 1.4)
        self.kokoro_speed_spin.setSingleStep(0.05)
        self.kokoro_speed_spin.setDecimals(2)
        self.kokoro_speed_spin.setSuffix("×")
        self.kokoro_speed_spin.setValue(float(config.kokoro_speed))
        audio_layout.addRow(self.kokoro_speed_label, self.kokoro_speed_spin)

        self.volume_container = QWidget()
        volume_layout = QHBoxLayout(self.volume_container)
        volume_layout.setContentsMargins(0, 0, 0, 0)
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(config.audio_volume)
        self.volume_value_label = QLabel(f"{config.audio_volume}%")
        self.volume_value_label.setMinimumWidth(40)
        self.volume_slider.valueChanged.connect(lambda v: self.volume_value_label.setText(f"{v}%"))
        volume_layout.addWidget(self.volume_slider)
        volume_layout.addWidget(self.volume_value_label)
        audio_layout.addRow("Volume:", self.volume_container)

        self.audio_test_button = QPushButton("Play Sample")
        self.audio_test_button.clicked.connect(self._play_audio_sample)
        self.popup_window.audio.problem.connect(self._on_audio_problem)
        audio_layout.addRow("", self.audio_test_button)

        audio_group.setLayout(audio_layout)
        self.tab_audio_layout.addWidget(audio_group)
        self.voice_status = QLabel()
        self.voice_status.setWordWrap(True)
        self.tab_audio_layout.addWidget(self.voice_status)
        self.tab_audio_layout.addStretch()
        self._refresh_voice_combo()
        self._update_kokoro_status()

        # ==========================================
        # TAB: Hotkeys
        # ==========================================
        self.tab_hotkeys = QWidget()
        self.tab_hotkeys_layout = QVBoxLayout(self.tab_hotkeys)
        hotkey_group = QGroupBox("Hotkeys")
        hotkey_layout = QFormLayout()
        self.form_layouts.append(hotkey_layout)

        self.hotkey_combo = QComboBox()
        self.hotkey_combo.addItems(['ctrl', 'shift', 'alt', 'ctrl+shift', 'ctrl+alt', 'shift+alt', 'ctrl+shift+alt'])
        self.hotkey_combo.setCurrentText(config.hotkey)
        self.hotkey_combo.setToolTip("Hold to scan (manual mode) and show the popup.")
        self.hotkey_combo.currentTextChanged.connect(self._check_hotkey_conflicts)
        self._set_expanding(self.hotkey_combo)
        hotkey_layout.addRow("Lookup (hold):", self.hotkey_combo)

        self.language_hotkey_edit = HotkeyEdit(config.language_hotkey, allow_keys=IS_WINDOWS)
        self.language_hotkey_edit.setToolTip("Switches between Japanese and Simplified Chinese. "
                                             "Click the field and press the keys.")
        self.language_hotkey_edit.changed.connect(self._check_hotkey_conflicts)
        hotkey_layout.addRow("Switch Language:", self.language_hotkey_edit)

        self.audio_hotkey_label = QLabel("Play Word Audio:")
        self.audio_hotkey_edit = HotkeyEdit(config.audio_hotkey, allow_keys=IS_WINDOWS, allow_empty=False)
        self.audio_hotkey_edit.setToolTip("Used when Audio > Play Audio is set to 'Only with audio hotkey'. "
                                          "Press it while the popup shows a word.")
        self.audio_hotkey_edit.changed.connect(self._check_hotkey_conflicts)
        hotkey_layout.addRow(self.audio_hotkey_label, self.audio_hotkey_edit)

        self.hook_hotkey_edit = HotkeyEdit(config.hook_hotkey, allow_keys=IS_WINDOWS)
        self.hook_hotkey_edit.setToolTip("Reads the text of the focused game with LunaHook. "
                                         "Set it up under Games first.")
        self.hook_hotkey_edit.changed.connect(self._check_hotkey_conflicts)
        if IS_WINDOWS:
            hotkey_layout.addRow("Hook Focused Game:", self.hook_hotkey_edit)

        self.anki_hotkey_edit = HotkeyEdit(config.anki_hotkey, allow_keys=IS_WINDOWS)
        self.anki_hotkey_edit.setToolTip("Makes an Anki card of the word in the popup. Also works for a few seconds "
                                         "after the popup closed. Set up the deck under Anki first.")
        self.anki_hotkey_edit.changed.connect(self._check_hotkey_conflicts)
        hotkey_layout.addRow("Add to Anki:", self.anki_hotkey_edit)

        hotkey_group.setLayout(hotkey_layout)
        self.tab_hotkeys_layout.addWidget(hotkey_group)
        hint = QLabel("Click a field and press the key combination. Esc cancels, ✕ disables the hotkey."
                      + ("" if IS_WINDOWS else "\nOn this platform only ctrl / shift / alt combinations work."))
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        self.tab_hotkeys_layout.addWidget(hint)
        self.hotkey_conflict_label = QLabel()
        self.hotkey_conflict_label.setWordWrap(True)
        self.hotkey_conflict_label.setStyleSheet("color: #d9822b;")
        self.tab_hotkeys_layout.addWidget(self.hotkey_conflict_label)
        self.tab_hotkeys_layout.addStretch()
        self._check_hotkey_conflicts()

        self.tab_games = GamesTab(reading, self.form_layouts)
        self.tab_words = WordsTab(reading.words, config.language)
        self.tab_anki = AnkiTab(config.language, self.form_layouts)

        # Add tabs to main layout
        self._add_tab(self.tab_general, "General")
        self._add_tab(self.tab_hotkeys, "Hotkeys")
        self._add_tab(self.tab_dicts, "Language && Dictionaries")
        self._add_tab(self.tab_games, "Games")
        self._add_tab(self.tab_words, "Frequent Words")
        self._add_tab(self.tab_audio, "Audio")
        self._add_tab(self.tab_anki, "Anki")
        self._add_tab(self.tab_content, "Popup Content")
        self._add_tab(self.tab_appearance, "Popup Appearance")
        main_layout.addWidget(self.tabs)

        # Buttons
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save_and_accept)
        buttons.rejected.connect(self.reject)
        main_layout.addWidget(buttons)
        self.finished.connect(self._on_finished)

        # Calculate Layout Alignment
        self._finalize_layout_styling()

        # Initialize UI States
        self._update_color_buttons()
        self._update_auto_scan_state(self.auto_scan_check.isChecked())
        self._update_focus_filter_state(self.focus_scan_check.isChecked())
        self._update_glens_state(self.ocr_provider_combo.currentText())
        self._update_kanji_options_state(self.show_kanji_check.isChecked())
        self._update_audio_state()
        self._fit_to_screen()

    def _set_expanding(self, widget):
        """Helper to let a widget expand horizontally"""
        widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def _finalize_layout_styling(self):
        """ Sets all label columns to that width to align the controls perfectly"""
        max_label_width = 0

        # Pass 1: Measure largest label
        for layout in self.form_layouts:
            for i in range(layout.rowCount()):
                item = layout.itemAt(i, QFormLayout.ItemRole.LabelRole)
                if item and item.widget():
                    max_label_width = max(max_label_width, item.widget().sizeHint().width())

        # Add a little padding to be safe
        max_label_width += 5

        # Pass 2: Apply width and standard styling
        for layout in self.form_layouts:
            # Important: AllNonFixedFieldsGrow ensures combo boxes fill the space
            layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
            layout.setHorizontalSpacing(15)  # Unified gap size

            for i in range(layout.rowCount()):
                item = layout.itemAt(i, QFormLayout.ItemRole.LabelRole)
                if item and item.widget():
                    item.widget().setMinimumWidth(max_label_width)

    # ── language / dictionaries ──────────────────────────────────────────────
    def _selected_language(self):
        return self.language_combo.currentData() or config.language

    def _load_font_for_language(self, language):
        """Show the popup font configured for `language` in the font picker."""
        self.font_family_combo.blockSignals(True)
        self.font_family_combo.setWritingSystem(
            QFontDatabase.WritingSystem.SimplifiedChinese if language == 'chinese'
            else QFontDatabase.WritingSystem.Japanese)
        default_font_name = self.font().family()
        if self.font_family_combo.findText(default_font_name) == -1:
            self.font_family_combo.insertItem(0, default_font_name)
        target_font_name = self._pending_fonts.get(language) or default_font_name
        index = self.font_family_combo.findText(target_font_name)
        if index != -1:
            self.font_family_combo.setCurrentIndex(index)
        else:
            self.font_family_combo.setCurrentText(default_font_name)
        self.font_family_combo.blockSignals(False)
        self.font_family_label.setText(f"Font Family ({LANGUAGES[language]}):")
        self._font_language = language

    def _add_tab(self, content: QWidget, title: str):
        """Add a tab that scrolls when the window is smaller than its content."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(content)
        content.setAutoFillBackground(False)  # keep the background of the tab
        scroll.viewport().setAutoFillBackground(False)
        self._tab_scrolls[content] = scroll
        self.tabs.addTab(scroll, title)
        # Scrolling past a field must not change its value: it takes the wheel only once clicked.
        for kind in (QComboBox, QAbstractSpinBox, QSlider):
            for field in content.findChildren(kind):
                field.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                field.installEventFilter(self)

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.Wheel and isinstance(watched, (QComboBox, QAbstractSpinBox, QSlider))
                and not watched.hasFocus()):
            event.ignore()  # the scroll area gets it instead
            return True
        return super().eventFilter(watched, event)

    def _fit_to_screen(self):
        """Start large enough for the tallest tab, but never larger than the screen."""
        content = max(tab.sizeHint().height() for tab in self._tab_scrolls)
        around = self.sizeHint().height() - self.tabs.sizeHint().height() + self.tabs.tabBar().sizeHint().height()
        width, height = 900, content + around + 20
        screen = self.screen()
        if screen is not None:
            available = screen.availableGeometry()
            width = min(width, available.width() - 40)
            height = min(height, available.height() - 80)  # room for the title bar
        self.resize(width, height)

    def _on_language_changed(self):
        language = self._selected_language()
        # stash the font chosen for the previous language before switching the picker
        self._pending_fonts[self._font_language] = self.font_family_combo.currentFont().family()
        self._load_font_for_language(language)
        self.dict_manager.set_language(language)
        self.tab_words.set_language(language)
        self.tab_anki.set_language(language)
        self._update_language_texts()
        self._refresh_voice_combo()

    def _update_language_texts(self):
        language = self._selected_language()
        self.dict_group.setTitle(f"{LANGUAGES[language]} Dictionaries")
        if language == 'chinese':
            self.language_hint.setText(
                "Tip: meikiocr is trained on Japanese text, so Google Lens is likely to "
                "recognize simplified Chinese more reliably.")
            self.language_hint.setVisible(True)
        else:
            self.language_hint.setVisible(False)

    # ── audio ────────────────────────────────────────────────────────────────
    def _effective_model_dir(self):
        return self._pending_model_dir or f"{DEFAULT_KOKORO_PARENT}/{kokoro.MODEL_NAME}"

    def _voice_source(self):
        """Which voice list applies to the selected source and language."""
        source = self.audio_source_combo.currentData()
        if source == 'tts':
            return 'tts'
        return 'kokoro'  # Kokoro, and the Kokoro fallback of JapanesePod101

    def _refresh_voice_combo(self):
        # stash the voice picked for the list that is being replaced
        if self._voice_key is not None:
            self._pending_voices[self._voice_key] = self.voice_combo.currentData() or ''
        language = self._selected_language()
        source = self._voice_source()
        key = voice_config_key(language, source)
        self.voice_label.setText(f"Voice ({LANGUAGES[language]}):")
        self.voice_combo.clear()
        status = ""
        if source == 'kokoro':
            for vid, label in kokoro.VOICES[language].items():
                self.voice_combo.addItem(label, vid)
            wanted = self._pending_voices.get(key) or kokoro.DEFAULT_VOICES[language]
        else:
            self.voice_combo.addItem("Automatic", '')
            voices = self.popup_window.audio.available_voices(language)
            for name in voices:
                self.voice_combo.addItem(name, name)
            wanted = self._pending_voices.get(key, '')
            if not voices:
                status = (f"No {LANGUAGES[language]} system voice is installed, so this source won't play "
                          f"anything. Use the Kokoro AI voice instead.")
        idx = self.voice_combo.findData(wanted)
        if idx == -1 and wanted:  # configured voice not installed right now: keep it selectable
            self.voice_combo.addItem(f"{wanted} (not found)", wanted)
            idx = self.voice_combo.count() - 1
        self.voice_combo.setCurrentIndex(max(0, idx))
        self._voice_key = key
        self.voice_status.setText(status)
        self.voice_status.setVisible(bool(status))

    def _on_audio_source_changed(self):
        self._refresh_voice_combo()
        self._update_kokoro_status()
        self._update_audio_state()

    def _update_kokoro_status(self):
        ready = kokoro.model_ready(self._effective_model_dir())
        if ready:
            self.kokoro_status.setText("✓ Ready")
            self.kokoro_status.setToolTip(self._effective_model_dir())
        else:
            self.kokoro_status.setText("Not installed")
            self.kokoro_status.setToolTip("Download it (about 350 MB) or choose an existing "
                                          "kokoro-multi-lang-v1_0 folder.")
        self.kokoro_download_button.setText("Re-download" if ready else "Download")

    def _choose_kokoro_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose the kokoro-multi-lang-v1_0 folder",
                                                  self._pending_model_dir or "")
        if not folder:
            return
        if not kokoro.model_ready(folder):
            QMessageBox.warning(self, "Not a Kokoro Model Folder",
                                "That folder is missing some of these files:\n"
                                + "\n".join(kokoro.MODEL_FILES)
                                + "\n\nPick the kokoro-multi-lang-v1_0 folder from sherpa-onnx.")
            return
        self._pending_model_dir = folder
        self._update_kokoro_status()

    def _download_kokoro(self):
        progress = QProgressDialog("Downloading the Kokoro voice model…", "Cancel", 0, 100, self)
        progress.setWindowTitle("Kokoro Voice")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        stop = threading.Event()
        progress.canceled.connect(stop.set)

        relay = _DownloadRelay(self)
        relay.progress.connect(lambda done, total: (
            progress.setMaximum(100), progress.setValue(int(done * 100 / total)) if total else None,
            progress.setLabelText(f"Downloading the Kokoro voice model… {done / 1048576:.0f}"
                                  + (f" / {total / 1048576:.0f} MB" if total else " MB")
                                  + ("\nUnpacking…" if total and done >= total else ""))))

        def finished(error):
            progress.close()
            if error:
                if not stop.is_set():
                    QMessageBox.warning(self, "Download Failed", f"Could not download the Kokoro model:\n{error}")
                return
            self._pending_model_dir = ''  # the default location
            self._update_kokoro_status()
            QMessageBox.information(self, "Kokoro Voice", "The Kokoro voice is ready.")

        relay.done.connect(finished)

        def work():
            try:
                kokoro.download_model(DEFAULT_KOKORO_PARENT,
                                      progress=lambda d, t: relay.progress.emit(d, t), stop=stop)
                relay.done.emit("")
            except Exception as e:
                relay.done.emit(str(e))

        threading.Thread(target=work, daemon=True, name="KokoroDownload").start()
        progress.show()

    def _update_audio_state(self):
        mode = self.audio_mode_combo.currentData()
        enabled = mode != 'off'
        uses_kokoro = self.audio_source_combo.currentData() in ('kokoro', 'jpod101')
        for w in (self.audio_source_combo, self.audio_source_label, self.voice_combo, self.voice_label,
                  self.volume_container, self.audio_test_button, self.kokoro_container, self.kokoro_label,
                  self.kokoro_speed_spin, self.kokoro_speed_label):
            w.setEnabled(enabled)
        for w in (self.kokoro_container, self.kokoro_label, self.kokoro_speed_spin, self.kokoro_speed_label):
            w.setVisible(uses_kokoro)
        if hasattr(self, 'audio_hotkey_edit'):
            self.audio_hotkey_edit.setEnabled(mode == 'hotkey')
            self.audio_hotkey_label.setEnabled(mode == 'hotkey')
            self._check_hotkey_conflicts()

    def _apply_audio_values(self):
        """Copy the audio controls into config (used for Save, and temporarily for Play Sample)."""
        self._pending_voices[self._voice_key] = self.voice_combo.currentData() or ''
        config.audio_source = self.audio_source_combo.currentData()
        config.audio_volume = self.volume_slider.value()
        config.kokoro_speed = round(self.kokoro_speed_spin.value(), 2)
        config.kokoro_model_dir = self._pending_model_dir
        for key, voice in self._pending_voices.items():
            setattr(config, key, voice)

    def _play_audio_sample(self):
        language = self._selected_language()
        sample = (DictionaryEntry(id=0, written_form='日本語', reading='にほんご', senses=[], freq=0,
                                  deconjugation_process=())
                  if language == 'japanese' else
                  DictionaryEntry(id=0, written_form='你好', reading='nǐ hǎo', senses=[], freq=0,
                                  deconjugation_process=()))
        # play with the values currently shown in the dialog, without saving them
        keys = ['audio_source', 'audio_volume', 'kokoro_speed', 'kokoro_model_dir', *self._pending_voices]
        saved = {k: getattr(config, k) for k in keys}
        self._apply_audio_values()
        try:
            self.popup_window.audio.play_entry(sample, language, report=True)
        finally:
            for k, v in saved.items():
                setattr(config, k, v)

    def _on_audio_problem(self, text: str, needs_kokoro: bool):
        """The sample could not be played with the chosen source."""
        box = QMessageBox(QMessageBox.Icon.Warning, "Audio Source Not Available", text, parent=self)
        download = None
        if needs_kokoro:
            download = box.addButton("Download Kokoro (350 MB)", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if download is not None and box.clickedButton() is download:
            self._download_kokoro()

    def _on_dicts_changed(self):
        self._dicts_changed = True

    def _on_finished(self, _result):
        self.popup_window.audio.problem.disconnect(self._on_audio_problem)
        if self._language_changed:
            self.popup_window.forget_last_word()
        if self._dicts_changed or self._language_changed:
            self.tray_icon.reload_dictionaries()
        if self._language_changed:
            self.reading.hook.restart()  # the text encoding of old games depends on the language

    def _update_auto_scan_state(self, is_checked):
        """Grays out auto scan options if the main toggle is off."""
        self.auto_scan_interval_spin.setEnabled(is_checked)
        self.auto_scan_no_hotkey_check.setEnabled(is_checked)
        self.auto_scan_mouse_move_check.setEnabled(is_checked)
        self.auto_scan_interval_spin_label.setEnabled(is_checked)
        self.auto_scan_no_hotkey_check_label.setEnabled(is_checked)
        self.auto_scan_mouse_move_check_label.setEnabled(is_checked)

    def _update_focus_filter_state(self, is_checked):
        """Enable target-app controls only when foreground filtering is enabled."""
        self.focus_process_container.setEnabled(is_checked)
        self._update_focus_buttons()

    def _update_focus_buttons(self):
        self.focus_remove_button.setEnabled(bool(self.focus_process_list.selectedItems()))

    def _refresh_running_apps(self):
        """Fill the picker with running applications, keeping whatever is typed."""
        typed = self.focus_process_combo.currentText()
        self.focus_process_combo.blockSignals(True)
        self.focus_process_combo.clear()
        for process_name, window_title in list_visible_applications():
            self.focus_process_combo.addItem(f"{process_name} — {window_title}", process_name)
        self.focus_process_combo.setCurrentIndex(-1)
        self.focus_process_combo.setEditText(typed)
        self.focus_process_combo.blockSignals(False)

    def _typed_focus_process(self):
        text = self.focus_process_combo.currentText().strip()
        idx = self.focus_process_combo.findText(text)
        data = self.focus_process_combo.itemData(idx) if idx >= 0 else None
        return (data or text.split(" — ", 1)[0]).strip()

    def _focus_processes(self):
        return [self.focus_process_list.item(i).text() for i in range(self.focus_process_list.count())]

    def _add_focus_process(self):
        name = self._typed_focus_process()
        if not name:
            return
        existing = [p.casefold() for p in self._focus_processes()]
        if name.casefold() not in existing:
            self.focus_process_list.addItem(name)
        self.focus_process_combo.setCurrentIndex(-1)
        self.focus_process_combo.setEditText("")

    def _remove_focus_process(self):
        for item in self.focus_process_list.selectedItems():
            self.focus_process_list.takeItem(self.focus_process_list.row(item))
        self._update_focus_buttons()

    # ── hotkeys ──────────────────────────────────────────────────────────────
    def _check_hotkey_conflicts(self, *_):
        hotkeys = {
            "Lookup": self.hotkey_combo.currentText().strip().lower(),
            "Switch Language": self.language_hotkey_edit.hotkey().strip().lower(),
            "Play Word Audio": self.audio_hotkey_edit.hotkey().strip().lower(),
            "Hook Focused Game": self.hook_hotkey_edit.hotkey().strip().lower(),
            "Add to Anki": self.anki_hotkey_edit.hotkey().strip().lower(),
        }
        if self.audio_mode_combo.currentData() != 'hotkey':
            hotkeys.pop("Play Word Audio")
        problems = []
        names = list(hotkeys)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                if hotkeys[a] and hotkeys[a] == hotkeys[b]:
                    problems.append(f"“{a}” and “{b}” use the same keys ({hotkeys[a]}).")
        for name in ("Switch Language", "Hook Focused Game", "Add to Anki"):
            if hotkeys[name] and all(part in ('ctrl', 'shift', 'alt', 'windows') for part in hotkeys[name].split('+')):
                problems.append(f"“{name}” is only modifier keys, so it will also fire whenever you use them in "
                                f"other shortcuts. A combination with a letter is safer.")
        self.hotkey_conflict_label.setText("\n".join(problems))
        self.hotkey_conflict_label.setVisible(bool(problems))

    def _update_glens_state(self, current_provider):
        """Grays out Google Lens options if another provider is selected."""
        is_glens = "Google Lens (remote)" in current_provider
        self.glens_compression_check.setEnabled(is_glens)
        self.glens_compression_check_label.setEnabled(is_glens)

    def _update_kanji_options_state(self, is_checked):
        """Enables/Disables kanji specific sub-options."""
        self.show_examples_check.setEnabled(is_checked)
        self.show_components_check.setEnabled(is_checked)
        self.lookup.clear_cache()

    def _mark_as_custom(self):
        if self.theme_combo.currentText() != "Custom":
            self.theme_combo.setCurrentText("Custom")

    def _apply_theme(self, theme_name):
        if theme_name in THEMES and theme_name != "Custom":
            theme_data = THEMES[theme_name]
            for key, value in theme_data.items():
                setattr(config, key, value)
            self._update_color_buttons()
            self.opacity_slider.setValue(config.background_opacity)

    def _update_color_buttons(self):
        for key, btn in self.color_widgets.items():
            color_hex = getattr(config, key)
            btn.setText(color_hex)
            q_color = QColor(color_hex)
            text_color = "#000000" if q_color.lightness() > 127 else "#FFFFFF"
            btn.setStyleSheet(f"background-color: {color_hex}; color: {text_color};")

    def pick_color(self, key, btn):
        color = QColorDialog.getColor(QColor(getattr(config, key)), self)
        if color.isValid():
            setattr(config, key, color.name())
            self._update_color_buttons()
            self._mark_as_custom()

    def save_and_accept(self):
        problem = self.tab_games.problem()
        if problem:
            self.tabs.setCurrentWidget(self._tab_scrolls[self.tab_games])
            QMessageBox.warning(self, "NihongoTracker", problem)
            return
        # Update OCR Provider
        selected_provider = self.ocr_provider_combo.currentText()
        if selected_provider != config.ocr_provider:
            self.ocr_processor.switch_provider(selected_provider)

        # Update all other config values
        config.hotkey = self.hotkey_combo.currentText()
        config.glens_low_bandwidth = self.glens_compression_check.isChecked()
        config.max_lookup_length = self.max_lookup_spin.value()
        config.copy_lookup_to_clipboard = self.copy_clipboard_check.isChecked()
        config.open_texthooker = self.open_texthooker_check.isChecked()
        config.auto_scan_mode = self.auto_scan_check.isChecked()
        config.auto_scan_interval_seconds = self.auto_scan_interval_spin.value()
        config.auto_scan_mode_lookups_without_hotkey = self.auto_scan_no_hotkey_check.isChecked()
        config.auto_scan_on_mouse_move = self.auto_scan_mouse_move_check.isChecked()
        config.focus_scan_only = self.focus_scan_check.isChecked()
        self._add_focus_process()  # include a program that was typed but not added yet
        config.focus_scan_processes = self._focus_processes()

        if IS_WINDOWS:
            config.magpie_compatibility = self.magpie_check.isChecked()
        config.compact_mode = self.compact_check.isChecked()
        config.show_all_glosses = self.show_glosses_check.isChecked()
        config.show_deconjugation = self.show_deconj_check.isChecked()
        config.show_pos = self.show_pos_check.isChecked()
        config.show_tags = self.show_tags_check.isChecked()
        config.show_frequency = self.show_frequency_check.isChecked()
        config.show_kanji = self.show_kanji_check.isChecked()
        config.show_examples = self.show_examples_check.isChecked()
        config.show_components = self.show_components_check.isChecked()

        selected_friendly_name = self.popup_position_combo.currentText()
        config.popup_position_mode = self.popup_mode_map.get(selected_friendly_name, "flip_vertically")
        config.theme_name = self.theme_combo.currentText()
        config.background_opacity = self.opacity_slider.value()
        self._pending_fonts[self._font_language] = self.font_family_combo.currentFont().family()
        config.font_family = self._pending_fonts['japanese'] or ''
        config.font_family_chinese = self._pending_fonts['chinese'] or ''
        new_language = self._selected_language()
        self._language_changed = new_language != config.language
        config.language = new_language

        config.audio_mode = self.audio_mode_combo.currentData()
        config.audio_hotkey = self.audio_hotkey_edit.hotkey().strip().lower() or 'ctrl'
        config.language_hotkey = self.language_hotkey_edit.hotkey().strip().lower()
        config.hook_hotkey = self.hook_hotkey_edit.hotkey().strip().lower()
        self.tab_games.save()
        config.anki_hotkey = self.anki_hotkey_edit.hotkey().strip().lower()
        self.tab_words.save()
        self.tab_anki.save()
        self._apply_audio_values()
        if config.audio_mode != 'off' and config.audio_source in ('kokoro', 'jpod101') \
                and kokoro.model_ready(self._effective_model_dir()):
            self.popup_window.audio.preload_kokoro()
        config.font_size_header = self.font_size_header_spin.value()
        config.font_size_definitions = self.font_size_def_spin.value()
        config.save()

        # Tell the live components to re-apply settings
        self.input_loop.reapply_settings()
        self.popup_window.reapply_settings()
        self.tray_icon.reapply_settings()
        self.ocr_processor.shared_state.screenshot_trigger_event.set()

        self.accept()