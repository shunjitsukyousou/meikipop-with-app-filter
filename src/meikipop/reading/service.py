# meikipop/reading/service.py
"""Connects the text hook, the character counter, NihongoTracker and the frequent words."""
import datetime
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, List, Optional

from meikipop.config.config import config
from meikipop.gui.magpie_manager import magpie_manager
from meikipop.hook.games import GameStore, game_key
from meikipop.hook.manager import HookManager
from meikipop.reading.counter import CharacterCounter
from meikipop.reading.lookups import LookupWatcher
from meikipop.reading.textbox import TextBoxReader, to_relative
from meikipop.reading.tracker import Tracker
from meikipop.reading.words import WordStore, sentence_at
from meikipop.utils import foreground_app
from meikipop.utils.paths import paths

logger = logging.getLogger(__name__)

STEP_S = 0.1
BOX_INTERVAL_S = 0.3
SEND_INTERVAL_S = 10
SAVE_INTERVAL_S = 15
KEPT_DAYS = 60


class DailyCounts:
    """The characters of each day and game, for the tray and the settings."""

    def __init__(self, file: str):
        self.file = file
        self._lock = threading.Lock()
        self._changed = False
        self._days = {}
        try:
            with open(file, encoding='utf-8') as f:
                self._days = {day: dict(games) for day, games in json.load(f)['days'].items()}
        except FileNotFoundError:
            pass
        except Exception as e:
            logger.warning(f"Could not read the character counts: {e}")

    def add(self, path: str, characters: int):
        with self._lock:
            games = self._days.setdefault(datetime.date.today().isoformat(), {})
            games[game_key(path)] = games.get(game_key(path), 0) + characters
            self._changed = True

    def today(self, path: Optional[str] = None) -> int:
        with self._lock:
            games = self._days.get(datetime.date.today().isoformat(), {})
            return games.get(game_key(path), 0) if path else sum(games.values())

    def save(self):
        with self._lock:
            if not self._changed:
                return
            self._days = {day: self._days[day] for day in sorted(self._days)[-KEPT_DAYS:]}
            text = json.dumps({'days': self._days}, ensure_ascii=False)
            self._changed = False
        try:
            with open(self.file + '.tmp', 'w', encoding='utf-8') as f:
                f.write(text)
            os.replace(self.file + '.tmp', self.file)
        except OSError as e:
            logger.warning(f"Could not save the character counts: {e}")


