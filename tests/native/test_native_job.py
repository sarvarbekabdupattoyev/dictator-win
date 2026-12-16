"""dictator.native.job: the helper dies with Dictator (Job Object, KILL_ON_JOB_CLOSE)."""
from __future__ import annotations

import ctypes
import subprocess
import sys
import textwrap
import time
from ctypes import wintypes
from pathlib import Path

import pytest

from dictator.native.job import KillOnCloseJob

from .proc import alive

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Job Objects are Windows only")
SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def test_closing_the_job_kills_its_processes():
    log: list[str] = []
    job = KillOnCloseJob(log=log.append)
    child = subprocess.Popen(SLEEPER, creationflags=NO_WINDOW)
    try:
        assert job.add(child.pid), log
        assert alive(child.pid, wait=0.2)
        job.close()
        assert child.wait(5) is not None
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def test_the_job_kills_the_helper_when_the_app_process_dies_without_cleanup(tmp_path):
    """The app crashes (os._exit, nothing runs): Windows closes the job handle and the child goes with it."""
    src = Path(__file__).resolve().parents[2] / "src"
    script = tmp_path / "parent.py"
    script.write_text(textwrap.dedent(f"""
        import os, subprocess, sys
        sys.path.insert(0, {str(src)!r})
        from dictator.native.job import KillOnCloseJob
        job = KillOnCloseJob()
        child = subprocess.Popen({SLEEPER!r}, creationflags=0x08000000)
        assert job.add(child.pid)
        print(child.pid, flush=True)
        os._exit(0)
    """), encoding="utf-8")
    out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60,
                         creationflags=NO_WINDOW)
    assert out.returncode == 0, out.stderr
    pid = int(out.stdout.strip())
    deadline = time.monotonic() + 5
    while alive(pid, wait=0.1) and time.monotonic() < deadline:
        pass
    assert not alive(pid, wait=0.1)


def test_the_supervisor_puts_its_helper_in_the_job(tmp_path):
    from dictator.native.helper import NativeHelper, Timings
    from dictator.native.settings import SettingsStore

    fake = Path(__file__).with_name("fake_helper.py")
    h = NativeHelper(SettingsStore(tmp_path / "n.json"), command=[sys.executable, str(fake)],
                     timings=Timings(ping_interval=60))
    try:
        h.start()
        assert h.wait_ready(15)
        pid = h.call("test.pid")["pid"]
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
        k.IsProcessInJob.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        process = k.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
        assert process
        try:
            result = wintypes.BOOL()
            assert k.IsProcessInJob(process, h._proc.job._handle, ctypes.byref(result))
            assert result.value
        finally:
            k.CloseHandle(process)
    finally:
        h.close()
