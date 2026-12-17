"""NativeKeyboardHook: KeyboardHook's surface over the helper's `hook` namespace, with the Python hook as fallback."""
from __future__ import annotations

import sys
import threading
import time

import pytest

from dictator.contracts import NATIVE_DROPPED_EVENT, NATIVE_STATE_EVENT, NativeError, NativeHelperStatus
from dictator.dictation.shortcut import CANCEL_DEFAULT, CTRL_WIN, Flags, ShortcutBinding, ShortcutModifiers

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the Python fallback hook is Windows code")

from dictator.dictation.hook_native import (  # noqa: E402
    NativeKeyboardHook,
    binding_params,
    make_keyboard_hook,
    policy_params,
    raw_input_of,
)
from dictator.dictation.win.hook import KeyboardHook, RawInput  # noqa: E402

F24 = ShortcutBinding(key_code=0x87, key_label="F24")


class StubHelper:
    """In-process stand-in for NativeHelper: records calls, answers from a table, fires events on demand."""

    def __init__(self):
        self.ready = True
        self.modes = {"hook": "auto"}
        self.calls: list[tuple[str, dict]] = []
        self.fail: dict[str, NativeError] = {}
        self.subscribers: dict[str, list] = {}
        self.process = 1                       # a new number = a restarted helper process
        self._started_in: int | None = None
        self.revision = 7
        self.flags = 0
        self.lock = threading.Lock()

    def use(self, capability, *, wait=0.0):
        assert capability == "hook"
        return self.ready

    def mode(self, capability):
        return self.modes.get(capability, "auto")

    def on(self, event, fn):
        self.subscribers.setdefault(event, []).append(fn)
        return lambda: self.subscribers[event].remove(fn)

    def fire(self, event, data):
        for fn in list(self.subscribers.get(event, [])):
            fn(data)

    def call(self, method, params=None, timeout=5.0):
        with self.lock:
            self.calls.append((method, params or {}))
        if method in self.fail:
            raise self.fail[method]
        if method == "hook.start":
            already = self._started_in == self.process
            self._started_in = self.process
            return {"already": already, "mouse": True}
        if method == "hook.stop":
            self._started_in = None
            return {}
        if method == "window.input_revision":
            return {"revision": self.revision}
        if method in ("hook.modifiers", "hook.drop_stale_modifiers"):
            return {"flags": self.flags}
        if method == "hook.status":
            return {"last_event_tick": 1234}
        return {}

    def methods(self):
        with self.lock:
            return [m for m, _ in self.calls]


class FakePythonHook:
    instances: list[FakePythonHook] = []

    def __init__(self, fail=False):
        self.fail = fail
        self.policy = None
        self.recorder = None
        self.running = False
        self.started = self.stopped = 0
        self.input_revision = 3
        self.last_event_tick = 55
        FakePythonHook.instances.append(self)

    def start(self, timeout=5.0):
        if self.fail:
            raise RuntimeError("SetWindowsHookExW(WH_KEYBOARD_LL) failed: 5")
        self.started += 1
        self.running = True

    def stop(self):
        self.stopped += 1
        self.running = False

    def reinstall(self):
        pass

    def modifier_flags(self):
        return 9

    def drop_stale_modifiers(self, physically_down, settle_ns=250_000_000):
        return 11


def wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


@pytest.fixture
def made():
    FakePythonHook.instances = []
    helper = StubHelper()
    got: list[RawInput] = []
    logs: list[str] = []
    hooks = []

    def build(fail_python=False):
        hook = NativeKeyboardHook(helper, on_input=got.append, log=logs.append,
                                  python_hook=lambda: FakePythonHook(fail_python))
        hooks.append(hook)
        return hook
    yield helper, build, got, logs
    for hook in hooks:
        hook.stop()


# ---- pure parts ------------------------------------------------------------------------------------------------

