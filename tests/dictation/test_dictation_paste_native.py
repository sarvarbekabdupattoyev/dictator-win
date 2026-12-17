"""NativePastePlatform: the paste primitives go to the helper when `use("paste")`, and fall back per operation."""
import gc
import sys

import pytest

from dictator.contracts import NativeError
from dictator.dictation.paste_rules import CF_UNICODETEXT, ClipboardFormat, ClipboardSnapshot, PasteApp

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the base platform needs Windows")

from dictator.dictation.paste_native import NativeClipboardSnapshot, NativePastePlatform  # noqa: E402

NOTEPAD = PasteApp(100, "notepad.exe", hwnd=77)
PUTTY = PasteApp(101, "putty.exe", hwnd=78)


class StubHelper:
    def __init__(self):
        self.ready = True
        self.calls = []
        self.fail: dict[str, NativeError] = {}
        self.answers = {
            "clipboard.sequence": {"sequence": 41},
            "clipboard.capture": {"handle": 5, "concealed": False, "formats": 2, "bytes": 9, "slow": []},
            "clipboard.write": {"sequence": 42},
            "input.modifiers": {"held": False, "risky": True},
            "input.wait_modifiers": {"released": True},
            "window.reactivate": {"active": True},
        }

    def use(self, capability, *, wait=0.0):
        assert capability == "paste"
        return self.ready

    def call(self, method, params=None, timeout=5.0):
        self.calls.append((method, params or {}))
        if method in self.fail:
            raise self.fail[method]
        return self.answers.get(method, {})


@pytest.fixture
def platform(monkeypatch):
    from dictator.dictation import paste

    helper = StubHelper()
    logs = []
    p = NativePastePlatform(None, lambda: 3, lambda *_: None, helper, logs.append)
    p.logs = logs
    python = []
    for name, value in {
        "wait_for_modifier_release": True, "risky_modifiers_held": False, "clipboard_sequence": 1,
        "write_clipboard": 2, "press_paste": None, "type_text": None, "reactivate": False,
        "capture_clipboard": ClipboardSnapshot(), "restore_clipboard": None,
    }.items():
        def make(name=name, value=value):
            def fn(self, *args):
                python.append((name, args))
                return value
            return fn
        monkeypatch.setattr(paste.WindowsPastePlatform, name, make())
    p.python = python
    return p, helper


def test_every_primitive_goes_to_the_helper(platform):
    p, helper = platform
    assert p.clipboard_sequence() == 41
    assert p.write_clipboard("hi", True) == 42
    assert p.risky_modifiers_held() is True
    assert p.wait_for_modifier_release() is True
    assert p.reactivate(NOTEPAD) is True
    p.press_paste(NOTEPAD)
    p.type_text("héllo\n")
    assert [c[0] for c in helper.calls] == ["clipboard.sequence", "clipboard.write", "input.modifiers",
                                            "input.wait_modifiers", "window.reactivate", "input.chord", "input.text"]
    assert helper.calls[1][1] == {"text": "hi", "transient": True}
    assert helper.calls[3][1] == {"limit_ms": 350}
    assert helper.calls[4][1] == {"hwnd": 77}
    assert helper.calls[5][1] == {"chord": "ctrl+v", "source": "voice"}
    assert helper.calls[6][1] == {"text": "héllo\n", "source": "voice"}
    assert p.python == []


def test_terminals_paste_with_shift_insert(platform):
    p, helper = platform
    p.press_paste(PUTTY)
    assert helper.calls == [("input.chord", {"chord": "shift+insert", "source": "voice"})]


def test_without_the_helper_everything_runs_in_python(platform):
    p, helper = platform
    helper.ready = False
    assert p.clipboard_sequence() == 1
    assert p.write_clipboard("x", False) == 2
    assert p.wait_for_modifier_release() is True
    p.press_paste(NOTEPAD)
    p.type_text("x")
    assert isinstance(p.capture_clipboard(), ClipboardSnapshot)
    assert helper.calls == []
    assert [n for n, _ in p.python] == ["clipboard_sequence", "write_clipboard", "wait_for_modifier_release",
                                        "press_paste", "type_text", "capture_clipboard"]


@pytest.mark.parametrize("code", ["not_running", "busy", "unavailable", "unknown_method"])
def test_a_helper_that_cannot_take_the_call_falls_back_for_that_call(platform, code):
    p, helper = platform
    helper.fail["input.chord"] = NativeError(code)
    p.press_paste(NOTEPAD)
    assert p.python == [("press_paste", (NOTEPAD,))]
    assert p.clipboard_sequence() == 41                    # other operations still use the helper
    assert len([line for line in p.logs if code in line]) == 1
    p.press_paste(NOTEPAD)
    assert len([line for line in p.logs if code in line]) == 1      # reported once


@pytest.mark.parametrize("code", ["denied", "locked", "timeout", "internal", "lost"])
def test_a_failure_that_may_have_sent_keys_is_raised_not_retried(platform, code):
    p, helper = platform
    helper.fail["input.chord"] = NativeError(code, "x")
    with pytest.raises(OSError, match=code):
        p.press_paste(NOTEPAD)
    helper.fail["input.text"] = NativeError(code)
    with pytest.raises(OSError):
        p.type_text("abc")
    assert p.python == []


def test_a_native_capture_is_an_opaque_handle_and_is_restored_by_the_helper(platform):
    p, helper = platform
    snapshot = p.capture_clipboard()
    assert isinstance(snapshot, NativeClipboardSnapshot)
    assert snapshot.handle == 5 and not snapshot.is_concealed and snapshot.restorable is snapshot
    p.restore_clipboard(snapshot)
    assert ("clipboard.restore", {"handle": 5}) in helper.calls
    assert ("clipboard.release", {"handle": 5}) in helper.calls      # released right after the restore


def test_a_concealed_capture_is_never_restorable(platform):
    p, helper = platform
    helper.answers["clipboard.capture"] = {"handle": 6, "concealed": True, "formats": 1, "bytes": 0, "slow": []}
    snapshot = p.capture_clipboard()
    assert snapshot.is_concealed and snapshot.restorable is None


def test_a_dropped_capture_releases_its_handle(platform):
    p, helper = platform
    snapshot = p.capture_clipboard()
    del snapshot
    gc.collect()
    assert ("clipboard.release", {"handle": 5}) in helper.calls


def test_a_python_snapshot_is_restored_by_python_and_a_lost_native_one_raises(platform):
    p, helper = platform
    python_snapshot = ClipboardSnapshot((ClipboardFormat(CF_UNICODETEXT, "", b"a\0"),))
    p.restore_clipboard(python_snapshot)
    assert p.python == [("restore_clipboard", (python_snapshot,))]
    native = p.capture_clipboard()
    helper.fail["clipboard.restore"] = NativeError("not_running")
    with pytest.raises(OSError):
        p.restore_clipboard(native)


def test_slow_clipboard_formats_are_logged(platform):
    p, helper = platform
    helper.answers["clipboard.capture"] = {"handle": 7, "concealed": False, "formats": 1, "bytes": 1,
                                           "slow": [{"format": "Rich Text Format", "ms": 240}]}
    p.capture_clipboard()
    assert any("Rich Text Format" in line and "240" in line for line in p.logs)


def test_reactivating_a_window_without_a_handle_is_false_without_asking(platform):
    p, helper = platform
    assert p.reactivate(PasteApp(1, "x.exe", hwnd=0)) is False
    assert helper.calls == []
