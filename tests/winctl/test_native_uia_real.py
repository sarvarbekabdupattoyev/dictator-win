"""The helper's UI Automation read side against the Python UIADriver on a real window (skipped until the helper is
built; windows only). Both drivers look at the same Qt window in a child process; their answers must be equal once
the volatile parts (snapshot ids, rectangles by a pixel) are set aside."""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from dictator.native.helper import NativeHelper, Timings
from dictator.native.locate import find_exe
from dictator.native.settings import SettingsStore

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "native" / "target" / "release" / "dictator-native.exe"
WINDOW = Path(__file__).parent / "fixtures" / "uia_test_window.py"
pytestmark = [pytest.mark.skipif(sys.platform != "win32", reason="Windows only"),
              pytest.mark.skipif(not REAL.is_file(), reason="dictator-native.exe is not built")]


@pytest.fixture(scope="module")
def helper(tmp_path_factory):
    h = NativeHelper(SettingsStore(tmp_path_factory.mktemp("native") / "native.json"), log=lambda _m: None,
                     locate=lambda: find_exe({}, prefix=str(ROOT / ".venv")), timings=Timings(ping_interval=5))
    h.configure(enabled=True, uia="on")
    assert h.wait_ready(10)
    yield h
    h.close()


@pytest.fixture(scope="module")
def title():
    name = f"DictatorUiaParity-{uuid.uuid4().hex[:8]}"
    proc = subprocess.Popen([sys.executable, str(WINDOW), name], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True)
    try:
        assert proc.stdout.readline().strip() == "ready"
        time.sleep(0.8)         # let the window paint and its accessibility tree settle
        yield name
    finally:
        proc.stdin.close()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(scope="module")
def drivers(helper, title):
    import ctypes

    from dictator.winctl.uia import UIADriver
    from dictator.winctl.uia_native import NativeUIADriver
    # Dictator itself (Qt) is per-monitor DPI aware and the helper's UI Automation thread is too: be the same here,
    # or the unaware test process would read scaled coordinates. Fails harmlessly once a window exists.
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    py = UIADriver()
    native = NativeUIADriver(lambda: helper, native_refs=True)
    if not any(w["title"] == title for w in native.windows()):
        pytest.skip("the test window is not visible (locked or no desktop)")
    yield py, native
    py.close()
    native.close()


def locked() -> bool:
    from dictator.winctl.winutil import session_locked
    return bool(session_locked())


def run(driver, command, *args, target=True):
    """What DesktopControl does: target() then run(), both on the driver's thread."""
    from dictator.winctl.desktop import parse_args

    async def go():
        parsed = parse_args(list(args))
        pinned = await driver.submit(lambda: driver.target(command, parsed))
        return await driver.submit(lambda: driver.run(command, parsed, None, pinned if target else None))
    return asyncio.run(go())


def try_run(driver, command, *args):
    from dictator.winctl.desktop import DesktopError
    try:
        return run(driver, command, *args)
    except DesktopError as e:
        return {"error": str(e), "retry": e.retry}


