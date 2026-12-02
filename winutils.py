"""Small Windows-only helpers (all safe no-ops on other systems)."""
from __future__ import annotations

import csv
import os
import subprocess
import sys
import time

IS_WIN = sys.platform == "win32"
_NO_WINDOW = 0x08000000 if IS_WIN else 0


def running_processes(names) -> set[str]:
    """Which of ``names`` (e.g. {'chrome.exe'}) are currently running."""
    wanted = {n.lower() for n in names if n}
    if not IS_WIN or not wanted:
        return set()
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                             creationflags=_NO_WINDOW, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    found = set()
    for row in csv.reader(out.splitlines()):
        if row and row[0].lower() in wanted:
            found.add(row[0].lower())
    return found


def close_processes_gracefully(names, wait_s: float = 12.0) -> set[str]:
    """Ask programs to close normally (like clicking X). NEVER force-kills.
    Returns the names that are still running afterwards."""
    if not IS_WIN:
        return set()
    for n in names:
        try:
            subprocess.run(["taskkill", "/IM", n], capture_output=True, creationflags=_NO_WINDOW, timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        if not running_processes(names):
            break
        time.sleep(0.5)
    return running_processes(names)


if IS_WIN:
    import ctypes
    from ctypes import wintypes

    class _RbInfo(ctypes.Structure):
        _pack_ = 1 if ctypes.sizeof(ctypes.c_void_p) == 4 else 8
        _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


def recycle_bin_info() -> tuple[int, int]:
    """(items, bytes) currently in the Recycle Bin."""
    if not IS_WIN:
        return 0, 0
    try:
        info = _RbInfo()
        info.cbSize = ctypes.sizeof(_RbInfo)
        fn = ctypes.windll.shell32.SHQueryRecycleBinW
        fn.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_RbInfo)]
        fn.restype = ctypes.c_long
        if fn(None, ctypes.byref(info)) == 0:
            return int(info.i64NumItems), int(info.i64Size)
    except Exception:
        pass
    return 0, 0


def empty_recycle_bin() -> bool:
    """Empty the Recycle Bin (no extra Windows prompt - the caller must already have asked)."""
    if not IS_WIN:
        return False
    try:
        fn = ctypes.windll.shell32.SHEmptyRecycleBinW
        fn.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.DWORD]
        fn.restype = ctypes.c_long
        return fn(None, None, 0x7) in (0, 1)  # NOCONFIRMATION | NOPROGRESSUI | NOSOUND; 1 = already empty
    except Exception:
        return False


def open_reset_settings() -> bool:
    """Open Windows Settings > System > Recovery (where 'Reset this PC' lives)."""
    return _open_uri("ms-settings:recovery")


def open_apps_settings() -> bool:
    return _open_uri("ms-settings:appsfeatures")


def _open_uri(uri: str) -> bool:
    if not IS_WIN:
        return False
    try:
        os.startfile(uri)  # noqa: S606 - fixed, trusted Windows URI
        return True
    except OSError:
        return False
