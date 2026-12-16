"""The paste, input and window namespaces through the real dictator-native.exe (skipped until it is built).
Nothing here sends a key or writes the clipboard: the interactive test is `cargo test --test paste_primitives --
--ignored` (see docs/NATIVE_HELPER.md)."""
from __future__ import annotations

from pathlib import Path

import pytest

from dictator.contracts import NativeError
from dictator.native.helper import NativeHelper, Timings
from dictator.native.locate import find_exe
from dictator.native.settings import SettingsStore

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "native" / "target" / "release" / "dictator-native.exe"
pytestmark = pytest.mark.skipif(not REAL.is_file(), reason="dictator-native.exe is not built")


@pytest.fixture
def helper(tmp_path):
    h = NativeHelper(SettingsStore(tmp_path / "native.json"), log=lambda _m: None,
                     locate=lambda: find_exe({}, prefix=str(ROOT / ".venv")), timings=Timings(ping_interval=5))
    h.configure(enabled=True, paste="on", input="on")
    assert h.wait_ready(10)
    yield h
    h.close()


def test_paste_and_input_are_usable_capabilities(helper):
    assert helper.use("paste") and helper.use("input")
    assert {"clipboard", "input", "window"} <= set(helper.status().features)


def test_window_and_clipboard_reads(helper):
    target = helper.call("window.target")
    assert set(target) == {"hwnd", "pid", "exe", "elevated", "class", "title"}
    assert isinstance(helper.call("clipboard.sequence")["sequence"], int)
    assert helper.call("window.locked")["locked"] in (True, False, None)
    assert helper.call("window.reactivate", {"hwnd": 0}) == {"active": False}


def test_refused_requests_raise_bad_request(helper):
    for params in ({"chord": "win+r"}, {"chord": "ctrl+alt+delete"}, {"chord": "x", "source": "other"}):
        with pytest.raises(NativeError) as e:
            helper.call("input.chord", params)
        assert e.value.code == "bad_request"
    with pytest.raises(NativeError) as e:
        helper.call("clipboard.restore", {"handle": 12345})
    assert e.value.code == "bad_request"
