# meikipop/hook/manager.py
"""
Decides which game to hook and which of its text streams is the one on the screen.

A game has many streams (names, menus, the backlog, the dialogue). Every OCR result is compared with
them, and the stream with two matching lines wins. The choice is saved per game. OCR still finds the
character under the mouse; `resolve` then gives the same place in the hooked line.
"""
import logging
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from meikipop.hook import setup
from meikipop.hook.games import Game, GameStore, HOOK, OCR_ONLY, UNSET, game_key
from meikipop.hook.helper import Helper
from meikipop.hook.matching import (MATCH_SCORE, MIN_LINE_LENGTH, FoldedText, best_score, find_in_lines,
                                    has_target_text, score)
from meikipop.hook.textclean import clean
from meikipop.utils import foreground_app

logger = logging.getLogger(__name__)

LINES_TO_CHOOSE = 2
# After this many different texts on the screen that the chosen stream did not give, search again.
MISSES_TO_SEARCH = 4
# Without a match for this long, also hook the text functions of Windows.
PC_HOOKS_AFTER_S = 20
KEPT_LINES = 50
MAX_STREAMS = 400
MAX_CRASHES, CRASH_WINDOW_S = 3, 120
CODEPAGES = {'japanese': 932, 'chinese': 936}

NOT_GAMES = {'explorer.exe', 'searchhost.exe', 'startmenuexperiencehost.exe', 'shellexperiencehost.exe',
             'applicationframehost.exe', 'taskmgr.exe', 'lockapp.exe', 'dwm.exe'}
# Hooking these can get an account banned.
ANTI_CHEAT_FOLDERS = {'easyanticheat', 'easyanticheat_eos', 'battleye', 'gameguard', 'anticheatexpert', 'xigncode'}
ANTI_CHEAT_GAMES = {'league of legends.exe', 'leagueclient.exe', 'leagueclientux.exe',
                    'valorant-win64-shipping.exe', 'genshinimpact.exe', 'yuanshen.exe', 'starrail.exe',
                    'zenlesszonezero.exe'}

# States of a session
CONNECTING, SEARCHING, READING, FAILED = 'connecting', 'searching', 'reading', 'failed'

Identity = Tuple[str, int, int]


def _identity(code: str, ctx: int, ctx2: int) -> Identity:
    # Only the low part of the addresses is the same each time the game starts.
    return code, ctx & 0xFFFF, ctx2 & 0xFFFF


@dataclass
class Stream:
    identity: Identity
    name: str
    from_pc_hooks: bool = False
    lines: deque = field(default_factory=lambda: deque(maxlen=KEPT_LINES))  # newest first
    count: int = 0
    last_line_at: float = 0.0
    matched: List[FoldedText] = field(default_factory=list)
    matched_score: float = 0.0
    count_at_first_match: int = 0

    def reset_matches(self):
        self.matched, self.matched_score = [], 0.0

    def note_match(self, line: FoldedText, value: float):
        if any(score(line, known) >= 0.9 or line.text.startswith(known.text) or known.text.startswith(line.text)
               for known in self.matched):
            return  # the same line again
        if not self.matched:
            self.count_at_first_match = self.count
        self.matched.append(line)
        self.matched_score += value

    @property
    def rank(self):
        """The best match first. On a tie, the stream with the fewest other lines."""
        average = self.matched_score / max(1, len(self.matched))
        return round(average, 1), len(self.matched) / max(1, self.count - self.count_at_first_match + 1)


@dataclass
class Session:
    path: str
    pids: List[int]
    state: str = CONNECTING
    error: str = ''
    connected: set = field(default_factory=set)
    connected_at: float = 0.0
    streams: Dict[Identity, Stream] = field(default_factory=dict)
    selected: Optional[Identity] = None
    chosen_by_user: bool = False
    misses: int = 0
    first_miss_at: float = 0.0
    last_seen: Optional[FoldedText] = None
    texts_compared: int = 0
    pc_hooks: bool = False

    @property
    def stream(self) -> Optional[Stream]:
        return self.streams.get(self.selected) if self.selected else None


@dataclass(frozen=True)
class StreamView:
    """What the "Wrong text?" window shows about a stream."""
    identity: Identity
    name: str
    text: str
    count: int
    matches: int
    selected: bool