def norm(value):
    """Snapshot ids differ by design; rectangles can differ by a pixel (UIA rounds, Python truncates)."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False)
    return re.sub(r"@s[a-z0-9]{6,12}:", "@S:", re.sub(r'"snapshot": "s[a-z0-9]+"', '"snapshot": "S"', text))


def strip_rects(text: str) -> str:
    return re.sub(r" \((?:-?\d+,){3}-?\d+\)", "", text)


def same_rect(a, b):
    return len(a) == len(b) == 4 and all(abs(x - y) <= 1 for x, y in zip(a, b, strict=True))


def test_the_helper_offers_uia(helper):
    assert helper.use("uia") and "uia" in helper.status().features


@pytest.mark.parametrize("command", ["status", "permissions", "list-displays"])
def test_simple_commands_are_equal(drivers, command):
    py, native = drivers
    assert norm(run(py, command)) == norm(run(native, command))


def test_version_names_the_same_driver(drivers):
    py, native = drivers
    a, b = run(py, "version"), run(native, "version")
    assert (a["name"], a["version"]) == (b["name"], b["version"])


def test_list_windows_is_equal(drivers, title):
    py, native = drivers
    a, b = run(py, "list-windows", "--app", title), run(native, "list-windows", "--app", title)
    assert len(a["windows"]) == len(b["windows"]) == 1
    assert norm(a) == norm(b)


def test_list_apps_is_equal_for_the_test_program(drivers):
    py, native = drivers
    exe = os.path.basename(sys.executable).lower()
    pick = lambda r: [a for a in r["apps"] if a["exe"] == exe]       # noqa: E731
    a, b = pick(run(py, "list-apps")), pick(run(native, "list-apps"))
    assert a and b
    for key in ("app", "exe", "elevated"):
        assert a[0][key] == b[0][key]


def test_the_two_drivers_list_the_same_windows(drivers):
    py, native = drivers
    key = lambda w: (w["hwnd"], w["title"], w["exe"], w["app"], w["class"], w["pid"])    # noqa: E731
    assert {key(w) for w in py.windows()} == {key(w) for w in native.windows()}


@pytest.mark.parametrize("args", [
    ("-i", "--compact"), ("--compact",), ("-i",), ("--max-depth", "2"), ("-i", "--compact", "--limit", "3"),
    ("-i", "--compact", "--visible"), ("--visible",),
])
def test_snapshot_is_equal(drivers, title, args):
    py, native = drivers
    a = run(py, "snapshot", "--app", title, *args)
    b = run(native, "snapshot", "--app", title, *args)
    assert norm({**a, "tree": strip_rects(a["tree"])}) == norm({**b, "tree": strip_rects(b["tree"])})
    assert a["elements"] > 0


def test_a_visible_snapshot_leaves_out_what_is_off_screen(drivers, title):
    for driver in drivers:
        full = run(driver, "snapshot", "--app", title, "-i", "--compact")
        seen = run(driver, "snapshot", "--app", title, "-i", "--compact", "--visible")
        assert "offscreen_left_out" not in full and "{offscreen" not in seen["tree"] and ",offscreen" not in seen["tree"]
        assert seen["elements"] + seen["offscreen_left_out"] == full["elements"]
        assert seen["elements"] > 0


def test_window_states_follow_the_window(drivers, title):
    """What an action's `after` block is built from (winctl/settle.py)."""
    from dictator.winctl.desktop import parse_args
    py, native = drivers
    for driver in drivers:
        parsed = parse_args(["--app", title])
        pinned = asyncio.run(driver.submit(lambda d=driver, p=parsed: d.target("minimize", p)))
        states = asyncio.run(driver.submit(lambda d=driver, t=pinned: d.window_states(t)))
        mine = states[pinned.hwnds[0]]
        assert mine.title == title and mine.state == "normal" and mine.rect[2] > 0 and mine.rect[3] > 0
    run(native, "minimize", "--app", title)
    time.sleep(0.3)
    assert asyncio.run(py.submit(lambda: py.window_states(pinned)))[pinned.hwnds[0]].state == "minimized"
    run(native, "restore", "--app", title)
    time.sleep(0.4)
    assert asyncio.run(py.submit(lambda: py.window_states(pinned)))[pinned.hwnds[0]].state == "normal"


def test_snapshot_rectangles_agree_within_a_pixel(drivers, title):
    py, native = drivers
    pa = run(py, "find", "--app", title, "--role", "Button")["matches"]
    na = run(native, "find", "--app", title, "--role", "Button")["matches"]
    assert [m["name"] for m in pa] == [m["name"] for m in na]
    assert all(same_rect(x["rect"], y["rect"]) for x, y in zip(pa, na, strict=True))


@pytest.mark.parametrize("args", [
    ("--role", "Button"), ("--name", "press"), ("--role", "Edit"), ("--text", "hello"), ("--id", "nothing"),
    ("--name", "check", "--first"), ("--role", "CheckBox", "--limit", "1"),
])
def test_find_is_equal(drivers, title, args):
    py, native = drivers
    a = run(py, "find", "--app", title, *args)
    b = run(native, "find", "--app", title, *args)
    for m in (*a["matches"], *b["matches"]):
        m["rect"] = None
    assert norm(a) == norm(b)


