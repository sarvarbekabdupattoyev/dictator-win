"""NativeUIADriver routing and fallback against a fake helper (no process, no windows)."""
from __future__ import annotations

import sys

import pytest

from dictator.contracts import NativeError
from dictator.winctl.desktop import DesktopError, Parsed, Target, parse_args

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


class FakeHelper:
    def __init__(self, answers=None, ready=True):
        self.answers = answers or {}
        self.ready = ready
        self.calls: list[tuple[str, dict]] = []

    def use(self, capability, wait=0.0):
        assert capability == "uia"
        return self.ready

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


def test_act_commands_stay_python(make):
    helper = FakeHelper()
    driver, py = make(helper)
    assert run_native(driver, "click", "@s12345678:e1") == {"python": "click"}
    assert helper.calls == []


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


def test_the_pinned_target_travels_with_the_command(make):
    helper = FakeHelper({"uia.run": {"data": {"windows": [], "menu_open": False}}})
    driver, _ = make(helper)
    target = Target(app="A", exe="a.exe", pids=[1], hwnds=(10, 11), owners=(1, 1))
    run_native(driver, "list-surfaces", "--app", "a", target=target)
    assert helper.calls[0][1]["target"] == {"hwnds": [10, 11], "owners": [1, 1]}
    run_native(driver, "wait", "--app", "a", target=target)
    assert "target" not in helper.calls[1][1]          # wait looks for windows coming and going


def test_windows_and_running_use_the_helper(make):
    helper = FakeHelper({"uia.windows": {"windows": [{"hwnd": 5}]}, "uia.running": {"running": True}})
    driver, _ = make(helper)
    assert driver.windows() == [{"hwnd": 5}] and driver.running("a.exe") is True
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
