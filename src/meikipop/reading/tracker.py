# meikipop/reading/tracker.py
"""
Sends the characters and the number of lookups to NihongoTracker on this computer.

They go to the play session that is open there. meikipop never makes a log, and it sends only numbers:
no words and no sentences.
"""
import ipaddress
import logging
import threading
import time
from typing import Callable, Dict, Optional
from urllib.parse import urlsplit

import requests
import urllib3

logger = logging.getLogger(__name__)

DEFAULT_URL = 'http://127.0.0.1:3000'
ENDPOINT = '/api/play-sessions/characters'
MAX_PER_REQUEST = 100_000  # the server refuses more
# NihongoTracker opens a session shortly after the game gets the focus. Older counts have no session.
KEEP_UNSENT_S = 120


def normal_url(text: str) -> Optional[str]:
    """The address without a path, or None. Only this computer, because the server accepts no other."""
    text = (text or '').strip().rstrip('/')
    if '://' not in text:
        text = 'http://' + text
    try:
        parts = urlsplit(text)
        host, port = parts.hostname or '', parts.port
    except ValueError:
        return None
    try:
        is_here = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_here = host == 'localhost' or host.endswith('.localhost')
    if not is_here or parts.scheme not in ('http', 'https'):
        return None
    # On Windows, "localhost" tries IPv6 first and waits two seconds.
    host = '127.0.0.1' if host == 'localhost' else f'[{host}]' if ':' in host else host
    return f"{parts.scheme}://{host}" + (f":{port}" if port else '')


class _Waiting:
    def __init__(self, now):
        self.characters = 0
        self.lookups = 0
        self.since = now


class Tracker:
    def __init__(self, enabled: Callable[[], bool], url: Callable[[], str], session=None):
        self._enabled, self._url = enabled, url
        self._lock = threading.Lock()
        self._waiting: Dict[str, _Waiting] = {}
        self._session = session or requests.Session()
        self._session.trust_env = False  # a proxy cannot reach this computer
        self.last_result = ''

    def add(self, path: str, characters: int = 0, lookups: int = 0):
        if not self._enabled() or not path:
            return
        with self._lock:
            waiting = self._waiting.setdefault(path, _Waiting(time.monotonic()))
            waiting.characters += characters
            waiting.lookups += lookups

    def send(self, timeout: float = 4.0):
        with self._lock:
            waiting, self._waiting = self._waiting, {}
        if not self._enabled():
            return
        for path, counts in waiting.items():
            if not self._post(path, counts, timeout) and time.monotonic() - counts.since < KEEP_UNSENT_S:
                with self._lock:
                    newer = self._waiting.setdefault(path, _Waiting(counts.since))
                    newer.characters += counts.characters
                    newer.lookups += counts.lookups
                    newer.since = counts.since

    def _post(self, path: str, counts: _Waiting, timeout: float) -> bool:
        """False when the counts should be sent again later."""
        url = normal_url(self._url())
        if url is None:
            self._note("The NihongoTracker address must be on this computer.")
            return True
        body = {"path": path, "characters": min(counts.characters, MAX_PER_REQUEST),
                "lookups": min(counts.lookups, MAX_PER_REQUEST)}
        try:
            response = self._session.post(url + ENDPOINT, json=body, timeout=timeout)
        except requests.ConnectionError as error:
            self._note("NihongoTracker is not open.")
            # Without a connection, nothing arrived. A connection that broke may have counted already.
            nothing_sent = bool(error.args) and isinstance(error.args[0], urllib3.exceptions.MaxRetryError)
            return not nothing_sent
        except requests.RequestException as error:
            self._note(f"NihongoTracker did not answer: {error}")
            return True
        if not response.ok:
            self._note(f"NihongoTracker refused the count (HTTP {response.status_code}).")
            return True
        try:
            added = bool(response.json().get("added"))
        except (ValueError, AttributeError):
            self._note("The program at this address is not NihongoTracker.")
            return True
        self._note("Connected. The counts go to the open play session." if added
                   else "Connected, but NihongoTracker has no open play session for this game.")
        return added

    def _note(self, text: str):
        if text != self.last_result:
            logger.info(text)
        self.last_result = text

    @staticmethod
    def test(url: str) -> str:
        """Asks the server for its open session, which changes nothing. Gives a text for the user."""
        normal = normal_url(url)
        if normal is None:
            return "✗ The address must be on this computer, such as " + DEFAULT_URL
        try:
            session = requests.Session()
            session.trust_env = False
            response = session.get(normal + '/api/play-sessions', timeout=4)
            if response.ok and isinstance(response.json(), list):
                return "✓ NihongoTracker answers."
            return f"✗ Another program answers at {normal}, not NihongoTracker."
        except ValueError:
            return f"✗ Another program answers at {normal}, not NihongoTracker."
        except requests.RequestException:
            return f"✗ Nothing answers at {normal}. Open NihongoTracker first."
