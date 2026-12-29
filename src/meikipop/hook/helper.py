# meikipop/hook/helper.py
"""Starts the helper process (luna_host.py) and passes messages to and from it."""
import json
import logging
import subprocess
import sys
import threading

logger = logging.getLogger(__name__)

HELPER_ARGUMENT = '--hook-helper'  # main.py runs the helper when it sees this


def helper_command(folder: str) -> list:
    if getattr(sys, 'frozen', False):
        return [sys.executable, HELPER_ARGUMENT, folder]
    return [sys.executable, '-m', 'meikipop.hook.luna_host', folder]


class Helper:
    """One run of the helper. `on_event(helper, message)` and `on_exit(helper)` run in its reader thread."""

    def __init__(self, folder: str, on_event, on_exit, command=None):
        self._on_event, self._on_exit = on_event, on_exit
        self._lock = threading.Lock()
        self.closing = False
        self._process = subprocess.Popen(
            command or helper_command(folder), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        threading.Thread(target=self._read, daemon=True, name="LunaHookReader").start()

    def _read(self):
        for line in self._process.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            try:
                self._on_event(self, message)
            except Exception:
                logger.exception("A message of the LunaHook helper failed.")
        self._process.wait()
        self._on_exit(self)

    def send(self, cmd: str, **values):
        try:
            with self._lock:
                self._process.stdin.write(json.dumps({"cmd": cmd, **values}).encode('ascii') + b'\n')
                self._process.stdin.flush()
        except (OSError, ValueError):
            pass  # it ended: on_exit tells the manager

    def close(self, wait: float = 3.0):
        self.closing = True
        self.send("quit")
        try:
            self._process.wait(wait)
        except subprocess.TimeoutExpired:
            self._process.kill()
