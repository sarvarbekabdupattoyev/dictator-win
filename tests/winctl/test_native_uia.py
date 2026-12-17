"""NativeUIADriver routing and fallback against a fake helper (no process, no windows)."""
from __future__ import annotations

import sys

import pytest

from dictator.contracts import NativeError
from dictator.winctl.desktop import DesktopError, Parsed, Target, parse_args

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


class FakeHelper:
    def __init__(self, answers=None, ready=True, input_on=True):
        self.answers = answers or {}
        self.ready = ready
        self.input_on = input_on
        self.calls: list[tuple[str, dict]] = []

    def use(self, capability, wait=0.0):
        assert capability in ("uia", "input")
        return self.ready and (capability == "uia" or self.input_on)

    def call(self, method, params=None, timeout=5.0):
        self.calls.append((method, params or {}))
        answer = self.answers.get(method)
        if isinstance(answer, Exception):
            raise answer
        return answer(params) if callable(answer) else answer


class PythonSide:
    """Records what falls through to the Python driver."""
    def __init__(self):
        self.ran: list[str] = []


@pytest.fixture
def make(monkeypatch):
    from dictator.winctl.uia import UIADriver
    from dictator.winctl.uia_native import NativeUIADriver
    py = PythonSide()
    monkeypatch.setattr(UIADriver, "run", lambda self, command, parsed, stdin, target=None:
                        py.ran.append(command) or {"python": command})
    monkeypatch.setattr(UIADriver, "windows", lambda self: [{"hwnd": 1, "from": "python"}])
    monkeypatch.setattr(UIADriver, "running", lambda self, exe: False)

    def build(helper, **kw):
        return NativeUIADriver(lambda: helper, **kw), py
    return build


def run_native(driver, command, *args, target=None):
    return driver.run(command, parse_args(list(args)), None, target)


def test_observe_commands_without_refs_go_to_the_helper(make):
    helper = FakeHelper({"uia.run": {"data": {"apps": []}}})
    driver, py = make(helper)
    assert run_native(driver, "list-apps") == {"apps": []}
    assert helper.calls[0][0] == "uia.run" and helper.calls[0][1]["command"] == "list-apps"
    assert py.ran == []


ACT_OK = {"uia.run": {"data": {"clicked": True}}}


def test_act_commands_on_native_refs_go_to_the_helper(make):
    helper = FakeHelper(ACT_OK)
    driver, py = make(helper, native_refs=True)
    driver._native_sids["s1234567a"] = None
    assert run_native(driver, "click", "@s1234567a:e1") == {"clicked": True}
    assert helper.calls[0][1]["command"] == "click" and py.ran == []


def test_act_commands_on_python_refs_stay_python(make):
    helper = FakeHelper(ACT_OK)
    driver, py = make(helper, native_refs=True)
    assert run_native(driver, "click", "@sffffffff:e1") == {"python": "click"}
    assert helper.calls == []


@pytest.mark.parametrize("command,args", [("clipboard-get", ()), ("minimize", ("--app", "x")),
                                          ("open-system-surface", ("--surface", "taskbar")),
                                          ("list-notifications", ()), ("press", ("ctrl+s",))])
def test_commands_without_refs_go_to_the_helper(make, command, args):
    helper = FakeHelper(ACT_OK)
    driver, py = make(helper, native_refs=True)
    assert run_native(driver, command, *args) == {"clicked": True}
    assert py.ran == []


def test_launch_stays_python(make):
    helper = FakeHelper(ACT_OK)
    driver, py = make(helper, native_refs=True)
    assert run_native(driver, "launch", "notepad") == {"python": "launch"}
    assert helper.calls == []


def test_stdin_travels_to_the_helper(make):
    helper = FakeHelper(ACT_OK)
    driver, _ = make(helper, native_refs=True)
    driver._native_sids["s1234567a"] = None
    driver.run("type", parse_args(["@s1234567a:e1"]), "some text", None)
    assert helper.calls[0][1]["stdin"] == "some text"


