# meikipop/hook/games.py
"""What meikipop remembers about each game: how to read it, its stream, and its text box."""
import json
import logging
import ntpath
import os
import threading
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

HOOK = 'hook'  # read the text with LunaHook, and hook the game again when it starts
OCR_ONLY = 'ocr'  # never touch the process of this game
UNSET = ''


@dataclass
class Game:
    path: str
    mode: str = UNSET
    # The chosen stream: {"code", "ctx", "ctx2", "name"}. The full addresses change with each start.
    stream: Optional[dict] = None
    chosen_by_user: bool = False
    needs_pc_hooks: bool = False
    # The text box for the character counter: left, top, width, height as parts of the window.
    box: Optional[List[float]] = None

    @property
    def name(self) -> str:
        return ntpath.basename(self.path)

    @property
    def is_empty(self) -> bool:
        return self.mode == UNSET and not self.box


def game_key(path: str) -> str:
    return ntpath.normcase(path or '')


class GameStore:
    def __init__(self, file: str):
        self.file = file
        self._lock = threading.RLock()
        self._games: Dict[str, Game] = {}
        self._load()

    def _load(self):
        try:
            with open(self.file, encoding='utf-8') as f:
                known = set(Game.__dataclass_fields__)
                for item in json.load(f).get('games', []):
                    game = Game(**{k: v for k, v in item.items() if k in known})
                    self._games[game_key(game.path)] = game
        except FileNotFoundError:
            pass
        except Exception as e:
            logger.error(f"Could not read the saved games '{self.file}': {e}")
            try:
                os.replace(self.file, self.file + '.broken')  # keep it: the next save would overwrite it
            except OSError:
                pass

    def _save(self):
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        temporary = self.file + '.tmp'
        with open(temporary, 'w', encoding='utf-8') as f:
            json.dump({'version': 1, 'games': [asdict(g) for g in self._games.values()]}, f,
                      ensure_ascii=False, indent=2)
        os.replace(temporary, self.file)

    def all(self) -> List[Game]:
        with self._lock:
            return sorted((Game(**asdict(g)) for g in self._games.values()), key=lambda g: g.name.casefold())

    def get(self, path: Optional[str]) -> Optional[Game]:
        with self._lock:
            game = self._games.get(game_key(path)) if path else None
            return Game(**asdict(game)) if game else None

    def update(self, path: str, **changes) -> Game:
        with self._lock:
            game = self._games.setdefault(game_key(path), Game(path=path))
            for name, value in changes.items():
                setattr(game, name, value)
            if game.is_empty:
                del self._games[game_key(path)]
            self._save()
            return Game(**asdict(game))
