"""Process checks for the native tests (no psutil): is a pid still running?"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WAIT_TIMEOUT = 0x102


def alive(pid: int, wait: float = 3.0) -> bool:
    """True when `pid` still runs after waiting up to `wait` seconds for it to end."""
    if sys.platform != "win32":
        raise RuntimeError("Windows only")
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False                    # gone (or never ours)
    try:
        return k.WaitForSingleObject(handle, int(wait * 1000)) == WAIT_TIMEOUT
    finally:
        k.CloseHandle(handle)