def test_keys_need_the_input_switch_too(make):
    helper = FakeHelper(ACT_OK, input_on=False)
    driver, py = make(helper, native_refs=True)
    assert run_native(driver, "press", "ctrl+s") == {"python": "press"}
    assert run_native(driver, "clipboard-get") == {"clicked": True}       # no keys: only `uia` matters
    assert helper.calls[0][1]["command"] == "clipboard-get"


def test_an_unsafe_chord_is_refused_in_python_before_the_helper_is_asked(make):
    helper = FakeHelper(ACT_OK)
    driver, _ = make(helper, native_refs=True)
    with pytest.raises(DesktopError):
        run_native(driver, "press", "win+r")
    assert helper.calls == []


@pytest.mark.parametrize("code", ["not_running", "busy", "unavailable", "unknown_method"])
def test_an_act_command_the_helper_did_not_start_falls_back(make, code):
    driver, py = make(FakeHelper({"uia.run": NativeError(code, "x")}), native_refs=True)
    assert run_native(driver, "clipboard-get") == {"python": "clipboard-get"}


@pytest.mark.parametrize("code", ["internal", "bad_request", "denied", "locked", "timeout", "lost"])
def test_an_act_command_that_may_have_started_never_runs_twice(make, code):
    driver, py = make(FakeHelper({"uia.run": NativeError(code, "x")}), native_refs=True)
    with pytest.raises(DesktopError):
        run_native(driver, "clipboard-set", "text")
    assert py.ran == []


def test_an_unready_helper_means_python(make):
    driver, py = make(FakeHelper(ready=False))
    assert run_native(driver, "list-apps") == {"python": "list-apps"}
    assert driver.windows() == [{"hwnd": 1, "from": "python"}]


def test_no_helper_component_means_python(make):
    from dictator.winctl.uia_native import NativeUIADriver
    driver = NativeUIADriver(lambda: None)
    assert driver._helper() is None


@pytest.mark.parametrize("code", ["not_running", "busy", "unavailable", "unknown_method", "internal", "bad_request"])
def test_a_helper_error_falls_back_to_python(make, code):
    driver, py = make(FakeHelper({"uia.run": NativeError(code, "x")}))
    assert run_native(driver, "status") == {"python": "status"}


def test_a_helper_timeout_is_a_desktop_error_not_a_second_try(make):
    driver, py = make(FakeHelper({"uia.run": NativeError("timeout", "x")}))
    with pytest.raises(DesktopError) as e:
        run_native(driver, "status")
    assert e.value.retry == "safe" and py.ran == []


def test_a_command_error_becomes_a_desktop_error_with_its_retry(make):
    driver, _ = make(FakeHelper({"uia.run": {"error": {"message": "no menu is open", "retry": "safe"}}}))
    with pytest.raises(DesktopError) as e:
        run_native(driver, "list-surfaces", "--app", "x")
    assert str(e.value) == "no menu is open" and e.value.retry == "safe"


def test_snapshot_and_find_stay_python_until_native_refs_are_on(make):
    helper = FakeHelper({"uia.run": {"data": {"snapshot": "s1234567a", "tree": ""}}})
    driver, py = make(helper)
    assert run_native(driver, "snapshot", "--app", "x") == {"python": "snapshot"}
    assert helper.calls == []


def test_native_snapshots_are_remembered_and_their_refs_stay_native(make):
    helper = FakeHelper({"uia.run": lambda p: {"data": {"snapshot": "s1234567a", "tree": "t"}
                                              if p["command"] == "snapshot" else {"role": "Button"}}})
    driver, py = make(helper, native_refs=True)
    assert run_native(driver, "snapshot", "--app", "x")["snapshot"] == "s1234567a"
    assert run_native(driver, "get", "@s1234567a:e1") == {"role": "Button"}
    assert run_native(driver, "get", "@sffffffff:e1") == {"python": "get"}      # a Python snapshot's ref
    assert run_native(driver, "snapshot", "--root", "@sffffffff:e1") == {"python": "snapshot"}
    assert run_native(driver, "snapshot", "--root", "@s1234567a:e1")["snapshot"] == "s1234567a"
    assert run_native(driver, "screenshot", "@sffffffff:e1") == {"python": "screenshot"}


