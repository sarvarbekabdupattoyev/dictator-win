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
])
def test_snapshot_is_equal(drivers, title, args):
    py, native = drivers
    a = run(py, "snapshot", "--app", title, *args)
    b = run(native, "snapshot", "--app", title, *args)
    assert norm({**a, "tree": strip_rects(a["tree"])}) == norm({**b, "tree": strip_rects(b["tree"])})
    assert a["elements"] > 0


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


def test_act_commands_are_not_in_this_build(helper):
    from dictator.contracts import NativeError
    with pytest.raises(NativeError) as e:
        helper.call("uia.run", {"command": "click", "positional": ["@s12345678:e1"]})
    assert e.value.code == "bad_request"