def test_events_become_raw_inputs_and_bad_ones_are_dropped():
    assert raw_input_of({"kind": "key", "at": 5, "flags": 3, "code": 0x87, "down": True}) == \
        RawInput("key", 5, flags=3, code=0x87, down=True)
    assert raw_input_of({"kind": "tapDisabled", "at": 1, "detail": "session change 7"}).detail == "session change 7"
    assert raw_input_of({"kind": "foreground", "at": 1, "code": 2**40}).code == 2**40
    for bad in (None, [], "key", {"kind": "keys", "at": 1}, {"kind": "key"}, {"kind": "key", "at": -1},
                {"kind": "key", "at": True}, {"kind": "key", "at": 1, "flags": 2**32},
                {"kind": "key", "at": 1, "code": "A"}, {"kind": "key", "at": 1, "down": 1},
                {"kind": "key", "at": 1, "detail": 5}, {"kind": "key", "at": 1.5}):
        assert raw_input_of(bad) is None, bad
    long = raw_input_of({"kind": "tapDisabled", "at": 1, "detail": "x" * 5000})
    assert len(long.detail) == 200


def test_bindings_and_policies_in_the_wire_form():
    assert binding_params(None) is None
    assert binding_params(CTRL_WIN) == {"key": None, "control": "either", "alt": None, "shift": None, "win": "either"}
    assert binding_params(CANCEL_DEFAULT) == {"key": 0x1B, "control": None, "alt": None, "shift": None, "win": None}
    odd = ShortcutBinding(ShortcutModifiers(control="sideways"), 0)       # never from from_json, but be safe
    assert binding_params(odd) == {"key": None, "control": "either", "alt": None, "shift": None, "win": None}
    from dictator.dictation.win.hook import SwallowPolicy
    p = SwallowPolicy()
    p.binding, p.cancel, p.cancel_active = F24, CANCEL_DEFAULT, True
    assert policy_params(p) == {"binding": binding_params(F24), "cancel": binding_params(CANCEL_DEFAULT),
                                "cancel_active": True, "passthrough": False}


def test_the_hook_is_python_unless_the_switch_allows_native():
    helper = StubHelper()
    assert isinstance(make_keyboard_hook(None, None, print), KeyboardHook)
    helper.modes["hook"] = "off"
    assert isinstance(make_keyboard_hook(helper, None, print), KeyboardHook)
    helper.modes["hook"] = "auto"
    assert isinstance(make_keyboard_hook(helper, None, print), NativeKeyboardHook)

    class Broken:
        def mode(self, _c):
            raise RuntimeError("gone")
    assert isinstance(make_keyboard_hook(Broken(), None, print), KeyboardHook)


# ---- native ------------------------------------------------------------------------------------------------------

def test_start_sends_the_policy_then_starts_the_native_hook(made):
    helper, build, _got, logs = made
    hook = build()
    hook.policy.binding = F24
    hook.start()
    assert hook.backend == "native" and hook.running
    assert helper.methods()[:2] == ["hook.set_policy", "hook.start"]
    assert helper.calls[0][1]["binding"] == binding_params(F24)
    assert FakePythonHook.instances == []
    assert any("runs in the native helper" in line for line in logs)
    hook.start()                                          # twice is a no-op
    assert helper.methods().count("hook.start") == 1


def test_native_events_reach_the_gesture_machine_and_the_recorder(made):
    helper, build, got, _logs = made
    hook = build()
    hook.start()
    flags = Flags.CONTROL | Flags.LEFT_CONTROL
    helper.fire("hook.input", {"kind": "flags", "at": 10, "flags": flags, "code": 0, "down": False})
    helper.fire("hook.input", {"kind": "key", "at": 11, "flags": flags, "code": 0x41, "down": True})
    helper.fire("hook.input", {"kind": "mouse", "at": 12, "flags": 0, "code": 0, "down": False})
    helper.fire("hook.input", {"kind": "nonsense"})
    assert [(r.kind, r.at) for r in got] == [("flags", 10), ("key", 11), ("mouse", 12)]
    assert hook.modifier_flags() == flags
    recorded: list[RawInput] = []
    hook.recorder = recorded.append
    hook.policy.passthrough = True
    helper.fire("hook.input", {"kind": "key", "at": 13, "flags": 0, "code": 0x87, "down": True})
    helper.fire("hook.input", {"kind": "foreground", "at": 14, "flags": 0, "code": 99, "down": False})
    assert [r.at for r in recorded] == [13]                # flags/key go to the recorder ...
    assert got[-1].kind == "foreground"                    # ... everything else to the gesture machine
    assert wait_for(lambda: any(m == "hook.set_policy" and p["passthrough"] for m, p in helper.calls))


