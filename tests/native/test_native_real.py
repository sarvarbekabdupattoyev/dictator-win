"""The supervisor against the real dictator-native.exe (skipped until `cargo build --release` in native/)."""
from __future__ import annotations

import os
import signal
import time
import tomllib
from pathlib import Path

import pytest

from dictator.native.helper import NativeHelper, Timings
from dictator.native.locate import find_exe
from dictator.native.settings import SettingsStore

from .proc import alive

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "native" / "target" / "release" / "dictator-native.exe"
pytestmark = pytest.mark.skipif(not REAL.is_file(), reason="dictator-native.exe is not built")


def test_the_source_checkout_build_is_found():
    found = find_exe({}, prefix=str(ROOT / ".venv"))
    assert found.path == REAL and found.how == "source"


def test_real_helper_lifecycle(tmp_path):
    lines: list[str] = []
    h = NativeHelper(SettingsStore(tmp_path / "native.json"), log=lines.append,
                     locate=lambda: find_exe({}, prefix=str(ROOT / ".venv")),
                     timings=Timings(ping_interval=0.3, backoff_first=0.05))
    try:
        h.start()
        assert h.wait_ready(10)
        st = h.status()
        version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        assert st.version == version and "sys" in st.features and st.exe == str(REAL)
        assert h.call("sys.ping") == {"pong": True}
        features = h.call("sys.features")
        assert features["protocol"] == 1 and "sys.ping" in features["methods"]
        time.sleep(1.0)                                   # a few pings
        assert h.status().state == "ready" and h.status().restarts == 0
        replays: list[int] = []
        h.on_restart(lambda: replays.append(1))
        pid = h._proc.popen.pid                           # the live process (test-only peek)
        os.kill(pid, signal.SIGTERM)                      # killed by hand
        deadline = time.monotonic() + 10
        while not (h.status().state == "ready" and h.status().restarts == 1) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert h.status().restarts == 1 and h.status().state == "ready" and replays == [1]
        assert h.call("sys.ping") == {"pong": True}
        h.stop()
        assert h.status().state == "off"
        assert not any("did not exit" in line for line in lines)
        assert not alive(pid, wait=0.1)
    finally:
        h.close()

