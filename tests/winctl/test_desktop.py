import json

import pytest

from dictator.winctl.desktop import (
    ACT_COMMANDS,
    OBSERVE_COMMANDS,
    OUTPUT_LIMIT,
    AppGate,
    DesktopControl,
    DesktopError,
    Target,
    cap,
    guide,
    parse_args,
    tools,
    validate_call,
)
from dictator.winctl.policy import WindowsPermissions

from .conftest import FakeConfirm


def test_tool_shapes():
    names = [t["name"] for t in tools()]
    assert names == ["get_windows_guide", "inspect_windows_apps", "operate_windows_apps"]
    act = tools()[2]["inputSchema"]
    assert act["properties"]["command"]["enum"] == list(ACT_COMMANDS) and "stdin" in act["properties"]
    assert "stdin" not in tools()[1]["inputSchema"]["properties"]
    assert "screenshot" in OBSERVE_COMMANDS and "click" not in OBSERVE_COMMANDS


@pytest.mark.parametrize("name,args,error", [
    ("inspect_windows_apps", {"command": "click"}, "command must be one of"),
    ("operate_windows_apps", {"command": "snapshot"}, "command must be one of"),
    ("inspect_windows_apps", {"command": "snapshot", "args": ["--headed"]}, "physical mouse"),
    ("inspect_windows_apps", {"command": "snapshot", "args": ["--screenshot=1"]}, "isn't available"),
    ("inspect_windows_apps", {"command": "snapshot", "args": ["--session", "x"]}, "its own session"),
    ("operate_windows_apps", {"command": "click", "args": ["--agent-id=a"]}, "its own session"),
    ("operate_windows_apps", {"command": "type", "args": ["--stdin"]}, "stdin field"),
    ("operate_windows_apps", {"command": "click", "stdin": "x"}, "only with type"),
    ("operate_windows_apps", {"command": "type", "stdin": "x" * 10_001}, "longer than 10000"),
    ("operate_windows_apps", {"command": "click", "args": "@s1:e1"}, "list of strings"),
    ("nope", {"command": "click"}, "unknown tool"),
])
def test_validate_call_refusals(name, args, error):
    with pytest.raises(DesktopError, match=error):
        validate_call(name, args)


def test_validate_call_stdin_passthrough():
    assert validate_call("operate_windows_apps", {"command": "type", "args": ["@sabcdef12:e3", "--stdin"],
                                                  "stdin": "secret"}) == ("type", ["@sabcdef12:e3"], "secret")
    assert validate_call("inspect_windows_apps", {"command": "list-apps"}) == ("list-apps", [], None)


def test_parse_args():
    p = parse_args(["--app", "Notepad", "-i", "--compact", "--max-depth=5", "@sabcdef12:e3", "--", "--literal"])
    assert p.get("app") == "Notepad" and p.get("interactive") and p.get("compact")
    assert p.int("max_depth", 12, 1, 40) == 5
    assert p.positional == ["@sabcdef12:e3", "--literal"] and p.refs == ["@sabcdef12:e3"]
    with pytest.raises(DesktopError, match="unknown flag"):
        parse_args(["--bogus"])
    with pytest.raises(DesktopError, match="needs a value"):
        parse_args(["--app"])
    with pytest.raises(DesktopError, match="from 1 to 40"):
        parse_args(["--max-depth", "99"]).int("max_depth", 12, 1, 40)
    assert parse_args(["--x", "-10"]).get("x") == "-10"


def test_guide_topics():
    assert "Fast path" in guide("") and "steps" in guide("")
    assert "Windows specifics" in guide("platform")
    with pytest.raises(DesktopError):
        guide("../../etc")
    with pytest.raises(DesktopError, match="no guide"):
        guide("missing-topic")


def test_cap():
    assert cap("x" * 10) == "x" * 10
    assert cap("x" * (OUTPUT_LIMIT + 5)).endswith("--max-depth]")


def test_app_gate_lasts_while_the_app_runs():
    clock = [0.0]
    running = {"notepad.exe"}
    g = AppGate(lambda exe: exe in running, now=lambda: clock[0], grace=120)
    assert not g.approved("notepad.exe")
    g.approve("Notepad.exe")
    clock[0] = 500
    assert g.approved("notepad.exe")
    running.clear()
    assert not g.approved("notepad.exe")      # the app session ended
    g.approve("calc.exe")
    clock[0] = 550
    assert g.approved("calc.exe")             # just launched, no window yet: grace period


class FakeDriver:
    def __init__(self, target=None):
        self._target = target
        self.ran = []
        self.pinned = []

    def target(self, command, parsed):
        return self._target

    def run(self, command, parsed, stdin, target=None):
        self.ran.append((command, parsed.positional, stdin))
        self.pinned.append(target)
        return {"done": command, "path": r"C:\Users\me\Desktop\shot.png"}

    def running(self, exe):
        return True

    async def submit(self, fn):
        return fn()


NOTEPAD = Target(app="Notepad", exe="notepad.exe", pids=[4242], elevated=False, title="x")