def test_every_policy_change_is_pushed_and_unchanged_values_are_not(made):
    helper, build, _got, _logs = made
    hook = build()
    hook.start()
    pushed = lambda: [p for m, p in helper.calls if m == "hook.set_policy"]   # noqa: E731
    assert len(pushed()) == 1
    hook.policy.binding = F24
    assert wait_for(lambda: pushed()[-1]["binding"] == binding_params(F24))
    hook.policy.cancel = CANCEL_DEFAULT
    hook.policy.cancel_active = True
    assert wait_for(lambda: pushed()[-1]["cancel_active"] is True and pushed()[-1]["cancel"] is not None)
    count = len(pushed())
    hook.policy.binding = F24                              # the controller sets it on every key: no push
    hook.policy.cancel_active = True
    time.sleep(0.1)
    assert len(pushed()) == count


def test_drop_stale_modifiers_asks_the_helper_only_with_modifiers_held(made):
    helper, build, _got, _logs = made
    hook = build()
    hook.start()
    assert hook.drop_stale_modifiers(lambda _vk: False) is None
    assert "hook.drop_stale_modifiers" not in helper.methods()
    helper.fire("hook.input", {"kind": "flags", "at": 1, "flags": Flags.WIN | Flags.LEFT_WIN})
    helper.flags = 0
    assert hook.drop_stale_modifiers(lambda _vk: False, settle_ns=5) == 0
    assert ("hook.drop_stale_modifiers", {"settle_ns": 5}) in helper.calls
    assert hook.modifier_flags() == 0
    helper.fire("hook.input", {"kind": "flags", "at": 2, "flags": Flags.WIN | Flags.LEFT_WIN})
    helper.fail["hook.drop_stale_modifiers"] = NativeError("timeout", "no answer")
    assert hook.drop_stale_modifiers(lambda _vk: False) is None


def test_input_revision_is_the_helpers_and_never_repeats_across_starts_or_errors(made):
    helper, build, _got, _logs = made
    hook = build()
    hook.start()
    first = hook.input_revision
    assert first & 0xFFFF == 7 and first > 2**40
    helper.revision = 8
    assert hook.input_revision == first + 1
    helper.fail["window.input_revision"] = NativeError("not_running", "gone")
    a, b = hook.input_revision, hook.input_revision
    assert a < 0 and b < 0 and a != b
    del helper.fail["window.input_revision"]
    helper.process, helper.ready = 2, False                # a restarted helper counts from 0 again ...
    helper.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="restarting"))
    assert wait_for(lambda: hook.backend == "python")
    helper.ready = True
    helper.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="ready"))
    assert wait_for(lambda: hook.backend == "native")
    helper.revision = 7
    assert hook.input_revision != first                    # ... but its revisions never equal the old ones


def test_last_event_tick_and_reinstall_go_to_the_helper(made):
    helper, build, _got, _logs = made
    hook = build()
    hook.start()
    assert hook.last_event_tick == 1234
    hook.reinstall()
    assert "hook.reinstall" in helper.methods()


def test_a_tap_disabled_refreshes_the_modifiers_from_the_helper(made):
    helper, build, got, _logs = made
    hook = build()
    hook.start()
    helper.fire("hook.input", {"kind": "flags", "at": 1, "flags": Flags.SHIFT | Flags.LEFT_SHIFT})
    helper.flags = 0
    helper.fire("hook.input", {"kind": "tapDisabled", "at": 2, "detail": "session change 7"})
    assert got[-1].kind == "tapDisabled" and got[-1].detail == "session change 7"
    assert wait_for(lambda: hook.modifier_flags() == 0)


def test_dropped_events_become_a_tap_disabled(made):
    helper, build, got, _logs = made
    hook = build()
    hook.start()
    helper.fire(NATIVE_DROPPED_EVENT, {"audio.level": 3})
    assert got == []
    helper.fire(NATIVE_DROPPED_EVENT, {"hook.input": 2})
    assert got[-1].kind == "tapDisabled" and got[-1].detail == "hook events dropped"


