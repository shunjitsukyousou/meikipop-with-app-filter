# meikipop/config/config.py
import configparser
import logging
import os
import sys

from meikipop.utils.paths import paths

logger = logging.getLogger(__name__)

APP_NAME = "meikipop"
APP_VERSION = "2.0.4"
MAX_DICT_ENTRIES = 10
IS_LINUX = sys.platform.startswith('linux')
IS_WINDOWS = sys.platform.startswith('win')
IS_MACOS = sys.platform.startswith('darwin')
# todo should we use this instead?: IS_WAYLAND = IS_LINUX and bool(os.environ.get('WAYLAND_DISPLAY'))
IS_WAYLAND = IS_LINUX and os.environ.get('XDG_SESSION_TYPE', '').lower() == 'wayland'

# Force xwayland so windows can pop up in arbitary locations
if IS_WAYLAND:
    os.environ['QT_QPA_PLATFORM'] = 'xcb'

CONFIG_PATH = paths.config_path

# Supported lookup languages: config value -> display name
LANGUAGES = {
    'japanese': 'Japanese',
    'chinese': 'Simplified Chinese',
}
DEFAULT_LANGUAGE = 'japanese'

class Config:
    _instance = None

    _SCHEMA = {
        'Settings': {
            'language': DEFAULT_LANGUAGE,
            'hotkey': 'shift',
            'scan_region': 'region',
            'max_lookup_length': 25,
            'copy_lookup_to_clipboard': True,
            'open_texthooker': True,
            'import_cores': 0,  # 0: automatic
            'texthooker_url': 'https://anacreondjt.gitlab.io/texthooker.html',
            'glens_low_bandwidth': False,
            'ocr_provider': 'meikiocr (local)',
            'auto_scan_mode': True,
            'auto_scan_mode_lookups_without_hotkey': True,
            'auto_scan_interval_seconds': 0.5,
            'auto_scan_on_mouse_move': True,
            'focus_scan_only': False,
            'focus_scan_process': '',
            'magpie_compatibility': True,
            'audio_mode': 'auto',
            'audio_hotkey': 'ctrl',
            'language_hotkey': 'ctrl+alt+l' if IS_WINDOWS else '',
            'audio_source': 'kokoro',
            'audio_volume': 100,
            'kokoro_model_dir': '',
            'kokoro_voice_japanese': 'jf_alpha',
            'kokoro_voice_chinese': 'zf_xiaoxiao',
            'kokoro_speed': 1.0,
            'tts_voice_japanese': '',
            'tts_voice_chinese': '',
            'text_hook': True,
            'lunahook_dir': '',
            'hook_hotkey': 'ctrl+alt+h' if IS_WINDOWS else '',
            'count_characters': True,
            'tracker_sync': False,
            'tracker_url': 'http://127.0.0.1:3000',
            'frequent_words': False,
            'anki_url': 'http://127.0.0.1:8765',
            'anki_hotkey': 'shift+alt+a' if IS_WINDOWS else '',
            'anki_note_japanese': '',  # JSON, see anki/cards.py
            'anki_note_chinese': ''
        },
        'Theme': {
            'theme_name': 'Nazeka',
            'font_family': '',
            'font_family_chinese': '',
            'font_size_definitions': 14,
            'font_size_header': 18,
            'compact_mode': True,
            'show_all_glosses': False,
            'show_deconjugation': False,
            'show_pos': False,
            'show_tags': False,
            'show_frequency': False,
            'show_kanji': True,
            'show_examples': True,
            'show_components': True,
            'color_background': '#2E2E2E',
            'color_foreground': '#F0F0F0',
            'color_highlight_word': '#88D8FF',
            'color_highlight_reading': '#90EE90',
            'background_opacity': 245,
            'popup_position_mode': 'visual_novel_mode'
        }
    }

    def __new__(cls):
        if not cls._instance:
            cls._instance = super().__new__(cls)
            cls._instance._load()
        return cls._instance

    def _load(self):
        parser = configparser.ConfigParser()
        found = parser.read(CONFIG_PATH, encoding='utf-8')

        for section, settings in self._SCHEMA.items():
            for key, default in settings.items():
                if parser.has_option(section, key):
                    if isinstance(default, bool):
                        val = parser.getboolean(section, key)
                    elif isinstance(default, int):
                        val = parser.getint(section, key)
                    elif isinstance(default, float):
                        val = parser.getfloat(section, key)
                    else:
                        val = parser.get(section, key)
                else:
                    val = default
                setattr(self, key, val)

        if self.language not in LANGUAGES:
            logger.warning(f"Unknown language '{self.language}' in config, falling back to '{DEFAULT_LANGUAGE}'.")
            self.language = DEFAULT_LANGUAGE

        if self.audio_mode not in ('off', 'auto', 'hotkey'):
            self.audio_mode = 'auto'
        if self.audio_source not in ('kokoro', 'tts', 'jpod101'):
            self.audio_source = 'kokoro'

        self.is_enabled = True
        if found:
            logger.info(f"Configuration loaded from '{CONFIG_PATH}'.")
        else:
            logger.info(f"No configuration found at '{CONFIG_PATH}'. A new one will be created with default values.")

    # Target programs are stored in one ini value separated by '|' (a character
    # Windows file names can't contain). A single old-style value still works.
    PROCESS_SEPARATOR = '|'

    @property
    def focus_scan_processes(self) -> list:
        return [p.strip() for p in (self.focus_scan_process or '').split(self.PROCESS_SEPARATOR) if p.strip()]

    @focus_scan_processes.setter
    def focus_scan_processes(self, processes):
        seen, unique = set(), []
        for p in processes:
            p = (p or '').strip()
            if p and p.casefold() not in seen:
                seen.add(p.casefold())
                unique.append(p)
        self.focus_scan_process = self.PROCESS_SEPARATOR.join(unique)

    @property
    def active_font_family(self) -> str:
        """Popup font for the currently selected language."""
        if self.language == 'chinese':
            return self.font_family_chinese
        return self.font_family

    def save(self):
        parser = configparser.ConfigParser()
        for section, settings in self._SCHEMA.items():
            parser.add_section(section)
            for key in settings:
                val = getattr(self, key)
                parser.set(section, key, str(val).lower() if isinstance(val, bool) else str(val))

        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            parser.write(f)
        logger.info(f"Settings saved to '{CONFIG_PATH}'.")


config = Config()