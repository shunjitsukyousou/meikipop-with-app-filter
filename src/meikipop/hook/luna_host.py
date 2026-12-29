# meikipop/hook/luna_host.py
"""
The helper process that loads LunaTranslator's LunaHost DLL.

It runs apart from the app, so a crash inside the DLL ends only this process.
Nothing here may import Qt or the config: it must start fast and stay small.

Protocol: one JSON object per line, ASCII only.
  stdin  <- {"cmd": "hook", "pids": [..]}, {"cmd": "detach", "pid": n}, {"cmd": "pc_hooks", "pid": n},
            {"cmd": "settings", "codepage": n}, {"cmd": "quit"}
  stdout -> {"event": "ready" | "fatal" | "connected" | "disconnected" | "stream" | "stream_gone" |
             "text" | "log" | "engine" | "inject_failed", ...}

The app closing its end of stdin also ends the helper.
"""
import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
import time
from ctypes import (CFUNCTYPE, POINTER, Structure, c_bool, c_char_p, c_float, c_int, c_uint8, c_uint32,
                    c_uint64, c_void_p, c_wchar_p, sizeof)

# Text that arrives within this time belongs to the same line (ms). Long enough for games that draw
# one character at a time, short enough to keep skipped lines apart.
FLUSH_DELAY_MS = 200
MAX_BUFFER = 3000
MAX_HISTORY = 20000
CONNECT_TIMEOUT_S = 12
CREATE_NO_WINDOW = 0x08000000

DWORD = c_uint32


class ThreadParam(Structure):
    _fields_ = [("processId", c_uint32), ("addr", c_uint64), ("ctx", c_uint64), ("ctx2", c_uint64)]


ProcessEvent = CFUNCTYPE(None, DWORD)
StreamCreated = CFUNCTYPE(None, c_wchar_p, c_char_p, ThreadParam, c_bool)
StreamRemoved = CFUNCTYPE(None, c_wchar_p, c_char_p, ThreadParam)
OutputCallback = CFUNCTYPE(None, c_wchar_p, c_char_p, ThreadParam, c_wchar_p)
HostInfo = CFUNCTYPE(None, c_int, c_wchar_p)
HookInserted = CFUNCTYPE(None, DWORD, c_uint64, c_wchar_p)
EmbedCallback = CFUNCTYPE(None, c_wchar_p, ThreadParam)
I18NQuery = CFUNCTYPE(c_void_p, c_wchar_p)
EmuGameInfo = CFUNCTYPE(None, c_wchar_p, c_wchar_p, c_wchar_p)

INFO_CONSOLE, INFO_WARNING, INFO_EMU_WARNING, INFO_EMU_CONNECTED, INFO_ENGINE = range(5)


def _dll_directories():
    """Folders with the Visual C++ runtime that LunaHost needs, for PCs without the redistributable."""
    if getattr(sys, 'frozen', False):
        base = getattr(sys, '_MEIPASS', '')
        yield base
        yield os.path.join(base, 'PyQt6', 'Qt6', 'bin')
        return
    import importlib.util
    spec = importlib.util.find_spec('PyQt6')  # finds the folder without importing Qt
    for folder in (spec.submodule_search_locations if spec else ()):
        yield os.path.join(folder, 'Qt6', 'bin')


