"""The `hook` namespace and the helper's clock through the real dictator-native.exe (skipped until it is built).

No input is sent: the hooks are installed and removed, the policy goes over, the clocks are compared. Seeing real
keys needs an unlocked desktop: `cargo test --release --test hook -- --ignored --nocapture` in native/. A Dictator
whose own native hook runs on this desktop holds `Local\\DictatorNativeHook`: these tests then fail with `busy`.
"""
from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

import pytest

from dictator.native.helper import NativeHelper, Timings
from dictator.native.locate import find_exe
from dictator.native.settings import SettingsStore

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "native" / "target" / "release" / "dictator-native.exe"
pytestmark = [pytest.mark.skipif(not REAL.is_file(), reason="dictator-native.exe is not built"),
              pytest.mark.skipif(sys.platform != "win32", reason="Windows only")]

MS = 1_000_000


@pytest.fixture
def helper(tmp_path):
    lines: list[str] = []
    store = SettingsStore(tmp_path / "native.json")
    store.update(enabled=True, hook="on")
    h = NativeHelper(store, log=lines.append, locate=lambda: find_exe({}, prefix=str(ROOT / ".venv")),
                     timings=Timings(ping_interval=0.3, backoff_first=0.05))
    h.lines = lines
    h.start()
    assert h.wait_ready(10), lines
    yield h
    h.close()


def wait_for(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_the_helper_clock_is_pythons_perf_counter_within_1_ms(helper):
    from dictator.dictation import clock
    worst = 0
    for _ in range(20):
        before = time.perf_counter_ns()
        now = helper.call("sys.clock")["now"]
        after = clock.now()
        assert before - MS <= now <= after + MS, (before, now, after)
        worst = max(worst, before - now, now - after)
    assert worst <= 0                                      # in practice exactly inside the bracket


def test_the_adapter_runs_the_hook_in_the_helper_and_comes_back_after_a_crash(helper):
    from dictator.dictation.hook_native import NativeKeyboardHook
    from dictator.dictation.shortcut import CANCEL_DEFAULT, ShortcutBinding

    fallbacks: list[object] = []

    class Fallback:
        def __init__(self):
            self.policy = self.recorder = None
            self.running = False
            fallbacks.append(self)

        def start(self):
            self.running = True

        def stop(self):
            self.running = False

    logs: list[str] = []
    hook = NativeKeyboardHook(helper, on_input=lambda _raw: None, log=logs.append, python_hook=Fallback)
    try:
        hook.start()
        assert hook.backend == "native", logs
        assert helper.call("hook.status")["running"] is True
        hook.policy.binding = ShortcutBinding(key_code=0x87, key_label="F24")
        hook.policy.cancel = CANCEL_DEFAULT
        hook.policy.cancel_active = True
        assert hook.drop_stale_modifiers(lambda _vk: False) is None       # no modifier held: no call needed
        assert isinstance(hook.input_revision, int) and hook.input_revision > 0
        time.sleep(0.2)                                                   # the policy pushes went through
        assert hook.backend == "native" and not any("failed" in line for line in logs), logs

        os.kill(helper._proc.popen.pid, signal.SIGTERM)                   # the helper dies (test-only peek)
        assert wait_for(lambda: hook.backend == "python"), logs           # the shortcut lives on in Python
        assert fallbacks and fallbacks[-1].running
        assert wait_for(lambda: hook.backend == "native"), logs           # and moves back to the new helper
        assert not fallbacks[-1].running
        assert helper.call("hook.status")["running"] is True
    finally:
        hook.stop()
    assert helper.call("hook.status")["running"] is False
