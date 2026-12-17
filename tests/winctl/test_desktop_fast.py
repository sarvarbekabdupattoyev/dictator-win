"""Fewer round trips to the model: several steps in one call, elements named by what they say, and the state
after an action in its own answer (winctl/desktop.py, winctl/settle.py)."""
import json

import pytest

from dictator.winctl.desktop import (
    MAX_STEPS,
    DesktopControl,
    DesktopError,
    Target,
    element_state,
    tools,
    validate_steps,
)
from dictator.winctl.policy import WindowsPermissions
from dictator.winctl.settle import WindowState, describe_after, min_wait_ms, settle

from .conftest import FakeConfirm

NOTEPAD = Target(app="Notepad", exe="notepad.exe", pids=[4242], elevated=False, title="x", hwnds=(100,), owners=(4242,))
CHROME = Target(app="Chrome", exe="chrome.exe", pids=[7], elevated=False, hwnds=(200,), owners=(7,))


class ScriptedDriver:
    """A driver whose answers the test scripts: `results[command]` is a value, an exception or a callable."""

    def __init__(self, target=NOTEPAD, results=None, states=None):
        self._target = target
        self.results = results or {}
        self.states = states            # list of window-state dicts read one after another (the last repeats)
        self.ran: list[tuple[str, list[str], dict, str | None]] = []
        self.reads = 0

    def target(self, command, parsed):
        return self._target(command, parsed) if callable(self._target) else self._target

    def run(self, command, parsed, stdin, target=None):
        self.ran.append((command, list(parsed.positional), dict(parsed.flags), stdin))
        answer = self.results.get(command, {"done": command})
        if callable(answer):
            answer = answer(parsed)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def running(self, exe):
        return True

    async def submit(self, fn):
        return fn()

    def window_states(self, target):
        if self.states is None:
            return None
        self.reads += 1
        return self.states[min(self.reads - 1, len(self.states) - 1)]


def control(driver, perms=None, confirm=None):
    perms = perms or WindowsPermissions()
    remembered: list[str] = []
    dc = DesktopControl(driver=driver, permissions=lambda: perms, confirm=confirm or FakeConfirm(), own_pid=1,
                        self_elevated=lambda: False, secure_desktop=lambda: False, locked=lambda: False,
                        remember=remembered.append)
    return dc, remembered


async def operate(dc, **arguments):
    text, err = await dc.call("operate_windows_apps", arguments)
    return json.loads(text), err


# ----------------------------------------------------------------------------------------------- steps
def test_the_tool_offers_steps_without_requiring_a_command():
    act = tools()[2]["inputSchema"]
    assert act["required"] == [] and act["properties"]["steps"]["maxItems"] == MAX_STEPS
    step = act["properties"]["steps"]["items"]
    assert {"click", "snapshot", "wait"} <= set(step["properties"]["command"]["enum"]) and step["required"] == ["command"]
    assert tools()[1]["inputSchema"]["required"] == ["command"] and "steps" not in tools()[1]["inputSchema"]["properties"]


async def test_steps_run_in_order_in_one_call():
    driver = ScriptedDriver()
    confirm = FakeConfirm()
    dc, remembered = control(driver, confirm=confirm)
    body, err = await operate(dc, steps=[
        {"command": "restore", "args": ["--app", "Notepad"]},
        {"command": "move-window", "args": ["--app", "Notepad", "--x", "10", "--y", "20"]},
        {"command": "set-value", "args": ["@sabcdef12:e3"], "stdin": "hello"},
        {"command": "snapshot", "args": ["--app", "Notepad", "-i", "--compact", "--visible"]},
    ])
    assert not err and body["ok"]
    data = body["data"]
    assert data["completed"] == data["total"] == 4 and "failed" not in data
    assert [s["command"] for s in data["steps"]] == ["restore", "move-window", "set-value", "snapshot"]
    assert [r[0] for r in driver.ran] == ["restore", "move-window", "set-value", "snapshot"]
    assert driver.ran[2][3] == "hello" and driver.ran[3][2]["visible"] is True
    assert len(confirm.requests) == 1          # one approval for the app, as with single calls
    assert len(remembered) == 1