class LunaHost:
    def __init__(self, folder: str, emit):
        self.folder = os.path.abspath(folder)
        self.emit = emit
        self.connected = set()
        self._requested = set()

        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        # No "program stopped working" window when the DLL crashes: the app just restarts the helper.
        kernel32.SetErrorMode(0x0001 | 0x0002)
        kernel32.OpenProcess.restype = c_void_p
        kernel32.OpenProcess.argtypes = [DWORD, c_int, DWORD]
        kernel32.CloseHandle.argtypes = [c_void_p]
        kernel32.IsWow64Process.argtypes = [c_void_p, POINTER(c_int)]
        self.kernel32 = kernel32

        self._dll_dirs = [os.add_dll_directory(d) for d in _dll_directories() if os.path.isdir(d)]
        dll = ctypes.CDLL(os.path.join(self.folder, 'LunaHost64.dll'))
        dll.Luna_Start.argtypes = [ProcessEvent, ProcessEvent, StreamCreated, StreamRemoved, OutputCallback,
                                   HostInfo, HookInserted, EmbedCallback, I18NQuery, EmuGameInfo]
        dll.Luna_Settings.argtypes = [c_int, c_int, c_int, c_int, c_bool]
        dll.Luna_SettingsEx.argtypes = [DWORD, c_uint32, c_uint8, c_bool, c_wchar_p, c_uint32, c_bool, c_bool,
                                        c_bool, c_float, c_bool, c_wchar_p]
        dll.Luna_ConnectProcess.argtypes = [DWORD]
        dll.Luna_DetachProcess.argtypes = [DWORD]
        dll.Luna_CheckIfNeedInject.argtypes = [DWORD]
        dll.Luna_CheckIfNeedInject.restype = c_bool
        dll.Luna_InsertPCHooks.argtypes = [DWORD, c_int]
        for name in ('Luna_Start', 'Luna_Settings', 'Luna_SettingsEx', 'Luna_ConnectProcess',
                     'Luna_DetachProcess', 'Luna_InsertPCHooks'):
            getattr(dll, name).restype = None
        self.dll = dll

        # The DLL keeps these pointers, so Python must keep the objects.
        self._callbacks = (
            ProcessEvent(self._on_connect), ProcessEvent(self._on_disconnect),
            StreamCreated(self._on_stream), StreamRemoved(self._on_stream_gone),
            OutputCallback(self._on_text), HostInfo(self._on_info),
            HookInserted(lambda pid, address, code: None), EmbedCallback(lambda text, tp: None),
            I18NQuery(lambda text: None), EmuGameInfo(lambda game_id, title, version: None),
        )
        self.settings(932)
        dll.Luna_Start(*self._callbacks)

    # ── callbacks: they run in threads of the DLL and only queue a message ───
    @staticmethod
    def _key(code, name, tp):
        return {"pid": tp.processId, "addr": tp.addr, "ctx": tp.ctx, "ctx2": tp.ctx2, "code": code or "",
                "name": (name or b"").decode("utf-8", "replace")}

    def _on_connect(self, pid):
        self.connected.add(pid)
        self.emit({"event": "connected", "pid": pid})

    def _on_disconnect(self, pid):
        self.connected.discard(pid)
        self._requested.discard(pid)
        self.emit({"event": "disconnected", "pid": pid})

    def _on_stream(self, code, name, tp, _embeddable):
        self.emit({"event": "stream", **self._key(code, name, tp)})

    def _on_stream_gone(self, code, name, tp):
        self.emit({"event": "stream_gone", **self._key(code, name, tp)})

    def _on_text(self, code, name, tp, text):
        self.emit({"event": "text", "text": text or "", **self._key(code, name, tp)})

    def _on_info(self, kind, text):
        self.emit({"event": "engine" if kind == INFO_ENGINE else "log",
                   "warning": kind in (INFO_WARNING, INFO_EMU_WARNING), "text": text or ""})

    # ── commands ─────────────────────────────────────────────────────────────
    def settings(self, codepage: int):
        self.dll.Luna_Settings(FLUSH_DELAY_MS, codepage, MAX_BUFFER, MAX_HISTORY, False)

    def hook(self, pids):
        threading.Thread(target=self._hook, args=(list(pids),), daemon=True).start()

    def _hook(self, pids):
        for pid in pids:
            if pid in self._requested:
                continue
            self._requested.add(pid)
            try:
                self.dll.Luna_ConnectProcess(pid)
                # False when a helper that crashed had already put the hook in this game: it reconnects.
                if self.dll.Luna_CheckIfNeedInject(pid):
                    self._inject(pid)
                deadline = time.monotonic() + CONNECT_TIMEOUT_S
                while pid not in self.connected:
                    if time.monotonic() > deadline:
                        raise TimeoutError("timeout")
                    time.sleep(0.05)
                # Lets LunaHook use its second way to hook when the first one fails, as LunaTranslator does.
                self.dll.Luna_SettingsEx(pid, 2000, 2, False, "", 0, True, False, False, 1.0, True, "")
            except Exception as error:
                self._requested.discard(pid)
                self.emit({"event": "inject_failed", "pid": pid, "reason": str(error)})

    def _is_64_bit(self, pid) -> bool:
        handle = self.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            raise PermissionError("gone")
        try:
            wow64 = c_int()
            self.kernel32.IsWow64Process(handle, ctypes.byref(wow64))
            return not wow64.value
        finally:
            self.kernel32.CloseHandle(handle)

    def _inject(self, pid):
        # The rights that the injector needs. A game that runs as administrator refuses them.
        handle = self.kernel32.OpenProcess(0x0002 | 0x0400 | 0x0008 | 0x0020 | 0x0010, False, pid)
        if not handle:
            raise PermissionError("denied")
        self.kernel32.CloseHandle(handle)
        bits = 64 if self._is_64_bit(pid) else 32
        injector = os.path.join(self.folder, f"LunaSubprocess{bits}.exe")
        dll = os.path.join(self.folder, f"LunaHook{bits}.dll")
        result = subprocess.run([injector, "dllinject", str(pid), dll], creationflags=CREATE_NO_WINDOW,
                                stdin=subprocess.DEVNULL, timeout=30)
        if result.returncode != 1:
            raise OSError("inject")

    def pc_hooks(self, pid):
        """Also hook the text functions of Windows, for engines that LunaHook does not know."""
        if pid in self.connected:
            self.dll.Luna_InsertPCHooks(pid, 0)
            self.dll.Luna_InsertPCHooks(pid, 1)

    def detach(self, pid):
        if pid in self.connected:
            self.dll.Luna_DetachProcess(pid)

    def close(self):
        pids = list(self.connected)
        for pid in pids:
            self.dll.Luna_DetachProcess(pid)
        deadline = time.monotonic() + 1.0
        while self.connected and time.monotonic() < deadline:
            time.sleep(0.02)


