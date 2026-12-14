import ctypes
import logging
import os
import sys
from ctypes import wintypes
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform.startswith("win")

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int

    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL


def _process_name_from_pid(pid: int) -> Optional[str]:
    if not IS_WINDOWS or pid <= 0:
        return None

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None

    try:
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        return os.path.basename(buffer.value)
    finally:
        kernel32.CloseHandle(handle)


def get_foreground_process_name() -> Optional[str]:
    """Return the executable name (e.g. game.exe) for the foreground window on Windows."""
    if not IS_WINDOWS:
        return None

    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return _process_name_from_pid(pid.value)


def is_target_program_focused(target_processes) -> bool:
    """Return True when the foreground window belongs to one of target_processes.

    Accepts a list of executable names, or a single string ('|' separates several).
    An empty target list is treated as unrestricted so a stale/partial config cannot
    accidentally disable scanning completely.
    """
    if isinstance(target_processes, str):
        target_processes = target_processes.split("|")
    targets = {t.strip().casefold() for t in (target_processes or ()) if t and t.strip()}
    if not targets:
        return True
    if not IS_WINDOWS:
        return True

    foreground = get_foreground_process_name()
    return bool(foreground and foreground.casefold() in targets)


def list_visible_applications() -> List[Tuple[str, str]]:
    """List visible top-level Windows applications as (process_name, window_title).

    Background/service processes are intentionally omitted because they can never receive
    foreground focus. Duplicate process names are collapsed, keeping a representative title.
    """
    if not IS_WINDOWS:
        return []

    apps = {}

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @WNDENUMPROC
    def enum_proc(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True

            title_len = user32.GetWindowTextLengthW(hwnd)
            if title_len <= 0:
                return True

            title_buffer = ctypes.create_unicode_buffer(title_len + 1)
            user32.GetWindowTextW(hwnd, title_buffer, title_len + 1)
            title = title_buffer.value.strip()
            if not title:
                return True

            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            process_name = _process_name_from_pid(pid.value)
            if process_name:
                apps.setdefault(process_name, title)
        except Exception:
            logger.debug("Could not inspect a top-level window", exc_info=True)
        return True

    user32.EnumWindows(WNDENUMPROC(enum_proc), 0)
    return sorted(apps.items(), key=lambda item: (item[0].casefold(), item[1].casefold()))