def test_find_without_criteria_is_the_same_error(drivers, title):
    py, native = drivers
    assert try_run(py, "find", "--app", title) == try_run(native, "find", "--app", title)


def test_surfaces_and_menubar(drivers, title):
    py, native = drivers
    a, b = run(py, "list-surfaces", "--app", title), run(native, "list-surfaces", "--app", title)
    assert norm(a) == norm(b) and "menubar" in a["windows"][0]["surfaces"]
    sa = run(py, "snapshot", "--app", title, "--surface", "menubar", "--compact")
    sb = run(native, "snapshot", "--app", title, "--surface", "menubar", "--compact")
    assert norm(sa) == norm(sb)


def test_bad_inputs_give_the_same_errors(drivers, title):
    py, native = drivers
    for command, args in [("snapshot", ("--app", title, "--surface", "nope")),
                          ("snapshot", ("--app", title, "--max-depth", "99")),
                          ("snapshot", ("--app", "no-such-app-xyz")),
                          ("list-windows", ("--app", " ")),
                          ("get", ("@s12345678:e1",)), ("is", ("@s12345678:e1", "enabled"))]:
        assert try_run(py, command, *args) == try_run(native, command, *args), (command, args)


def test_get_and_is_on_refs(drivers, title):
    py, native = drivers
    for role, name in (("Edit", "Name field"), ("Button", "Press me"), ("CheckBox", "Check me"),
                       ("Edit", "Secret field"), ("Button", "Off")):
        ra = run(py, "find", "--app", title, "--name", name, "--role", role, "--first")["matches"][0]["ref"]
        rb = run(native, "find", "--app", title, "--name", name, "--role", role, "--first")["matches"][0]["ref"]
        ga, gb = run(py, "get", ra), run(native, "get", rb)
        assert same_rect(ga.pop("rect"), gb.pop("rect"))
        assert ga == gb, name
        for state in ("enabled", "visible", "focused", "checked", "selected", "expanded", "offscreen"):
            assert run(py, "is", ra, state)["value"] == run(native, "is", rb, state)["value"], (name, state)
        assert run(py, "get", ra, "name", "role", "nothing") == run(native, "get", rb, "name", "role", "nothing")
    assert run(native, "get", rb)["role"] == "Button"


def test_the_password_field_hides_its_value(drivers, title):
    _, native = drivers
    ref = run(native, "find", "--app", title, "--name", "Secret field", "--first")["matches"][0]["ref"]
    assert run(native, "get", ref)["value"] == "[hidden]"
    assert "topsecret" not in run(native, "snapshot", "--app", title, "--compact")["tree"]


def test_a_native_ref_target_pins_its_window(drivers, title):
    _, native = drivers
    ref = run(native, "find", "--app", title, "--name", "Press me", "--first")["matches"][0]["ref"]
    from dictator.winctl.desktop import parse_args
    target = asyncio.run(native.submit(lambda: native.target("get", parse_args([ref]))))
    assert target.hwnds and target.pids and not target.password
    assert target.exe == os.path.basename(sys.executable).lower()


def test_wait(drivers, title):
    py, native = drivers
    a, b = run(py, "wait", "--app", title, "--timeout", "1500"), run(native, "wait", "--app", title, "--timeout", "1500")
    assert a["met"] is b["met"] is True
    assert run(native, "wait", "40") == {"waited_ms": 40}
    a, b = (try_run(d, "wait", "--app", "no-such-app-xyz", "--timeout", "300") for d in (py, native))
    assert a == b and a["retry"] == "safe"
    assert run(native, "wait", "--app", title, "--name", "press", "--timeout", "1500")["met"] is True