def control(target=NOTEPAD, perms=None, confirm=None, **kw):
    perms = perms or WindowsPermissions()
    driver = FakeDriver(target)
    remembered = []
    kw.setdefault("locked", lambda: False)       # never the real session state: the tests pass on a locked PC too
    dc = DesktopControl(driver=driver, permissions=lambda: perms, confirm=confirm or FakeConfirm(), own_pid=1,
                        self_elevated=lambda: False, secure_desktop=lambda: False, remember=remembered.append, **kw)
    return dc, driver, remembered


async def test_inspect_runs_freely_and_results_are_enveloped():
    confirm = FakeConfirm()
    dc, _driver, remembered = control(confirm=confirm)
    text, err = await dc.call("inspect_windows_apps", {"command": "snapshot", "args": ["--app", "Notepad"]})
    assert not err and json.loads(text) == {"ok": True, "data": {"done": "snapshot",
                                                                  "path": r"C:\Users\me\Desktop\shot.png"}}
    assert confirm.requests == [] and remembered == [text]


async def test_operate_asks_once_per_app_session():
    confirm = FakeConfirm()
    dc, driver, _ = control(confirm=confirm)
    args = {"command": "set-value", "args": ["@sabcdef12:e3"], "stdin": "hello"}
    assert not (await dc.call("operate_windows_apps", args, chat="local-1"))[1]
    assert not (await dc.call("operate_windows_apps", {"command": "click", "args": ["@sabcdef12:e4"]}))[1]
    assert len(confirm.requests) == 1
    req = confirm.requests[0]
    assert req.kind == "desktop" and req.title == "See and use Notepad" and req.remote_ok
    assert "set-value @sabcdef12:e3\ntext (5 characters): hello" in req.text     # the typed text is shown
    assert req.remember_key() == "desktop\x1fnotepad.exe"
    assert [r[0] for r in driver.ran] == ["set-value", "click"]


async def test_screenshot_is_gated_like_an_action():
    confirm = FakeConfirm("declined")
    dc, driver, _ = control(confirm=confirm)
    text, err = await dc.call("inspect_windows_apps", {"command": "screenshot", "args": ["--app", "Notepad"]})
    assert err and "declined" in json.loads(text)["error"]["message"] and driver.ran == []


async def test_allow_rule_and_tainted_sessions():
    perms = WindowsPermissions()
    perms.scripts["operate_windows_apps"] = "allow"
    confirm = FakeConfirm()
    dc, _driver, _ = control(perms=perms, confirm=confirm)
    await dc.call("operate_windows_apps", {"command": "click", "args": ["@sabcdef12:e1"]})
    assert confirm.requests == []
    await dc.call("operate_windows_apps", {"command": "click", "args": ["@sabcdef12:e1"]}, tainted=True)
    await dc.call("operate_windows_apps", {"command": "click", "args": ["@sabcdef12:e1"]}, tainted=True)
    assert len(confirm.requests) == 2 and not confirm.requests[0].allow_always


async def test_refusals():
    perms = WindowsPermissions()
    perms.scripts["inspect_windows_apps"] = "deny"
    dc, driver, _ = control(perms=perms)
    text, err = await dc.call("inspect_windows_apps", {"command": "list-apps"})
    assert err and "does not allow" in text
    cases = [
        (Target("Dictator", "python.exe", [1]), "Dictator's own windows"),
        (Target("Windows Security", "consent.exe", [7]), "security surface"),
        (Target("Regedit", "regedit.exe", [8], elevated=True), "runs as administrator"),
        (Target("Service", "svc.exe", [9], elevated=None), "doesn't let Dictator look"),
    ]
    for target, message in cases:
        dc, driver, _ = control(target=target)
        text, err = await dc.call("inspect_windows_apps", {"command": "snapshot"})
        assert err and message in json.loads(text)["error"]["message"] and driver.ran == []
    dc, driver, _ = control()
    dc.secure_desktop = lambda: True
    text, err = await dc.call("inspect_windows_apps", {"command": "snapshot"})
    body = json.loads(text)
    assert err and "secure screen" in body["error"]["message"] and body["disposition"]["retry"] == "safe"


async def test_pseudo_apps_and_guide():
    confirm = FakeConfirm()
    dc, _driver, _ = control(target=None, confirm=confirm)
    await dc.call("operate_windows_apps", {"command": "clipboard-set", "stdin": "x"})
    await dc.call("operate_windows_apps", {"command": "launch", "args": ["notepad"]})
    assert [r.title for r in confirm.requests] == ["See and use Clipboard", "See and use notepad"]
    text, err = await dc.call("get_windows_guide", {"topic": "commands-interaction"})
    assert not err and "click @ref" in text
    text, err = await dc.call("inspect_windows_apps", {"command": "snapshot", "args": ["--help"]})
    assert "snapshot [--app" in json.loads(text)["data"]["help"]


async def test_agent_identity_argument_is_dropped():
    dc, _driver, _ = control()
    _text, err = await dc.call("inspect_windows_apps", {"command": "list-apps", "_teleharness": {"id": "x"}})
    assert not err