def _take_stdout():
    """The DLL prints to stdout. Keep the real one for the protocol and give the DLL a sink."""
    protocol = os.fdopen(os.dup(1), 'wb')
    sink = os.open(os.devnull, os.O_WRONLY)
    os.dup2(sink, 1)
    os.close(sink)
    return protocol


def main(argv) -> int:
    protocol = _take_stdout()
    messages = queue.SimpleQueue()

    def write():
        while True:
            message = messages.get()
            if message is None:
                return
            try:
                protocol.write(json.dumps(message).encode('ascii') + b'\n')
                protocol.flush()
            except OSError:
                os._exit(0)  # the app is gone

    writer = threading.Thread(target=write, daemon=True)
    writer.start()

    code = 0
    try:
        if sizeof(c_void_p) != 8:
            raise OSError("LunaHook needs the 64-bit version of Python.")
        host = LunaHost(argv[0], messages.put)
        messages.put({"event": "ready"})
        for line in sys.stdin.buffer:
            command = json.loads(line)
            name = command.get("cmd")
            if name == "hook":
                host.hook(command["pids"])
            elif name == "detach":
                host.detach(command["pid"])
            elif name == "pc_hooks":
                host.pc_hooks(command["pid"])
            elif name == "settings":
                host.settings(command["codepage"])
            elif name == "quit":
                break
        host.close()
    except Exception as error:
        messages.put({"event": "fatal", "reason": f"{type(error).__name__}: {error}"})
        code = 1
    messages.put(None)
    writer.join(2)
    os._exit(code)  # threads of the DLL would keep the process alive


if __name__ == '__main__':
    main(sys.argv[1:])