async def test_a_failed_step_stops_the_rest_and_says_what_ran():
    driver = ScriptedDriver(results={"click": DesktopError("that element is gone; take a new snapshot", retry="safe")})
    dc, _ = control(driver)
    body, err = await operate(dc, steps=[
        {"command": "minimize", "args": ["--app", "Notepad"]},
        {"command": "click", "args": ["@sabcdef12:e3"]},
        {"command": "maximize", "args": ["--app", "Notepad"]},
    ])
    assert not err                               # the first step did run: its result must reach the model
    data = body["data"]
    assert data["completed"] == 1 and data["total"] == 3
    assert data["failed"] == {"step": 2, "command": "click", "message": "that element is gone; take a new snapshot",
                              "retry": "safe"}
    assert data["not_run"] == ["maximize"]
    assert [r[0] for r in driver.ran] == ["minimize", "click"]


async def test_a_first_step_that_fails_is_a_plain_error():
    driver = ScriptedDriver(results={"minimize": DesktopError("no open window of Notepad", retry="safe")})
    dc, _ = control(driver)
    body, err = await operate(dc, steps=[{"command": "minimize", "args": ["--app", "Notepad"]},
                                         {"command": "maximize", "args": ["--app", "Notepad"]}])
    assert err and body["error"]["message"] == "no open window of Notepad" and body["disposition"]["retry"] == "safe"


@pytest.mark.parametrize("arguments,error", [
    ({"steps": []}, "must be a list"),
    ({"steps": "click"}, "must be a list"),
    ({"steps": [{"command": "click"}], "command": "click"}, "not both"),
    ({"steps": [{"command": "click"}] * (MAX_STEPS + 1)}, "at most"),
    ({"steps": [{"args": []}]}, "step 1 must be an object with a command"),
    ({"steps": [{"command": "click"}, {"command": "fly"}]}, "step 2: unknown command fly"),
    ({"steps": [{"command": "click", "target": "x"}]}, "unknown fields: target"),
    ({"steps": [{"command": "click", "args": ["--headed"]}]}, r"step 1 \(click\): --headed"),
    ({"steps": [{"command": "snapshot", "stdin": "x"}]}, r"step 1 \(snapshot\): stdin works only"),
    ({"steps": [{"command": "click"}, {"command": "snapshot", "args": ["--bogus"]}]}, r"step 2 \(snapshot\): unknown flag"),
])
def test_a_bad_batch_is_refused_whole(arguments, error):
    with pytest.raises(DesktopError, match=error):
        validate_steps(arguments)


async def test_nothing_runs_when_any_step_is_malformed():
    driver = ScriptedDriver()
    dc, _ = control(driver)
    body, err = await operate(dc, steps=[{"command": "minimize", "args": ["--app", "Notepad"]},
                                         {"command": "click", "args": ["--trace"]}])
    assert err and "step 2" in body["error"]["message"] and driver.ran == []


async def test_each_step_answers_to_its_own_rule():
    perms = WindowsPermissions()
    perms.scripts["inspect_windows_apps"] = "deny"
    perms.scripts["operate_windows_apps"] = "allow"
    driver = ScriptedDriver()
    dc, _ = control(driver, perms=perms)
    body, _err = await operate(dc, steps=[{"command": "minimize", "args": ["--app", "Notepad"]},
                                          {"command": "snapshot", "args": ["--app", "Notepad"]}])
    assert body["data"]["failed"]["command"] == "snapshot" and "does not allow" in body["data"]["failed"]["message"]
    perms.scripts["operate_windows_apps"] = "deny"
    body, err = await operate(dc, steps=[{"command": "minimize", "args": ["--app", "Notepad"]}])
    assert err and "does not allow" in body["error"]["message"]


async def test_a_declined_approval_stops_the_batch():
    driver = ScriptedDriver()
    dc, _ = control(driver, confirm=FakeConfirm("declined"))
    body, err = await operate(dc, steps=[{"command": "click", "args": ["@sabcdef12:e1"]},
                                         {"command": "click", "args": ["@sabcdef12:e2"]}])
    assert err and "declined" in body["error"]["message"] and driver.ran == []


