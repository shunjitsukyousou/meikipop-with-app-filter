# meikipop/anki/connect.py
"""Talks to Anki on this computer through the AnkiConnect add-on."""
from typing import Dict, List

import requests

from meikipop.reading.tracker import normal_url

DEFAULT_URL = 'http://127.0.0.1:8765'
NOT_OPEN = "Anki doesn't answer. Open Anki, and install the AnkiConnect add-on (2055492159) if you don't have it."


class AnkiError(Exception):
    """The text is for the user."""


class DuplicateNote(AnkiError):
    pass


class AnkiConnect:
    def __init__(self, url: str = DEFAULT_URL, session=None):
        self._url = normal_url(url)
        self._session = session or requests.Session()
        self._session.trust_env = False  # a proxy cannot reach this computer

    def call(self, action: str, timeout: float = 10.0, **params):
        if self._url is None:
            raise AnkiError("The Anki address must be on this computer, such as " + DEFAULT_URL)
        try:
            response = self._session.post(self._url, timeout=timeout,
                                          json={'action': action, 'version': 6, 'params': params})
            reply = response.json()
            result, error = reply['result'], reply['error']
        except requests.ConnectionError:
            raise AnkiError(NOT_OPEN) from None
        except requests.Timeout:
            raise AnkiError("Anki took too long to answer. Close any open window in Anki and try again.") from None
        except (requests.RequestException, ValueError, KeyError, TypeError):
            raise AnkiError(f"The program at {self._url} is not AnkiConnect.") from None
        if error:
            if 'duplicate' in str(error):
                raise DuplicateNote(str(error))
            raise AnkiError(f"Anki refused: {error}")
        return result

    def decks(self) -> List[str]:
        return sorted(self.call('deckNames'), key=str.casefold)

    def note_types(self) -> Dict[str, List[str]]:
        """{note type: its fields}"""
        names = sorted(self.call('modelNames'), key=str.casefold)
        # Without a version, `multi` gives the bare result of each action
        fields = self.call('multi', actions=[{'action': 'modelFieldNames', 'params': {'modelName': name}}
                                             for name in names])
        return {name: own for name, own in zip(names, fields) if isinstance(own, list)}

    def add_note(self, note: dict) -> int:
        return self.call('addNote', timeout=30.0, note=note)