def test_refs_from_an_open_system_surface_snapshot_stay_native(make):
    helper = FakeHelper({"uia.run": lambda p: {"data": {"snapshot": "sabcdef12", "elements": 3, "tree": "..."}}
                         if p["command"] == "open-system-surface" else {"data": {"clicked": True}}})
    driver, py = make(helper, native_refs=True)
    run_native(driver, "open-system-surface", "--surface", "taskbar")
    assert run_native(driver, "click", "@sabcdef12:e2") == {"clicked": True}
    assert [p["command"] for _, p in helper.calls] == ["open-system-surface", "click"] and py.ran == []


def test_python_cannot_act_on_a_native_ref(make):
    helper = FakeHelper({"uia.run": {"data": {"snapshot": "s1234567a", "tree": ""}}})
    driver, _ = make(helper, native_refs=True)
    run_native(driver, "snapshot", "--app", "x")
    with pytest.raises(DesktopError) as e:
        driver._element("@s1234567a:e1")
    assert e.value.retry == "safe"


def test_only_six_native_snapshots_are_remembered(make):
    counter = iter(range(100))
    helper = FakeHelper({"uia.run": lambda p: {"data": {"snapshot": f"s{next(counter):08x}", "tree": ""}}})
    driver, _ = make(helper, native_refs=True)
    for _ in range(8):
        run_native(driver, "snapshot", "--app", "x")
    assert len(driver._native_sids) == 6 and "s00000000" not in driver._native_sids
    helper.answers["uia.run"] = lambda p: {"data": {"snapshot": f"s{next(counter):08x}", "matches": []}}
    for _ in range(40):                 # lookups (find) have a table of their own in the helper: mirrored apart
        run_native(driver, "find", "--app", "x", "--name", "n")
    assert sum(1 for lookup in driver._native_sids.values() if not lookup) == 6
    assert sum(1 for lookup in driver._native_sids.values() if lookup) == 16


def test_the_pinned_target_travels_with_the_command(make):
    helper = FakeHelper({"uia.run": {"data": {"windows": [], "menu_open": False}}})
    driver, _ = make(helper)
    target = Target(app="A", exe="a.exe", pids=[1], hwnds=(10, 11), owners=(1, 1))
    run_native(driver, "list-surfaces", "--app", "a", target=target)
    assert helper.calls[0][1]["target"] == {"hwnds": [10, 11], "owners": [1, 1]}
    run_native(driver, "wait", "--app", "a", target=target)
    assert "target" not in helper.calls[1][1]          # wait looks for windows coming and going


def test_windows_use_the_helper_and_running_stays_python(make):
    helper = FakeHelper({"uia.windows": {"windows": [{"hwnd": 5}]}, "uia.running": {"running": True}})
    driver, _ = make(helper)
    assert driver.windows() == [{"hwnd": 5}]
    assert driver.running("no-such-program-1f3a.exe") is False      # Python's own check: the helper isn't asked
    assert [method for method, _ in helper.calls] == ["uia.windows"]
    assert helper.calls[0] == ("uia.windows", {})


def test_the_screenshot_folder_is_sent(make, tmp_path):
    helper = FakeHelper({"uia.run": {"data": {"path": "p"}}})
    driver, _ = make(helper, screenshot_dir=tmp_path)
    run_native(driver, "screenshot", "--app", "x")
    assert helper.calls[0][1]["screenshot_dir"] == str(tmp_path)


def test_parsed_flags_are_sent_as_given(make):
    helper = FakeHelper({"uia.run": {"data": {}}})
    driver, _ = make(helper)
    driver.run("list-windows", Parsed(positional=["x"], flags={"app": "n", "compact": True}), None)
    assert helper.calls[0][1]["flags"] == {"app": "n", "compact": True} and helper.calls[0][1]["positional"] == ["x"]


def test_preceding_text_uses_the_helper_and_falls_back():
    from dictator.dictation.win.focus import FocusProbe
    helper = FakeHelper({"uia.preceding_text": {"text": "ab"}})
    probe = FocusProbe(native=lambda: helper)
    assert probe.preceding_text(2) == "ab" and helper.calls[0] == ("uia.preceding_text", {"count": 2})
    helper.answers["uia.preceding_text"] = {"error": {"message": "x", "retry": "no"}}
    assert probe.preceding_text(2) is None