def test_screenshot(drivers, title, tmp_path):
    py, native = drivers
    py.screenshot_dir = tmp_path / "py"
    native.screenshot_dir = tmp_path / "native"
    a, b = run(py, "screenshot", "--app", title), run(native, "screenshot", "--app", title)
    assert (a["width"], a["height"], a["title"]) == (b["width"], b["height"], b["title"])
    assert a["masked"] == b["masked"] == 1         # the Secret field is blacked out by both
    assert a["note"] == b["note"]
    data = Path(b["path"]).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) == b["bytes"] and Path(b["path"]).parent == tmp_path / "native"
    ref = run(native, "find", "--app", title, "--name", "Press me", "--first")["matches"][0]["ref"]
    assert run(native, "screenshot", ref)["width"] == b["width"]


def test_preceding_text_answers(helper):
    answer = helper.call("uia.preceding_text", {"count": 3}, timeout=5)
    assert "text" in answer or "error" in answer


def test_a_pinned_window_that_is_gone_is_refused(drivers, helper):
    answer = helper.call("uia.run", {"command": "list-surfaces", "target": {"hwnds": [0x7ffffff0], "owners": [1]}})
    assert "changed while the action waited" in answer["error"]["message"] and answer["error"]["retry"] == "safe"


def test_launch_is_not_a_helper_command(helper):
    from dictator.contracts import NativeError
    with pytest.raises(NativeError) as e:
        helper.call("uia.run", {"command": "launch", "positional": ["notepad"]})
    assert e.value.code == "bad_request"


# ---------------------------------------------------------------------------------------------------------------
# ACT commands (T08): the same command through both drivers on the test-owned window, same answer, same end state.
# ---------------------------------------------------------------------------------------------------------------

def ref_of(driver, title, name, role=None):
    args = ["--app", title, "--name", name, "--first"] + (["--role", role] if role else [])
    return run(driver, "find", *args)["matches"][0]["ref"]


def both(drivers, title, name, command, *args, role=None, stdin=None):
    """`command` on the element named `name` through each driver: (python answer, native answer)."""
    from dictator.winctl.desktop import DesktopError, parse_args
    out = []
    for driver in drivers:
        ref = ref_of(driver, title, name, role)
        parsed = parse_args([ref, *args])

        async def go(driver=driver, parsed=parsed):
            pinned = await driver.submit(lambda: driver.target(command, parsed))
            return await driver.submit(lambda: driver.run(command, parsed, stdin, pinned))
        try:
            out.append(asyncio.run(go()))
        except DesktopError as e:
            out.append({"error": str(e), "retry": e.retry})
    return out


def prop(driver, title, name, key, role=None):
    return run(driver, "get", ref_of(driver, title, name, role), key)[key]


def test_set_value_clear_and_type_via_the_value_pattern(drivers, title):
    py, native = drivers
    a, b = both(drivers, title, "Name field", "set-value", stdin="alpha")
    assert norm(a) == norm(b) and b["set"] is True and b["chars"] == 5
    assert prop(py, title, "Name field", "value") == prop(native, title, "Name field", "value") == "alpha"
    a, b = both(drivers, title, "Name field", "type", stdin=" beta")
    assert norm(a) == norm(b) and b["via"] == "value"
    assert prop(native, title, "Name field", "value") == "alpha beta beta"
    a, b = both(drivers, title, "Name field", "clear")
    assert norm(a) == norm(b)
    assert prop(native, title, "Name field", "value") in ("", None)


def test_set_value_in_a_range_and_its_errors(drivers, title):
    py, native = drivers
    a, b = both(drivers, title, "Level", "set-value", "40")
    assert norm(a) == norm(b) and b["set"] is True
    a, b = both(drivers, title, "Level", "set-value", "abc")
    assert norm(a) == norm(b)       # whichever pattern Qt exposes for a slider, the two drivers answer alike
    a, b = both(drivers, title, "Parity label", "set-value", "x")
    assert a == b and "no editable value" in b["error"]


def test_click_and_its_errors(drivers, title):
    a, b = both(drivers, title, "Press me", "click")
    assert norm(a) == norm(b) and b["clicked"] is True
    a, b = both(drivers, title, "Off", "click")
    assert a == b == {"error": "that element is disabled", "retry": "safe"}
    a, b = both(drivers, title, "Parity label", "click")
    assert norm(a) == norm(b)       # Qt gives even a label a default action


