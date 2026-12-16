"""A Windows Job Object with KILL_ON_JOB_CLOSE (ctypes): the helper dies with Dictator, even when Dictator crashes.

The handle is closed by Windows when this process ends, which kills every process still in the job. There is a
short window between CreateProcess and AssignProcessToJobObject; a helper that loses its parent in it still exits
within 1 s at stdin EOF. Without a job (not Windows, or the call fails) the helper still runs and is stopped by
`sys.shutdown`, stdin EOF or kill().

Docs (learn.microsoft.com): CreateJobObjectW, SetInformationJobObject (JobObjectExtendedLimitInformation = 9),
JOBOBJECT_BASIC_LIMIT_INFORMATION / JOBOBJECT_EXTENDED_LIMIT_INFORMATION (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE =
0x2000, which needs the extended structure), AssignProcessToJobObject (PROCESS_SET_QUOTA | PROCESS_TERMINATE;
nested jobs work since Windows 8).
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Callable

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
PROCESS_SET_QUOTA = 0x0100
PROCESS_TERMINATE = 0x0001


class _BasicLimit(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),             # ULONG_PTR
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _ExtendedLimit(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimit),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.SetInformationJobObject.restype = wintypes.BOOL
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    return k


class KillOnCloseJob:
    """Created lazily on the first add(); every process added dies when close() runs or this process ends."""

    def __init__(self, log: Callable[[str], None] | None = None):
        self._log = log or (lambda _m: None)
        self._handle: int | None = None
        self._k = None
        self._failed = sys.platform != "win32"

    def _create(self) -> bool:
        if self._handle is not None:
            return True
        if self._failed:
            return False
        try:
            k = _kernel32()
            handle = k.CreateJobObjectW(None, None)
            if not handle:
                raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
            info = _ExtendedLimit()
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k.SetInformationJobObject(handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                                             ctypes.byref(info), ctypes.sizeof(info)):
                error = ctypes.get_last_error()
                k.CloseHandle(handle)
                raise OSError(error, "SetInformationJobObject failed")
        except OSError as e:
            self._failed = True
            self._log(f"no job object for the helper ({e}); it still stops at stdin EOF")
            return False
        self._k, self._handle = k, handle
        return True

    def add(self, pid: int) -> bool:
        if not self._create():
            return False
        k = self._k
        process = k.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not process:
            self._log(f"could not open the helper process for its job (error {ctypes.get_last_error()})")
            return False
        try:
            if not k.AssignProcessToJobObject(self._handle, process):
                self._log(f"could not put the helper in its job (error {ctypes.get_last_error()})")
                return False
            return True
        finally:
            k.CloseHandle(process)

    def close(self) -> None:
        """Kills whatever is still in the job."""
        handle, self._handle = self._handle, None
        if handle is not None and self._k is not None:
            self._k.CloseHandle(handle)