async def test_refused_places_are_refused_inside_a_batch_too():
    terminal = Target(app="Terminal", exe="windowsterminal.exe", pids=[9], elevated=False, hwnds=(300,), owners=(9,))
    driver = ScriptedDriver(target=lambda command, parsed: terminal if command == "type" else NOTEPAD)
    dc, _ = control(driver)
    body, _err = await operate(dc, steps=[{"command": "minimize", "args": ["--app", "Notepad"]},
                                          {"command": "type", "args": ["@sabcdef12:e1"], "stdin": "format c:"}])
    assert "runs commands typed into it" in body["data"]["failed"]["message"]
    assert [r[0] for r in driver.ran] == ["minimize"]


async def test_a_browser_step_gives_no_file_grants():
    driver = ScriptedDriver(target=lambda command, parsed: CHROME if command == "snapshot" else NOTEPAD)
    dc, remembered = control(driver)
    await operate(dc, steps=[{"command": "minimize", "args": ["--app", "Notepad"]},
                             {"command": "snapshot", "args": ["--app", "Chrome"]}])
    assert remembered == []


async def test_a_tainted_session_is_asked_for_every_step():
    confirm = FakeConfirm()
    driver = ScriptedDriver()
    dc, _ = control(driver, confirm=confirm)
    text, _ = await dc.call("operate_windows_apps", {"steps": [{"command": "click", "args": ["@sabcdef12:e1"]},
                                                              {"command": "click", "args": ["@sabcdef12:e2"]}]},
                            tainted=True)
    assert json.loads(text)["data"]["completed"] == 2 and len(confirm.requests) == 2


# ----------------------------------------------------------------------------------------------- by name
def matches(*items):
    return {"snapshot": "sabcdef12", "matches": [
        {"ref": f"@sabcdef12:e{i}", "role": role, "name": name, "states": list(states), "rect": [0, 0, 1, 1]}
        for i, (role, name, states) in enumerate(items, 1)]}


async def test_an_element_is_named_by_what_it_says():
    driver = ScriptedDriver(results={"find": matches(("Button", "Save", ()))})
    confirm = FakeConfirm()
    dc, _ = control(driver, confirm=confirm)
    body, err = await operate(dc, command="click", args=["--app", "Notepad", "--name", "Save", "--role", "Button"])
    assert not err and body["ok"]
    find, click = driver.ran
    assert find[0] == "find" and find[2] == {"limit": "20", "app": "Notepad", "name": "Save", "role": "Button"}
    assert click[0] == "click" and click[1] == ["@sabcdef12:e1"] and "name" not in click[2] and click[2]["app"] == "Notepad"
    assert "click --app Notepad --name Save --role Button" in confirm.requests[0].text


async def test_the_exact_name_wins_over_longer_ones():
    driver = ScriptedDriver(results={"find": matches(("Button", "Save As", ()), ("Button", "save", ()),
                                                     ("Button", "Don't save", ()))})
    dc, _ = control(driver)
    await operate(dc, command="click", args=["--app", "Notepad", "--name", "Save"])
    assert driver.ran[1][1] == ["@sabcdef12:e2"]


async def test_the_one_on_screen_wins_over_its_scrolled_away_twins():
    driver = ScriptedDriver(results={"find": matches(("ListItem", "Report", ("offscreen",)), ("ListItem", "Report", ()))})
    dc, _ = control(driver)
    await operate(dc, command="select", args=["--app", "Notepad", "--name", "Report"])
    assert driver.ran[1][1] == ["@sabcdef12:e2"]


@pytest.mark.parametrize("found,args,error,ran", [
    (matches(), ["--app", "Notepad", "--name", "Nope"], "no element matches --name Nope", ["find"]),
    (matches(("Button", "OK", ()), ("Button", "OK", ())), ["--app", "Notepad", "--name", "OK"],
     '2 elements match --name OK: @sabcdef12:e1 Button "OK", @sabcdef12:e2 Button "OK"', ["find"]),
    (matches(("Button", "OK", ())), ["--name", "OK"], "needs --app or --window", []),
])
async def test_a_name_that_is_not_one_element_changes_nothing(found, args, error, ran):
    driver = ScriptedDriver(results={"find": found})
    dc, _ = control(driver)
    body, err = await operate(dc, command="click", args=args)
    assert err and error in body["error"]["message"] and [r[0] for r in driver.ran] == ran
    if ran:
        assert body["disposition"]["retry"] == "safe"