def test_check_uncheck_toggle(drivers, title):
    py, native = drivers
    for command, expect in (("uncheck", False), ("uncheck", False), ("check", True)):
        a, b = both(drivers, title, "Check me", command)
        assert a["checked"] is b["checked"] is expect
    a, b = both(drivers, title, "Check me", "toggle")        # each flips it: the second undoes the first
    assert a["checked"] is False and b["checked"] is True
    a, b = both(drivers, title, "Press me", "toggle")
    assert a == b and "isn't a checkbox" in b["error"]


def test_select_expand_collapse_in_a_combo(drivers, title):
    py, native = drivers
    a, b = both(drivers, title, "Choice", "select", "Beta")
    assert norm(a) == norm(b) and b["selected"] == "Beta"
    a, b = both(drivers, title, "Choice", "select", "Gamma")
    assert norm(a) == norm(b)
    assert prop(py, title, "Choice", "value") == prop(native, title, "Choice", "value")
    a, b = both(drivers, title, "Choice", "select", "Nope")
    assert a == b == {"error": "no item named Nope in that list", "retry": "safe"}
    a, b = both(drivers, title, "Choice", "expand")
    assert norm(a) == norm(b) and b["expanded"] is True
    a, b = both(drivers, title, "Choice", "collapse")
    assert norm(a) == norm(b) and b["expanded"] is False
    a, b = both(drivers, title, "Press me", "expand")
    assert a == b and "can't expand" in b["error"]
    a, b = both(drivers, title, "Press me", "select")
    assert a == b and "can't be selected" in b["error"]


def test_scroll_and_scroll_to(drivers, title):
    py, native = drivers
    a, b = both(drivers, title, "Items", "scroll", "down", "--amount", "2")
    if "error" in a:                # Qt exposes no ScrollPattern for its list on some builds: same refusal then
        assert a == b == {"error": "nothing scrollable there", "retry": "no"}
    else:
        assert (a["scrolled"], a["amount"]) == (b["scrolled"], b["amount"]) == ("down", 2)
    a, b = both(drivers, title, "Items", "scroll", "sideways")
    assert a == b == {"error": "scroll direction is up, down, left or right", "retry": "no"}
    a, b = both(drivers, title, "Items", "scroll", "up", "--amount", "99")
    assert a == b == {"error": "--amount must be from 1 to 50", "retry": "no"}
    a, b = both(drivers, title, "Press me", "scroll-to")
    assert a == b == {"error": "that element can't scroll itself into view", "retry": "no"}


def test_focus_and_the_missing_ref(drivers, title):
    a, b = both(drivers, title, "Name field", "focus")
    assert norm(a) == norm(b) and b["focused"] is True
    py, native = drivers
    assert try_run(py, "click") == try_run(native, "click")


def test_window_commands(drivers, title):
    py, native = drivers
    start = run(native, "list-windows", "--app", title)["windows"][0]
    for command in ("minimize", "restore", "maximize", "restore"):
        a, b = run(py, command, "--app", title), run(native, command, "--app", title)
        assert a == b
        time.sleep(0.4)
    a, b = run(py, "move-window", "--app", title, "--x", "120", "--y", "130"), \
        run(native, "move-window", "--app", title, "--x", "121", "--y", "131")
    assert a["rect"][:2] == [120, 130] and b["rect"][:2] == [121, 131] and a["hwnd"] == b["hwnd"]
    a, b = run(py, "resize-window", "--app", title, "--width", "420", "--height", "500"), \
        run(native, "resize-window", "--app", title, "--width", "430", "--height", "510")
    assert a["rect"][2:] == [420, 500] and b["rect"][2:] == [430, 510]
    now = run(native, "list-windows", "--app", title)["windows"][0]
    assert now["hwnd"] == start["hwnd"]
    assert try_run(py, "resize-window", "--app", title, "--width", "5") == \
        try_run(native, "resize-window", "--app", title, "--width", "5")
    if not locked():        # with no --app the command looks at the window in front: the lock screen has none
        assert try_run(py, "close-app") == try_run(native, "close-app") == {
            "error": "close-app needs --app or --window", "retry": "no"}
    assert try_run(py, "minimize", "--app", "no-such-app-xyz") == try_run(native, "minimize", "--app", "no-such-app-xyz")