class ReadingService(threading.Thread):
    def __init__(self, shared_state, grab: Callable, scan: Callable):
        super().__init__(daemon=True, name="Reading")
        self.shared_state = shared_state
        self._grab, self._scan = grab, scan
        self.games = GameStore(os.path.join(paths.data_dir, 'games.json'))
        self.counts = DailyCounts(os.path.join(paths.data_dir, 'character_counts.json'))
        self.words = WordStore(os.path.join(paths.data_dir, 'frequent_words.sqlite3'))
        self.tracker = Tracker(lambda: config.tracker_sync, lambda: config.tracker_url)
        self.hook = HookManager(self.games, lambda: config.lunahook_dir, lambda: config.text_hook,
                                lambda: config.language)
        self.hook.on_line = self._on_hooked_line
        self.watcher = LookupWatcher(self._on_lookup, self._on_word)
        self._counter = CharacterCounter(self._on_count)
        self._counter_lock = threading.Lock()
        self._box = TextBoxReader(self.window_rect, self._grab_free, self._scan)
        self._writer = ThreadPoolExecutor(1, thread_name_prefix="FrequentWords")

    # ── threads ──────────────────────────────────────────────────────────────
    def start(self):
        self.hook.start()
        threading.Thread(target=self._read_boxes, daemon=True, name="TextBox").start()
        threading.Thread(target=self._send, daemon=True, name="TrackerSync").start()
        super().start()

    def run(self):
        last = time.monotonic()
        saved = last
        while self.shared_state.running:
            time.sleep(STEP_S)
            now = time.monotonic()
            passed, last = min(now - last, 1.0), now  # a longer step means that the computer slept
            path = self._focused_path()
            if path and config.is_enabled and config.count_characters:
                with self._counter_lock:
                    self._counter.tick(game_key(path), passed)
            if now - saved > SAVE_INTERVAL_S:
                saved = now
                self.counts.save()

    def _read_boxes(self):
        while self.shared_state.running:
            time.sleep(BOX_INTERVAL_S)
            try:
                window = self.hook.focused
                if not window or not config.is_enabled or not config.count_characters:
                    continue
                game = self.games.get(window.path)
                if not game or not game.box or not self._focused_path() or self.hook.is_reading(window.path):
                    continue
                text = self._box.read(window, window.path, game.box)
                if text:
                    self._add_line(window.path, text, from_ocr=True)
            except Exception:
                logger.exception("Reading the text box failed. Continuing...")
                time.sleep(5)

    def _send(self):
        while self.shared_state.running:
            time.sleep(SEND_INTERVAL_S)
            try:
                self.tracker.send()
            except Exception:
                logger.exception("The NihongoTracker sync failed. Continuing...")

    def stop(self):
        self.hook.stop()
        self.counts.save()
        self._writer.shutdown(wait=True)
        try:
            self.tracker.send(timeout=1.5)
        except Exception:
            logger.exception("The last NihongoTracker sync failed.")

    # ── the screen ───────────────────────────────────────────────────────────
    @staticmethod
    def window_rect(window):
        """The part of the screen that shows the game, also when Magpie enlarges it."""
        rect = foreground_app.get_client_rect(window.hwnd)
        info = getattr(magpie_manager, 'get_info', lambda: None)()
        if rect and info:
            source, shown = info["src_rect"], info["dest_rect"]
            if abs(source.left - rect[0]) < 40 and abs(source.top - rect[1]) < 60:
                return shown.left, shown.top, shown.width, shown.height
        return rect

    def _grab_free(self, rect):
        """A picture of the screen without the popup, or None while the popup is open."""
        if not self.shared_state.screen_lock.acquire(blocking=False):
            return None
        try:
            return self._grab(rect)
        finally:
            self.shared_state.screen_lock.release()

    def set_box(self, window, rect) -> bool:
        """Saves the box that the user drew over `window`. False when it is not over the game."""
        area = self.window_rect(window)
        box = to_relative(rect, area) if area else None
        if box is None:
            return False
        self.games.update(window.path, box=box)
        return True

    # ── counting ─────────────────────────────────────────────────────────────
    def _focused_path(self) -> Optional[str]:
        """The program with the focus, when it is a game that the user set up."""
        window = self.hook.focused
        return window.path if window and self.games.get(window.path) else None

    def _on_hooked_line(self, path: str, line: str):
        if config.is_enabled and config.count_characters:
            self._add_line(path, line)

    def _add_line(self, path: str, line: str, from_ocr: bool = False):
        with self._counter_lock:
            self._counter.add_line(game_key(path), line, from_ocr)

    def _on_count(self, key: str, characters: int):
        self.counts.add(key, characters)
        game = self.games.get(key)
        self.tracker.add(game.path if game else key, characters=characters)

    def _on_lookup(self):
        path = self._focused_path()
        if path:
            self.tracker.add(path, lookups=1)

    def _on_word(self, entry, hit):
        if not config.frequent_words:
            return
        word = (config.language, entry.written_form, entry.reading or '', sentence_at(hit.line, hit.index))
        self._writer.submit(self._save_word, word)

    def _save_word(self, word):
        try:
            self.words.add(*word)
        except Exception as e:
            logger.error(f"Could not save a frequent word: {e}")

    # ── OCR ──────────────────────────────────────────────────────────────────
    def on_ocr(self, paragraphs: Optional[List]):
        if paragraphs:
            self.hook.on_ocr([p.full_text for p in paragraphs])