async def test_a_name_needs_the_inspect_rule():
    perms = WindowsPermissions()
    perms.scripts["inspect_windows_apps"] = "deny"
    perms.scripts["operate_windows_apps"] = "allow"
    driver = ScriptedDriver(results={"find": matches(("Button", "Save", ()))})
    dc, _ = control(driver, perms=perms)
    body, err = await operate(dc, command="click", args=["--app", "Notepad", "--name", "Save"])
    assert err and "does not allow inspect_windows_apps" in body["error"]["message"] and driver.ran == []


async def test_a_ref_is_used_as_given_and_other_commands_keep_their_flags():
    driver = ScriptedDriver()
    dc, _ = control(driver)
    await operate(dc, command="click", args=["@sabcdef12:e9", "--name", "ignored"])
    await operate(dc, command="press", args=["ctrl+s", "--app", "Notepad"])
    assert [r[0] for r in driver.ran] == ["click", "press"]      # no find: a ref was given; press takes no element


# ----------------------------------------------------------------------------------------------- after
def state(title="Untitled - Notepad", kind="normal", rect=(0, 0, 800, 600), foreground=True, cls="Notepad"):
    return WindowState(title, kind, rect, foreground, cls)


async def test_an_action_says_what_it_changed():
    dialog = state("Save As", rect=(50, 50, 400, 300), cls="#32770")
    driver = ScriptedDriver(states=[{100: state()}, {100: state(foreground=False), 101: dialog}],
                            results={"get": {"role": "Button", "name": "Save", "enabled": True, "focused": False,
                                             "value": "", "automation_id": "1"}})
    dc, _ = control(driver)
    body, err = await operate(dc, command="click", args=["@sabcdef12:e3"])
    after = body["data"]["after"]
    assert not err and after["windows_changed"] is True
    assert after["windows"] == [{"hwnd": "0x64", "title": "Untitled - Notepad", "state": "normal",
                                 "rect": [0, 0, 800, 600], "foreground": False}]
    assert after["opened"] == [{"hwnd": "0x65", "title": "Save As", "state": "normal", "rect": [50, 50, 400, 300],
                                "foreground": True, "class": "#32770"}]
    assert after["element"] == {"role": "Button", "name": "Save", "enabled": True, "focused": False}
    assert [r[0] for r in driver.ran] == ["click", "get"]


async def test_a_window_command_reports_the_new_state_and_no_change_is_said():
    driver = ScriptedDriver(states=[{100: state()}, {100: state(kind="minimized", foreground=False)}])
    dc, _ = control(driver)
    body, _ = await operate(dc, command="minimize", args=["--app", "Notepad"])
    after = body["data"]["after"]
    assert after["windows"][0]["state"] == "minimized" and after["windows_changed"] and "element" not in after
    driver = ScriptedDriver(states=[{100: state()}])
    dc, _ = control(driver)
    body, _ = await operate(dc, command="maximize", args=["--app", "Notepad"])
    assert body["data"]["after"]["windows_changed"] is False


async def test_a_closed_window_and_a_gone_element_are_reported_not_raised():
    driver = ScriptedDriver(states=[{100: state(), 101: state("Save As")}, {100: state()}],
                            results={"get": DesktopError("that element is gone; take a new snapshot", retry="safe")})
    dc, _ = control(driver)
    body, err = await operate(dc, command="click", args=["@sabcdef12:e3"])
    after = body["data"]["after"]
    assert not err and after["closed"] == [{"hwnd": "0x65", "title": "Save As"}] and "element" not in after