def test_stop_stops_the_native_hook_and_unsubscribes(made):
    helper, build, got, _logs = made
    hook = build()
    hook.start()
    hook.stop()
    assert "hook.stop" in helper.methods() and hook.backend == "none" and not hook.running
    assert all(not subs for subs in helper.subscribers.values())
    helper.fire("hook.input", {"kind": "key", "at": 1})
    assert got == []
    hook.stop()                                            # twice is fine


# ---- fallback ----------------------------------------------------------------------------------------------------

def test_an_unusable_helper_means_the_python_hook_sharing_policy_and_recorder(made):
    helper, build, got, _logs = made
    helper.ready = False
    hook = build()
    recorded = []
    hook.recorder = recorded.append
    hook.start()
    assert hook.backend == "python" and hook.running
    py = FakePythonHook.instances[-1]
    assert py.policy is hook.policy and py.recorder == recorded.append and py.started == 1
    assert "hook.start" not in helper.methods()
    hook.recorder = None
    assert py.recorder is None
    assert hook.modifier_flags() == 9 and hook.drop_stale_modifiers(lambda _vk: False) == 11
    assert hook.input_revision == 3 and hook.last_event_tick == 55
    helper.fire("hook.input", {"kind": "key", "at": 1})   # not ours while Python hooks
    assert got == []


def test_a_refused_native_start_falls_back_to_python(made):
    helper, build, _got, logs = made
    helper.fail["hook.start"] = NativeError("busy", "another Dictator helper is already hooking the keyboard")
    hook = build()
    hook.start()
    assert hook.backend == "python"
    assert any("busy" in line for line in logs)


def test_neither_hook_raises_like_keyboard_hook(made):
    helper, build, _got, _logs = made
    helper.ready = False
    hook = build(fail_python=True)
    with pytest.raises(RuntimeError, match="WH_KEYBOARD_LL"):
        hook.start()
    assert hook.backend == "none" and helper.subscribers and all(not s for s in helper.subscribers.values())


def test_a_helper_restart_switches_to_python_and_back_never_running_both(made):
    helper, build, _got, _logs = made
    hook = build()
    hook.policy.binding = F24
    hook.start()
    starts = helper.methods().count("hook.start")
    helper.process = 2
    helper.ready = False
    helper.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="restarting"))
    assert wait_for(lambda: hook.backend == "python")
    py = FakePythonHook.instances[-1]
    assert py.running
    helper.ready = True
    helper.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="ready"))
    assert wait_for(lambda: hook.backend == "native")
    assert not py.running and py.stopped == 1               # Python stopped before the native hook started
    assert helper.methods().count("hook.start") == starts + 1
    last_policy = [p for m, p in helper.calls if m == "hook.set_policy"][-1]
    assert last_policy["binding"] == binding_params(F24)   # the replay carries the current policy


def test_a_fast_restart_seen_as_one_state_change_still_restarts_the_native_hook(made):
    helper, build, _got, _logs = made
    hook = build()
    hook.start()
    helper.process = 2                                     # the helper restarted between two worker turns
    helper.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="ready"))
    assert wait_for(lambda: helper.methods().count("hook.start") == 2)
    assert hook.backend == "native"


def test_a_stopped_native_hook_hands_over_to_python_until_the_helper_changes(made):
    helper, build, _got, logs = made
    hook = build()
    hook.start()
    helper.fire("hook.stopped", {"reason": "the hook thread panicked"})
    assert wait_for(lambda: hook.backend == "python")
    assert any("panicked" in line for line in logs)
    helper.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="ready"))   # same process: stays on Python
    time.sleep(0.1)
    assert hook.backend == "python"
    helper.process = 2
    helper.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="restarting"))
    helper.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="ready"))
    assert wait_for(lambda: hook.backend == "native")


def test_the_helper_switched_off_means_python(made):
    helper, build, _got, _logs = made
    hook = build()
    hook.start()
    helper.ready = False
    helper.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="off"))
    assert wait_for(lambda: hook.backend == "python")
    assert "hook.stop" in helper.methods()