class HookManager(threading.Thread):
    def __init__(self, store: GameStore, folder: Callable[[], str], enabled: Callable[[], bool],
                 language: Callable[[], str], platform=foreground_app, make_helper=Helper):
        super().__init__(daemon=True, name="HookManager")
        self.store = store
        self._folder, self._enabled, self._language = folder, enabled, language
        self._platform, self._make_helper = platform, make_helper
        self._lock = threading.RLock()
        self._sessions: Dict[str, Session] = {}
        self._helper: Optional[Helper] = None
        self._crashes: List[float] = []
        self._running = True
        self._wake = threading.Event()
        self.focused: Optional[foreground_app.ForegroundWindow] = None
        self.last_game_window: Optional[foreground_app.ForegroundWindow] = None

        # Set by the GUI and the counter. They are called from threads of this module.
        self.on_change: Callable[[], None] = lambda: None
        self.on_message: Callable[[str, bool], None] = lambda text, is_warning: None
        self.on_line: Callable[[str, str], None] = lambda path, line: None

    # ── the loop: focus, automatic hooks, and closed games ───────────────────
    def run(self):
        while self._running:
            try:
                self.step()
            except Exception:
                logger.exception("The hook manager failed. Continuing...")
            self._wake.wait(0.5)
            self._wake.clear()

    def step(self):
        window = self._platform.get_foreground_window()
        if window and window.pid != os.getpid():  # our own windows do not take the game away
            self.focused = window
            if window.name.casefold() not in NOT_GAMES:
                self.last_game_window = window
            game = self.store.get(window.path)
            if game and game.mode == HOOK and self._enabled() and setup.is_ready(self._folder()):
                with self._lock:
                    session = self._sessions.get(game_key(window.path))
                    is_new = session is None or window.pid not in session.pids
                if is_new:
                    self._start(game)
        elif not window:
            self.focused = None
        with self._lock:
            sessions = list(self._sessions.values())
        for session in sessions:
            if session.state == FAILED and not self._platform.list_process_ids(session.path):
                self._end(session)

    def stop(self):
        self._running = False
        self._wake.set()
        with self._lock:
            helper, self._helper = self._helper, None
        if helper:
            helper.close(wait=2.0)

    # ── hooking ──────────────────────────────────────────────────────────────
    def hook_focused(self):
        """The hotkey and the tray: hook the game that has, or just had, the focus."""
        window = self.last_game_window
        current = self._platform.get_foreground_window()
        if current and current.pid != os.getpid() and current.name.casefold() not in NOT_GAMES:
            window = current
        if not window:
            self.on_message("No game has the focus. Click the game first.", True)
            return
        game = self.store.get(window.path) or Game(window.path)
        if not setup.is_ready(self._folder()):
            self.on_message("LunaHook is not set up yet. Open Settings → Games.", True)
            return
        if not self._enabled():
            self.on_message("Reading text from games is off. Turn it on in Settings → Games.", True)
            return
        if game.mode == OCR_ONLY:
            self.on_message(f"{game.name} is set to OCR only, so it was not hooked.", True)
            return
        with self._lock:
            session = self._sessions.get(game_key(window.path))
            is_open = session is not None and session.state != FAILED and window.pid in session.pids
        if is_open:
            self.on_message(self.status(window.path), False)
            return
        self._start(self.store.update(window.path, mode=HOOK))

    @staticmethod
    def _has_anti_cheat(path: str) -> bool:
        if os.path.basename(path).casefold() in ANTI_CHEAT_GAMES:
            return True
        folder = os.path.dirname(path)
        for place in (folder, os.path.dirname(folder)):
            try:
                if any(name.casefold() in ANTI_CHEAT_FOLDERS for name in os.listdir(place)):
                    return True
            except OSError:
                pass
        return False

    def _start(self, game: Game):
        if self._has_anti_cheat(game.path):
            self.store.update(game.path, mode=OCR_ONLY, stream=None)
            self.on_message(f"{game.name} uses anti-cheat. Hooking it could get your account banned, "
                            f"so meikipop set it to OCR only.", True)
            self.on_change()
            return
        pids = self._platform.list_process_ids(game.path)
        if not pids:
            return
        with self._lock:
            old = self._sessions.get(game_key(game.path))
            session = Session(game.path, pids, chosen_by_user=game.chosen_by_user)
            if old is not None and old.connected:  # a game that opened a second process
                session = old
                session.pids = pids
            elif game.stream:
                session.selected = _identity(game.stream['code'], game.stream['ctx'], game.stream['ctx2'])
            self._sessions[game_key(game.path)] = session
            self._crashes = [t for t in self._crashes if time.monotonic() - t < CRASH_WINDOW_S]
            if len(self._crashes) >= MAX_CRASHES:
                self._fail(session, "LunaHook stopped several times, so meikipop uses OCR for now.")
                return
            helper = self._ensure_helper()
        logger.info(f"Hooking {game.name} (process {', '.join(map(str, pids))}).")
        if helper:
            helper.send("hook", pids=pids)
        self.on_change()

    def _ensure_helper(self) -> Optional[Helper]:
        if self._helper is None:
            try:
                self._helper = self._make_helper(self._folder(), self._on_event, self._on_exit)
            except OSError as e:
                for session in self._sessions.values():
                    self._fail(session, f"The LunaHook helper did not start: {e}")
                return None
            self._helper.send("settings", codepage=CODEPAGES.get(self._language(), 932))
        return self._helper

    def _fail(self, session: Session, error: str):
        if session.state != FAILED or session.error != error:
            session.state, session.error = FAILED, error
            logger.warning(f"{os.path.basename(session.path)}: {error}")
            self.on_message(error, True)
        self.on_change()

    def _end(self, session: Session):
        with self._lock:
            if self._sessions.get(game_key(session.path)) is session:
                del self._sessions[game_key(session.path)]
        self.on_change()

    def _session_of(self, pid: int) -> Optional[Session]:
        return next((s for s in self._sessions.values() if pid in s.pids), None)

    # ── messages of the helper ───────────────────────────────────────────────
    def _on_event(self, helper: Helper, message: dict):
        if helper is not self._helper:
            return
        event = message.get("event")
        if event == "text":
            self._on_text(message)
        elif event == "connected":
            with self._lock:
                session = self._session_of(message["pid"])
                if session is None:
                    return
                session.connected.add(message["pid"])
                session.connected_at = time.monotonic()
                session.state = READING if session.selected else SEARCHING
                game = self.store.get(session.path)
                if game and game.needs_pc_hooks:
                    self._insert_pc_hooks(session)
            logger.info(f"{os.path.basename(session.path)} is hooked.")
            if not session.selected:
                self.on_message(f"{os.path.basename(session.path)} is hooked. Read on with the mouse over the "
                                f"text: meikipop finds the right text after two lines.", False)
            self.on_change()
        elif event == "disconnected":
            with self._lock:
                session = self._session_of(message["pid"])
                if session is None:
                    return
                session.connected.discard(message["pid"])
                session.pids = [pid for pid in session.pids if pid != message["pid"]]
                is_closed = not session.pids
            if is_closed:
                self._end(session)
        elif event == "inject_failed":
            with self._lock:
                session = self._session_of(message["pid"])
                if session is None or session.connected:
                    return  # another process of the same game works
                name = os.path.basename(session.path)
                reasons = {
                    'denied': f"{name} did not allow the hook. If the game runs as administrator, start meikipop "
                              f"as administrator too. meikipop uses OCR until then.",
                    'gone': f"{name} closed before meikipop could hook it.",
                }
                self._fail(session, reasons.get(message.get("reason"),
                                                f"{name} could not be hooked. An antivirus program may block "
                                                f"LunaHook. meikipop uses OCR."))
        elif event == "fatal":
            logger.error(f"LunaHook did not load: {message.get('reason')}")
        elif event == "log":
            logger.log(logging.WARNING if message.get("warning") else logging.DEBUG, f"LunaHook: {message['text']}")
        elif event == "engine":
            logger.info(f"LunaHook found the engine: {message['text']}")

    def _on_exit(self, helper: Helper):
        with self._lock:
            if helper is not self._helper:
                return
            self._helper = None
            if helper.closing or not self._running:
                return
            now = time.monotonic()
            self._crashes = [t for t in self._crashes if now - t < CRASH_WINDOW_S] + [now]
            sessions = [s for s in self._sessions.values() if s.state != FAILED]
            logger.warning("The LunaHook helper stopped. The app goes on with OCR.")
            if len(self._crashes) >= MAX_CRASHES:
                for session in sessions:
                    session.connected.clear()
                    self._fail(session, "LunaHook stopped several times, so meikipop uses OCR for now.")
                return
            for session in sessions:
                session.connected.clear()
                session.state = CONNECTING
                session.pc_hooks = False
            new_helper = self._ensure_helper() if sessions else None
        for session in sessions:
            if new_helper:
                new_helper.send("hook", pids=session.pids)
        self.on_change()

    def _on_text(self, message: dict):
        text = clean(message["text"])
        if not has_target_text(text):
            return
        folded = FoldedText.of(text)
        with self._lock:
            session = self._session_of(message["pid"])
            if session is None:
                return
            identity = _identity(message["code"], message["ctx"], message["ctx2"])
            stream = session.streams.get(identity)
            if stream is None:
                if len(session.streams) >= MAX_STREAMS and identity != session.selected:
                    return
                stream = session.streams[identity] = Stream(identity, message["name"], session.pc_hooks)
            if stream.lines and stream.lines[0].original == text:
                return
            if stream.lines and folded.text.startswith(stream.lines[0].text) and stream.lines[0].text:
                stream.lines[0] = folded  # the same line, now longer
            else:
                stream.lines.appendleft(folded)
                stream.count += 1
            stream.last_line_at = time.monotonic()
            is_selected = identity == session.selected
        if is_selected:
            self.on_line(session.path, text)

    # ── choosing the stream ──────────────────────────────────────────────────
    def _active_session(self) -> Optional[Session]:
        window = self.focused
        session = self._sessions.get(game_key(window.path)) if window else None
        return session if session and session.connected else None

    def on_ocr(self, texts: List[str]):
        """Compares the text on the screen with the streams of the focused game."""
        seen = [FoldedText.of(text) for text in texts if has_target_text(text)]
        seen = [text for text in seen if len(text.text) >= MIN_LINE_LENGTH]
        if not seen:
            return
        chosen = None
        with self._lock:
            session = self._active_session()
            if session is None:
                return
            main_text = max(seen, key=lambda text: len(text.text))
            is_new_text = session.last_seen is None or score(session.last_seen, main_text) < MATCH_SCORE
            if is_new_text:
                session.last_seen = main_text
                session.texts_compared += 1

            current = session.stream
            if current and any(best_score(line, seen) >= MATCH_SCORE for line in list(current.lines)[:3]):
                session.misses = 0
                if session.state != READING:
                    session.state = READING
                    self.on_change()
                return
            if session.selected and is_new_text:
                if session.misses == 0:
                    session.first_miss_at = time.monotonic()
                session.misses += 1
            if session.selected and session.misses < MISSES_TO_SEARCH:
                return
            if session.chosen_by_user and current and current.last_line_at > session.first_miss_at:
                return  # the user chose this stream and it still gives text
            if session.state != SEARCHING:
                logger.info(f"{os.path.basename(session.path)}: the saved text went silent, searching again.")
                session.state = SEARCHING
                self.on_change()

            for stream in session.streams.values():
                values = [(best_score(line, seen), line) for line in list(stream.lines)[:3]]
                value, line = max(values, key=lambda v: v[0], default=(0.0, None))
                if value >= MATCH_SCORE:
                    stream.note_match(line, value)
            ready = [s for s in session.streams.values() if len(s.matched) >= LINES_TO_CHOOSE]
            if ready:
                chosen = max(ready, key=lambda s: s.rank)
            elif (not session.pc_hooks and session.texts_compared >= MISSES_TO_SEARCH
                  and time.monotonic() - session.connected_at > PC_HOOKS_AFTER_S
                  and not any(s.matched for s in session.streams.values())):
                self._insert_pc_hooks(session)
        if chosen:
            self._choose(session, chosen, by_user=False)

    def _insert_pc_hooks(self, session: Session):
        session.pc_hooks = True
        if self._helper:
            logger.info(f"{os.path.basename(session.path)}: also hooking the text functions of Windows.")
            for pid in session.connected:
                self._helper.send("pc_hooks", pid=pid)

    def _choose(self, session: Session, stream: Stream, by_user: bool):
        with self._lock:
            is_same = session.selected == stream.identity
            matched = list(stream.matched)
            session.selected = stream.identity
            session.chosen_by_user = by_user
            session.state, session.misses = READING, 0
            session.last_seen = None
            for other in session.streams.values():
                other.reset_matches()
            code, ctx, ctx2 = stream.identity
            game = self.store.get(session.path)
            if game is None or game.mode != HOOK:
                return
            needs_pc_hooks = game.needs_pc_hooks if is_same else stream.from_pc_hooks
            self.store.update(session.path, chosen_by_user=by_user, needs_pc_hooks=needs_pc_hooks,
                              stream={'code': code, 'ctx': ctx, 'ctx2': ctx2, 'name': stream.name})
        logger.info(f"{os.path.basename(session.path)}: reading the text of '{stream.name}'.")
        if not is_same:
            if not by_user:
                self.on_message(f"Reading text straight from {os.path.basename(session.path)}.", False)
            # The lines that led to this choice were read too.
            for line in matched or list(stream.lines)[:1]:
                self.on_line(session.path, line.original)
        self.on_change()

    # ── lookups ──────────────────────────────────────────────────────────────
    def resolve(self, seen_text: str, index: int) -> Optional[Tuple[str, int]]:
        """The hooked line at the character `index` of an OCR text, with the place in it, or None."""
        with self._lock:
            session = self._active_session()
            stream = session.stream if session else None
            lines = list(stream.lines) if stream else []
        found = find_in_lines(seen_text, index, lines) if lines else None
        if found is None:
            return None
        text, position = found[0].original, found[1]
        return text.replace('\n', ''), position - text.count('\n', 0, position)

    # ── for the windows of the app ───────────────────────────────────────────
    def current_path(self) -> Optional[str]:
        """The hooked game that has or last had the focus."""
        window = self.last_game_window
        with self._lock:
            if window and game_key(window.path) in self._sessions:
                return window.path
            return next((s.path for s in self._sessions.values()), None)

    def status(self, path: Optional[str]) -> str:
        if not path:
            return "No game"
        name = os.path.basename(path)
        with self._lock:
            session = self._sessions.get(game_key(path))
            if session is None:
                game = self.store.get(path)
                return f"{name}: OCR only" if game and game.mode == OCR_ONLY else f"{name}: OCR"
            if session.state == FAILED:
                return f"{name}: OCR ({session.error})"
            if session.state == READING and session.stream is None:
                return f"{name}: hooked, waiting for text"
            return {CONNECTING: f"{name}: hooking…", SEARCHING: f"{name}: looking for the right text",
                    READING: f"{name}: reading hooked text"}[session.state]

    def is_reading(self, path: Optional[str]) -> bool:
        """Whether the hook gives the text of this game now, so OCR need not count its characters."""
        with self._lock:
            session = self._sessions.get(game_key(path)) if path else None
            return bool(session and session.connected and session.state == READING and session.stream)

    def streams(self, path: str) -> List[StreamView]:
        with self._lock:
            session = self._sessions.get(game_key(path))
            if session is None:
                return []
            seen = [session.last_seen] if session.last_seen else []
            views = [StreamView(s.identity, s.name, s.lines[0].original if s.lines else '', s.count,
                                round(100 * max((best_score(line, seen) for line in list(s.lines)[:3]), default=0)),
                                s.identity == session.selected)
                     for s in session.streams.values()]
        return sorted(views, key=lambda v: (not v.selected, -v.matches, -v.count))

    def choose_stream(self, path: str, identity: Identity):
        with self._lock:
            session = self._sessions.get(game_key(path))
            stream = session.streams.get(identity) if session else None
        if stream:
            self._choose(session, stream, by_user=True)

    def search_again(self, path: str):
        with self._lock:
            session = self._sessions.get(game_key(path))
            if session is None:
                return
            session.selected, session.chosen_by_user, session.last_seen = None, False, None
            session.state, session.misses = SEARCHING, 0
            for stream in session.streams.values():
                stream.reset_matches()
            self.store.update(path, stream=None, chosen_by_user=False)
        self.on_change()

    def unhook(self, path: str):
        with self._lock:
            session = self._sessions.pop(game_key(path), None)
            if session and self._helper:
                for pid in session.pids:
                    self._helper.send("detach", pid=pid)
        self.on_change()

    def forget(self, path: str):
        """Removes the saved text of a game and stops hooking it when it starts."""
        self.store.update(path, mode=UNSET, stream=None, chosen_by_user=False, needs_pc_hooks=False)
        self.unhook(path)

    def set_ocr_only(self, path: str, ocr_only: bool):
        if ocr_only:
            self.store.update(path, mode=OCR_ONLY, stream=None, chosen_by_user=False, needs_pc_hooks=False)
            self.unhook(path)
        else:
            self.store.update(path, mode=UNSET)
            self.on_change()

    def restart(self):
        """After a new setup, a new language, or a change in the settings."""
        with self._lock:
            helper, self._helper = self._helper, None
            self._sessions.clear()
            self._crashes.clear()
        if helper:
            helper.close()
        self.on_change()
        self._wake.set()