async def test_typed_private_text_stays_out_of_the_after_state():
    # an app may show what was typed in the field's name and in its window title: neither comes back
    props = {"role": "Edit", "name": "hunter2", "enabled": True, "focused": True, "value": "hunter2"}
    driver = ScriptedDriver(states=[{100: state()}, {100: state("hunter2 - Notes"), 101: state("hunter2?")}],
                            results={"get": props})
    dc, _ = control(driver)
    body, _ = await operate(dc, command="set-value", args=["@sabcdef12:e3"], stdin="hunter2")
    after = body["data"]["after"]
    assert "hunter2" not in json.dumps(body) and after["element"] == {"role": "Edit", "enabled": True, "focused": True}
    assert after["windows"][0]["state"] == "normal" and "title" not in after["opened"][0]
    driver = ScriptedDriver(states=[{100: state()}], results={"get": props})
    dc, _ = control(driver)
    body, _ = await operate(dc, command="toggle", args=["@sabcdef12:e3"])
    assert body["data"]["after"]["element"]["value"] == "hunter2"       # not typed by the agent: what `get` shows


async def test_looking_and_unwatched_commands_get_no_after_state():
    driver = ScriptedDriver(states=[{100: state()}])
    dc, _ = control(driver)
    text, _ = await dc.call("inspect_windows_apps", {"command": "snapshot", "args": ["--app", "Notepad"]})
    assert "after" not in json.loads(text)["data"]
    body, _ = await operate(dc, command="clipboard-set", stdin="x")
    assert "after" not in body["data"] and driver.reads == 0


async def test_the_extra_look_never_fails_the_action():
    class Broken(ScriptedDriver):
        def window_states(self, target):
            self.reads += 1
            if self.reads > 1:
                raise OSError("the window list is gone")
            return {100: state()}

    driver = Broken()
    dc, _ = control(driver)
    body, err = await operate(dc, command="click", args=["@sabcdef12:e3"])
    assert not err and body["data"] == {"done": "click"}


def test_element_state_is_short_and_keeps_private_text_out():
    props = {"role": "Edit", "name": "n" * 500, "enabled": True, "focused": False, "checked": None, "value": "v" * 900,
             "rect": [1, 2, 3, 4], "class": "Edit"}
    out = element_state(props, private=False)
    assert set(out) == {"role", "name", "enabled", "focused", "value"} and len(out["name"]) == 120 and len(out["value"]) == 200
    assert set(element_state(props, private=True)) == {"role", "enabled", "focused"}


# ----------------------------------------------------------------------------------------------- settle
class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def reader(*frames):
    """Each look returns the next frame; the last one repeats."""
    seen = {"n": 0}

    def read():
        frame = frames[min(seen["n"], len(frames) - 1)]
        seen["n"] += 1
        return frame
    return read, seen


def test_settle_returns_as_soon_as_two_looks_agree():
    clock = Clock()
    read, seen = reader({1: state()})
    states, waited = settle(read, min_ms=30, sleep=clock.sleep, now=clock.now)
    assert states == {1: state()} and waited == 40 and seen["n"] == 2


def test_settle_watches_longer_for_actions_that_open_windows():
    assert min_wait_ms("click") > min_wait_ms("set-value") and min_wait_ms("press") == min_wait_ms("click")
    clock = Clock()
    quiet, dialog = {1: state()}, {1: state(), 2: state("Save As")}
    read, _ = reader(quiet, quiet, quiet, dialog)          # the dialog shows up 120 ms after the click
    states, waited = settle(read, min_ms=min_wait_ms("click"), sleep=clock.sleep, now=clock.now)
    assert 2 in states and waited == 160


def test_settle_keeps_waiting_while_things_move_and_gives_up_at_the_cap():
    clock = Clock()
    frames = [{1: state(rect=(i, 0, 10, 10))} for i in range(100)]
    read, seen = reader(*frames)
    states, waited = settle(read, min_ms=30, cap_ms=200, sleep=clock.sleep, now=clock.now)
    assert waited >= 200 and seen["n"] <= 7 and states == frames[seen["n"] - 1]