# ---- review fixes ------------------------------------------------------------------------------------------------

def test_unhashable_kinds_are_just_bad_events():
    assert raw_input_of({"kind": ["key"], "at": 1}) is None
    assert raw_input_of({"kind": {"a": 1}, "at": 1}) is None


def test_a_failed_native_start_stops_the_helpers_hook_before_python_runs(made):
    helper, build, _got, _logs = made
    helper.fail["hook.start"] = NativeError("timeout", "no answer in 5 s")   # it may have installed it anyway
    hook = build()
    hook.start()
    assert hook.backend == "python"
    methods = helper.methods()
    assert methods.index("hook.stop") > methods.index("hook.start")
    py = FakePythonHook.instances[-1]
    assert py.started == 1


def test_a_lost_state_event_is_caught_up(made):
    helper, build, _got, _logs = made
    hook = build()
    hook.start()
    helper.ready = False                                   # the "restarting" event itself was dropped ...
    helper.fire(NATIVE_DROPPED_EVENT, {NATIVE_STATE_EVENT: 1})
    assert wait_for(lambda: hook.backend == "python")      # ... the drop report makes the adapter look again


def test_the_worker_looks_again_without_any_event(made, monkeypatch):
    from dictator.dictation import hook_native
    monkeypatch.setattr(hook_native, "RESELECT_INTERVAL", 0.05)
    helper, build, _got, _logs = made
    helper.ready = False
    hook = build()
    hook.start()
    assert hook.backend == "python"
    helper.ready = True                                    # ready, but no state event arrived
    assert wait_for(lambda: hook.backend == "native")


def test_a_switch_tells_the_gesture_machine_but_the_first_start_does_not(made):
    helper, build, got, _logs = made
    hook = build()
    hook.start()
    assert got == []
    helper.ready = False
    helper.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="restarting"))
    assert wait_for(lambda: hook.backend == "python")
    assert [(r.kind, r.detail) for r in got] == [("tapDisabled", "dictation hook switched")]
    helper.ready, helper.process = True, 2
    helper.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="ready"))
    assert wait_for(lambda: hook.backend == "native" and len(got) == 2)
    assert got[-1].kind == "tapDisabled"


def test_without_on_input_events_queue_up_whichever_hook_runs(made):
    helper, _build, _got, _logs = made
    hook = NativeKeyboardHook(helper, on_input=None, python_hook=lambda: FakePythonHook())
    try:
        hook.start()
        helper.fire("hook.input", {"kind": "key", "at": 1, "code": 0x41, "down": True})
        assert hook.events.get_nowait().code == 0x41
        hook._deliver(RawInput("mouse", 2))                # what the Python fallback hook calls
        assert hook.events.get_nowait().kind == "mouse"
    finally:
        hook.stop()


# ---- T11 review fixes ------------------------------------------------------------------------------------------

def test_an_unanswered_check_of_the_running_native_hook_does_not_flap_to_python(made):
    helper, build, got, _logs = made
    hook = build()
    hook.start()
    assert hook.backend == "native"
    helper.fail["hook.start"] = NativeError("timeout", "no answer in 5 s")      # a stall, not a lost hook
    for _ in range(2):
        with hook._lock:
            hook._select()
    assert hook.backend == "native" and FakePythonHook.instances == [] and got == []
    assert "hook.stop" not in helper.methods()
    del helper.fail["hook.start"]                                            # answered again: the count restarts
    with hook._lock:
        hook._select()
    helper.fail["hook.start"] = NativeError("timeout", "no answer in 5 s")
    for _ in range(2):
        with hook._lock:
            hook._select()
    assert hook.backend == "native"
    with hook._lock:                                                         # the third in a row: Python takes over
        hook._select()
    assert hook.backend == "python" and FakePythonHook.instances[-1].running


def test_an_error_answer_from_the_running_native_hook_hands_over_at_once(made):
    helper, build, _got, _logs = made
    hook = build()
    hook.start()
    helper.fail["hook.start"] = NativeError("internal", "the hook thread is gone")
    with hook._lock:
        hook._select()
    assert hook.backend == "python" and "hook.stop" in helper.methods()