def test_clipboard_through_both_drivers(drivers):
    py, native = drivers
    if locked():
        pytest.skip("the clipboard can't be opened while the PC is locked")
    import win32clipboard
    win32clipboard.OpenClipboard()
    try:
        before = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) \
            if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT) else None
    finally:
        win32clipboard.CloseClipboard()
    try:
        from dictator.winctl.desktop import parse_args

        def with_stdin(driver, command, text):
            parsed = parse_args([])
            return asyncio.run(_run_stdin(driver, command, parsed, text))
        text = "line one\nzażółć 😀"
        a, b = with_stdin(py, "clipboard-set", text), with_stdin(native, "clipboard-set", text)
        assert a == b == {"set": True, "chars": len(text)}
        assert run(py, "clipboard-get") == run(native, "clipboard-get") == {"text": text, "chars": len(text)}
        with_stdin(py, "clipboard-set", "from python")
        assert run(native, "clipboard-get")["text"] == "from python"
        assert run(py, "clipboard-clear") == run(native, "clipboard-clear") == {"cleared": True}
        assert run(py, "clipboard-get") == run(native, "clipboard-get")
        assert run(native, "clipboard-get")["text"] is None
    finally:
        if before is not None:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, before)
            finally:
                win32clipboard.CloseClipboard()


async def _run_stdin(driver, command, parsed, text):
    pinned = await driver.submit(lambda: driver.target(command, parsed))
    return await driver.submit(lambda: driver.run(command, parsed, text, pinned))


@pytest.mark.parametrize("command", ["list-notifications", "dismiss-notification", "dismiss-all-notifications",
                                     "notification-action"])
def test_notifications_say_the_same_thing(drivers, command):
    py, native = drivers
    assert try_run(py, command) == try_run(native, command)


def test_open_system_surface(drivers):
    py, native = drivers
    for surface in ("taskbar", "tray"):
        a, b = try_run(py, "open-system-surface", "--surface", surface), \
            try_run(native, "open-system-surface", "--surface", surface)
        assert ("error" in a) == ("error" in b)
        if "error" not in a:
            assert set(a) == set(b) and a["elements"] > 0 and b["elements"] > 0
    assert try_run(py, "open-system-surface", "--surface", "x") == \
        try_run(native, "open-system-surface", "--surface", "x")


def test_a_native_ref_cannot_be_used_by_python_and_works_in_the_helper(drivers, title):
    from dictator.winctl.desktop import DesktopError, parse_args
    py, native = drivers
    ref = ref_of(native, title, "Press me")
    assert run(native, "click", ref)["clicked"] is True
    with pytest.raises(DesktopError):
        asyncio.run(_run_stdin(py, "click", parse_args([ref]), None))


def test_typing_with_keys_into_a_password_field_of_the_test_window(drivers, title):
    """The only keyboard test: it focuses its own window and types a short text into its own password field."""
    py, native = drivers
    from dictator.winctl.winutil import session_locked
    if session_locked():
        pytest.skip("the PC is locked")
    for driver in (py, native):
        a = try_run(driver, "set-value", ref_of(driver, title, "Secret field"), "x")
        assert "set" in a or "error" in a
    ref = ref_of(native, title, "Secret field")
    result = try_run(native, "type", ref, "k")
    if "error" in result:
        assert "front" in result["error"] or "foreground" in result["error"] or "click the window" in result["error"]
        pytest.skip("Windows did not let the test window take the foreground: " + result["error"])
    assert result["via"] == "keyboard" and result["typed"] == 1 and result["input"] == "keyboard"
    pr = try_run(native, "press", ref_of(native, title, "Name field"), "f13")
    assert "pressed" in pr or "error" in pr