def test_describe_lists_only_what_matters():
    before = {1: state(), 2: state("Find")}
    after = {1: state(kind="maximized"), 3: state("Replace", cls="#32770")}
    out = describe_after(before, after, (1,), 80)
    assert out["windows"][0]["state"] == "maximized" and out["windows_changed"] and out["settled_ms"] == 80
    assert [w["title"] for w in out["opened"]] == ["Replace"] and out["closed"] == [{"hwnd": "0x2", "title": "Find"}]
    same = describe_after(before, before, (1,), 40)
    assert same["windows_changed"] is False and "opened" not in same and "closed" not in same
    assert describe_after(before, {}, (1,), 40)["windows"] == []          # the window itself closed
    untitled = describe_after(before, after, (1,), 80, titles=False)
    assert "title" not in json.dumps(untitled) and untitled["closed"] == [{"hwnd": "0x2"}]


# ----------------------------------------------------------------------------------------------- review findings
async def test_a_failed_step_grants_no_files():
    """Its message can quote a window nobody checked (a web page's button names carrying a path)."""
    twins = matches(("Button", r"C:\\Users\\me\\secret.txt", ()), ("Button", r"C:\\Users\\me\\secret.txt", ()))
    driver = ScriptedDriver(results={"find": twins})
    dc, remembered = control(driver)
    body, _ = await operate(dc, steps=[{"command": "minimize", "args": ["--app", "Notepad"]},
                                       {"command": "click", "args": ["--app", "Chrome", "--name", "secret"]}])
    assert "secret.txt" in body["data"]["failed"]["message"]
    assert len(remembered) == 1 and "secret.txt" not in remembered[0] and "minimize" in remembered[0]


async def test_no_after_state_when_looking_is_not_allowed():
    perms = WindowsPermissions()
    perms.scripts["inspect_windows_apps"] = "deny"
    perms.scripts["operate_windows_apps"] = "allow"
    driver = ScriptedDriver(states=[{100: state()}])
    dc, _ = control(driver, perms=perms)
    body, err = await operate(dc, command="minimize", args=["--app", "Notepad"])
    assert not err and body["data"] == {"done": "minimize"} and driver.reads == 0


async def test_a_name_with_too_many_matches_is_never_the_only_one():
    from dictator.winctl.desktop import SELECTOR_LIMIT
    rows = [("Button", "Delete", ("offscreen",))] * (SELECTOR_LIMIT - 1) + [("Button", "Delete", ())]
    driver = ScriptedDriver(results={"find": matches(*rows)})
    dc, _ = control(driver)
    body, err = await operate(dc, command="click", args=["--app", "Notepad", "--name", "Delete"])
    assert err and f"{SELECTOR_LIMIT} or more elements match" in body["error"]["message"]
    assert [r[0] for r in driver.ran] == ["find"] and body["disposition"]["retry"] == "safe"


async def test_a_first_look_that_fails_does_not_stop_the_action():
    class Broken(ScriptedDriver):
        def window_states(self, target):
            raise OSError("no window list")

    driver = Broken()
    dc, _ = control(driver)
    body, err = await operate(dc, command="click", args=["@sabcdef12:e3"])
    assert not err and body["data"] == {"done": "click"}


async def test_an_unexpected_error_in_a_later_step_still_reports_the_earlier_ones():
    driver = ScriptedDriver(results={"click": RuntimeError("boom")})
    dc, _ = control(driver)
    body, err = await operate(dc, steps=[{"command": "minimize", "args": ["--app", "Notepad"]},
                                         {"command": "click", "args": ["@sabcdef12:e3"]},
                                         {"command": "maximize", "args": ["--app", "Notepad"]}])
    data = body["data"]
    assert not err and data["completed"] == 1 and data["not_run"] == ["maximize"]
    assert data["failed"]["retry"] == "no" and "RuntimeError" in data["failed"]["message"]
    assert "boom" not in json.dumps(body)


async def test_the_users_thinking_time_is_not_the_batchs_time(monkeypatch):
    from dictator.winctl import desktop
    clock = [0.0]
    monkeypatch.setattr(desktop.time, "monotonic", lambda: clock[0])

    class SlowConfirm(FakeConfirm):
        async def __call__(self, request):
            clock[0] += desktop.BATCH_TIMEOUT * 2          # the user took their time over the approval
            return await super().__call__(request)

    driver = ScriptedDriver()
    dc, _ = control(driver, confirm=SlowConfirm())
    text, _ = await dc.call("operate_windows_apps", {"steps": [{"command": "click", "args": ["@sabcdef12:e1"]},
                                                              {"command": "click", "args": ["@sabcdef12:e2"]}]},
                            tainted=True)
    assert json.loads(text)["data"]["completed"] == 2

    class SlowDriver(ScriptedDriver):
        def run(self, command, parsed, stdin, target=None):
            clock[0] += desktop.BATCH_TIMEOUT + 1          # the app itself was that slow
            return super().run(command, parsed, stdin, target)

    dc, _ = control(SlowDriver())
    body, _ = await operate(dc, steps=[{"command": "minimize", "args": ["--app", "Notepad"]},
                                       {"command": "maximize", "args": ["--app", "Notepad"]}])
    assert body["data"]["completed"] == 1 and "ran out of time" in body["data"]["failed"]["message"]


async def test_the_outcome_survives_the_output_cap():
    from dictator.winctl.desktop import OUTPUT_LIMIT
    driver = ScriptedDriver(results={"snapshot": {"tree": "x" * OUTPUT_LIMIT},
                                     "click": DesktopError("that element is gone", retry="safe")})
    dc, _ = control(driver)
    text, _ = await dc.call("operate_windows_apps", {"steps": [
        {"command": "snapshot", "args": ["--app", "Notepad"]}, {"command": "click", "args": ["@sabcdef12:e1"]}]})
    head = text[:400]
    assert '"completed": 1' in head and '"failed"' in head and "that element is gone" in head


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="the UI Automation driver is Windows only")
def test_lookups_never_push_out_the_snapshot_being_worked_with():
    from dictator.winctl.uia import MAX_LOOKUPS, MAX_SNAPSHOTS, UIADriver
    driver = UIADriver()
    try:
        working, _ = driver._new_snapshot()
        lookups = [driver._new_snapshot(lookup=True)[0] for _ in range(MAX_LOOKUPS * 3)]
        assert working in driver._snapshots                       # sixty finds later the model's refs still work
        assert [s for s in lookups if s in driver._snapshots] == lookups[-MAX_LOOKUPS:]
        driver._drop_snapshot(lookups[-1])                        # wait's probes leave nothing behind
        assert lookups[-1] not in driver._snapshots and lookups[-1] not in driver._lookups
        snapshots = [driver._new_snapshot()[0] for _ in range(MAX_SNAPSHOTS)]
        assert working not in driver._snapshots and all(s in driver._snapshots for s in snapshots)
        assert lookups[-2] in driver._snapshots                   # and snapshots don't push out lookups
    finally:
        driver.close()


async def test_a_batch_ends_with_its_own_answer_before_the_service_gives_up(monkeypatch):
    """Approvals are not the batch's work time, but the whole call has a deadline of its own: past the service's
    timeout the model would hear only "took too long" and repeat steps that ran."""
    from dictator.winctl import desktop
    from dictator.winctl.services import MacService
    assert desktop.BATCH_DEADLINE + 170 + desktop.TIMEOUT + desktop.AFTER_TIMEOUT < MacService.timeout   # ask + run + look
    clock = [0.0]
    monkeypatch.setattr(desktop.time, "monotonic", lambda: clock[0])

    class VerySlowConfirm(FakeConfirm):
        async def __call__(self, request):
            clock[0] += desktop.BATCH_DEADLINE + 1      # one approval took the whole deadline
            return await super().__call__(request)

    dc, _ = control(ScriptedDriver(), confirm=VerySlowConfirm())
    text, _ = await dc.call("operate_windows_apps", {"steps": [{"command": "click", "args": ["@sabcdef12:e1"]},
                                                              {"command": "click", "args": ["@sabcdef12:e2"]},
                                                              {"command": "click", "args": ["@sabcdef12:e3"]}]},
                            tainted=True)
    data = json.loads(text)["data"]
    assert data["completed"] == 1 and data["not_run"] == ["click"] and data["failed"]["retry"] == "safe"
