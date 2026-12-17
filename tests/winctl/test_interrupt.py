"""Esc twice stops the agent, the user's own input pauses it (winctl/interrupt.py). No real hook or input here:
the watch is a fake and the user's input is fed to the arbiter and to Interrupts.verdict directly."""
import asyncio
import sys
import time

import pytest

from dictator.winctl.interrupt import (
    AGENT_MARKER,
    ESC,
    PAUSED,
    STOPPED,
    UNKNOWN_RUN_PAUSE,
    VOICE_MARKER,
    Arbiter,
    InputWatch,
    Interrupts,
    Verdict,
)

# --- Arbiter ------------------------------------------------------------------------------------------------------

def press(a, vk, at, extra=0):
    """A full press: down, then up."""
    verdict = a.key(vk, extra, at, True)
    a.key(vk, extra, at + 0.05, False)
    return verdict


def test_two_user_esc_presses_within_a_second_stop():
    a = Arbiter()
    assert press(a, ESC, 10.0) == Verdict("takeover", "esc")
    assert press(a, ESC, 10.8) == Verdict("stop", "esc")


def test_esc_presses_further_apart_only_take_over():
    a = Arbiter()
    press(a, ESC, 10.0)
    assert press(a, ESC, 11.5) == Verdict("takeover", "esc")
    assert press(a, ESC, 12.0) == Verdict("stop", "esc")      # the second of a new pair


def test_holding_esc_down_is_one_press_not_two():
    a = Arbiter()
    assert a.key(ESC, 0, 1.0) == Verdict("takeover", "esc")
    for i in range(1, 20):                                   # auto-repeat while it is held
        assert a.key(ESC, 0, 1.0 + i * 0.03) is None
    a.key(ESC, 0, 1.7, False)
    assert press(a, ESC, 1.9) == Verdict("stop", "esc")       # released and pressed again: the second press


def test_the_agents_own_and_dictations_keys_never_count():
    a = Arbiter()
    for extra in (AGENT_MARKER, VOICE_MARKER):
        assert press(a, ESC, 1.0, extra) is None
        assert press(a, ESC, 1.1, extra) is None
        assert press(a, 0x41, 1.2, extra) is None
    assert press(a, ESC, 1.3) == Verdict("takeover", "esc")    # the agent's Esc did not arm the pair


def test_an_esc_injected_by_the_agent_between_two_user_presses_does_not_break_the_pair():
    a = Arbiter()
    press(a, ESC, 1.0)
    press(a, ESC, 1.2, AGENT_MARKER)
    assert press(a, ESC, 1.5) == Verdict("stop", "esc")


def test_other_keys_and_buttons_take_over():
    a = Arbiter()
    assert a.key(0x41, 0, 1.0) == Verdict("takeover", "key")
    assert a.button(1.0) == Verdict("takeover", "mouse")


def test_small_cursor_jitter_is_ignored_and_real_travel_takes_over():
    a = Arbiter(move_px=24)
    assert a.moved(3, 4, 1.0) is None          # 5 px
    assert a.moved(0, 0, 1.0) is None
    assert a.moved(9, 12, 1.1) is None         # 20 px in all
    a.reset()
    assert a.moved(10, 0, 1.0) is None
    assert a.moved(14, 0, 1.1) == Verdict("takeover", "mouse")
    assert a.moved(5, 0, 1.2) is None          # travel starts again after a verdict


# --- Interrupts ---------------------------------------------------------------------------------------------------

class FakeWatch:
    def __init__(self, cb):
        self.cb = cb
        self.armed = False
        self.arms = 0

    def arm(self):
        self.armed = True
        self.arms += 1

    def disarm(self):
        self.armed = False


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def interrupts(*, pause=True, grace=20.0):
    clock = Clock()
    stopped, paused = [], []
    i = Interrupts(pause_enabled=lambda: pause, on_stop=stopped.append, on_takeover=paused.append, watch=FakeWatch,
                   now=clock, grace=grace)
    return i, clock, stopped, paused


async def settle():
    for _ in range(3):
        await asyncio.sleep(0)


async def test_disarmed_until_the_agent_acts_and_armed_while_it_does():
    i, _clock, _s, _p = interrupts()
    assert not i.armed
    with i.acting("chat:a", 1.0):
        assert i.armed
    assert i.armed            # the grace period: the model thinks between steps
    i.close()
    assert not i.armed


async def test_takeover_pauses_the_acting_run_until_the_next_run():
    i, _clock, stopped, paused = interrupts()
    with i.acting("chat:a", 1.0):
        i.verdict(Verdict("takeover", "mouse"))
    await settle()
    assert paused == [["chat:a"]] and stopped == []
    assert i.halted("chat:a", 1.0) == PAUSED
    assert i.halted("chat:a", 2.0) is None          # the user wrote again: a new run is free
    assert i.halted("chat:a", 1.0) is None          # and the old pause is gone for good
    i.close()


async def test_esc_twice_stops_and_cancels_tracked_tasks():
    i, _clock, stopped, _p = interrupts()

    async def script():
        await asyncio.sleep(30)

    with i.acting("chat:a", 1.0):
        task = asyncio.create_task(script())
        i.track("chat:a", task)
        i.verdict(Verdict("stop", "esc"))
        await settle()
    assert stopped == [["chat:a"]]
    assert task.cancelled()
    assert i.halted("chat:a", 1.0) == STOPPED
    i.close()


async def test_a_stop_after_a_pause_still_stops_but_a_pause_after_a_stop_changes_nothing():
    i, _clock, stopped, paused = interrupts()
    with i.acting("chat:a", 1.0):
        i.verdict(Verdict("takeover", "esc"))
        i.verdict(Verdict("stop", "esc"))
        i.verdict(Verdict("takeover", "key"))
    await settle()
    assert paused == [["chat:a"]] and stopped == [["chat:a"]]
    assert i.halted("chat:a", 1.0) == STOPPED
    i.close()


async def test_the_pause_switch_off_ignores_takeover_but_never_esc_twice():
    i, _clock, stopped, paused = interrupts(pause=False)
    with i.acting("chat:a", 1.0):
        i.verdict(Verdict("takeover", "mouse"))
        assert i.halted("chat:a", 1.0) is None
        i.verdict(Verdict("stop", "esc"))
    await settle()
    assert paused == [] and stopped == [["chat:a"]]
    i.close()


async def test_only_runs_that_used_the_pc_recently_are_halted():
    i, clock, _s, paused = interrupts(grace=20.0)
    with i.acting("chat:old", 1.0):
        pass
    clock.t += 25                                    # chat:old has been quiet longer than the grace
    with i.acting("chat:new", 5.0):
        i.verdict(Verdict("takeover", "key"))
    await settle()
    assert paused == [["chat:new"]]
    assert i.halted("chat:old", 1.0) is None
    i.close()


async def test_a_call_without_a_run_id_is_paused_for_a_while_only():
    i, clock, _s, _p = interrupts()
    with i.acting("cli", 0.0):
        i.verdict(Verdict("takeover", "key"))
    assert i.halted("cli", 0.0) == PAUSED
    clock.t += UNKNOWN_RUN_PAUSE + 1
    assert i.halted("cli", 0.0) is None
    i.close()


async def test_the_watch_disarms_after_the_grace_period():
    i, clock, _s, _p = interrupts(grace=0.01)
    with i.acting("chat:a", 1.0):
        pass
    clock.t += 1
    await asyncio.sleep(0.05)
    assert not i.armed


# --- wired into the mac service and desktop control ---------------------------------------------------------------

from dictator.contracts import ToolContext  # noqa: E402
from dictator.winctl.desktop import DesktopControl, DesktopError, _halting, halt_check  # noqa: E402
from dictator.winctl.policy import WindowsPermissions  # noqa: E402
from dictator.winctl.powershell import PowerShellTool  # noqa: E402
from dictator.winctl.services import MacService  # noqa: E402

from .conftest import FakeConfirm  # noqa: E402


class SlowRunner:
    def __init__(self):
        self.started = asyncio.Event()
        self.cancelled = False

    async def __call__(self, script, timeout):
        self.started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return {"exit_code": 0, "stdout": "late"}


class StepDriver:
    def __init__(self):
        self.ran = []

    def target(self, command, parsed):
        return None

    def run(self, command, parsed, stdin, target=None):
        self.ran.append(command)
        return {"done": command}

    def running(self, exe):
        return True

    async def submit(self, fn):
        return fn()


def mac_service(interrupts, runner=None, driver=None):
    perms = WindowsPermissions()
    perms.scripts["run_powershell"] = "allow"
    perms.scripts["operate_windows_apps"] = "allow"
    confirm = FakeConfirm()
    ps = PowerShellTool(permissions=lambda: perms, confirm=confirm, runner=runner or SlowRunner(),
                        elevated=lambda: False)
    desktop = DesktopControl(driver=driver or StepDriver(), permissions=lambda: perms, confirm=confirm, own_pid=1,
                             self_elevated=lambda: False, secure_desktop=lambda: False, locked=lambda: False)
    return MacService(broker=None, powershell=ps, desktop=desktop, files=None, confirm=confirm,  # type: ignore[arg-type]
                      interrupts=interrupts)


CTX = ToolContext(chat="me", session_key="chat:me", run_started=1.0)


async def test_esc_twice_kills_a_running_script_and_says_so():
    i, _clock, stopped, _p = interrupts()
    runner = SlowRunner()
    mac = mac_service(i, runner)
    call = asyncio.create_task(mac.call("run_powershell", {"script": "Start-Sleep 30"}, CTX))
    await runner.started.wait()
    i.verdict(Verdict("stop", "esc"))
    result = await asyncio.wait_for(call, 2)
    assert not result.ok and result.error == STOPPED
    assert runner.cancelled and stopped == [["chat:me"]]
    # the rest of this run may not act; the user's next message (a new run) may
    assert (await mac.call("operate_windows_apps", {"command": "press", "args": ["ctrl+s"]}, CTX)).error.startswith(
        "The user pressed Esc twice")
    i.close()


async def test_a_takeover_refuses_the_runs_next_desktop_and_powershell_calls():
    i, _clock, _s, paused = interrupts()
    driver = StepDriver()
    mac = mac_service(i, driver=driver)
    first = await mac.call("operate_windows_apps", {"command": "press", "args": ["ctrl+s"]}, CTX)
    assert first.ok
    i.verdict(Verdict("takeover", "mouse"))           # within the grace period after the action
    await settle()
    assert paused == [["chat:me"]]
    for action, args in (("operate_windows_apps", {"command": "press", "args": ["ctrl+s"]}),
                         ("inspect_windows_apps", {"command": "list-apps"}),
                         ("run_powershell", {"script": "Get-Date"})):
        result = await mac.call(action, args, CTX)
        assert not result.ok and "took over the PC" in result.error, action
    assert driver.ran == ["press"]
    nxt = ToolContext(chat="me", session_key="chat:me", run_started=2.0)
    assert (await mac.call("operate_windows_apps", {"command": "press", "args": ["ctrl+s"]}, nxt)).ok
    i.close()


async def test_a_batch_stops_at_the_step_after_the_user_took_over():
    i, _clock, _s, _p = interrupts()

    class Driver(StepDriver):
        def run(self, command, parsed, stdin, target=None):
            super().run(command, parsed, stdin, target)
            if len(self.ran) == 1:
                i.verdict(Verdict("takeover", "key"))   # the user starts typing during step 1
            return {"done": command}

    driver = Driver()
    mac = mac_service(i, driver=driver)
    steps = {"steps": [{"command": "press", "args": ["ctrl+s"]}, {"command": "press", "args": ["ctrl+w"]}]}
    result = await mac.call("operate_windows_apps", steps, CTX)
    data = result.result["data"]
    assert result.ok and data["completed"] == 1
    assert "took over the PC" in data["failed"]["message"]
    assert driver.ran == ["press"]
    i.close()


def test_key_sending_stops_between_batches_once_halted():
    state = {"halted": None}
    sent = []

    def send_two_batches():
        halt_check()            # batch 1: free
        sent.append(1)
        state["halted"] = PAUSED  # the user took over meanwhile
        halt_check()            # batch 2: stopped
        sent.append(2)

    with pytest.raises(DesktopError) as e:
        _halting(lambda: state["halted"], send_two_batches)
    assert str(e.value) == PAUSED and sent == [1]
    halt_check()                # outside a command nothing is checked


async def test_the_mouse_leaving_an_answered_approval_is_not_a_takeover():
    i, clock, _s, paused = interrupts()

    async def confirm(request):
        return "approved"

    asking = i.quiet(confirm)
    with i.acting("chat:a", 1.0):
        assert await asking(object()) == "approved"
        i.verdict(Verdict("takeover", "mouse"))       # right after the click
        assert i.halted("chat:a", 1.0) is None
        clock.t += 5
        i.verdict(Verdict("takeover", "mouse"))       # later: a real takeover
    await settle()
    assert paused == [["chat:a"]]
    i.close()


async def test_a_call_without_a_run_id_never_ends_a_real_runs_stop():
    i, clock, _s, _p = interrupts()
    with i.acting("chat:a", 1.0):
        i.verdict(Verdict("stop", "esc"))
    assert i.halted("chat:a", 0.0) == STOPPED               # a late call that lost its run id
    clock.t += UNKNOWN_RUN_PAUSE * 10
    assert i.halted("chat:a", 0.0) == STOPPED
    assert i.halted("chat:a", 1.0) == STOPPED
    assert i.halted("chat:a", 2.0) is None                  # the user's next message
    i.close()


async def test_a_background_script_is_stopped_by_esc_twice_but_never_paused():
    i, _clock, stopped, paused = interrupts()
    with i.acting("chat:a", 1.0, screen=False):
        i.verdict(Verdict("takeover", "mouse"))
        assert i.halted("chat:a", 1.0) is None
        i.verdict(Verdict("stop", "esc"))
    assert paused == [] and stopped == [["chat:a"]]
    with i.acting("chat:b", 1.0, screen=False):
        pass
    with i.acting("chat:b", 1.0):                           # the same run then used the screen: pausable
        i.verdict(Verdict("takeover", "key"))
    assert paused == [["chat:b"]]
    i.close()


def test_slow_cursor_drift_does_not_add_up():
    a = Arbiter(move_px=24)
    for k in range(200):                                    # 1 px jitter every half second, for 100 s
        assert a.moved(1, 0, k * 0.5) is None
    assert a.moved(5, 0, 200.0) is None
    for k in range(40):                                     # 5 px every two seconds
        assert a.moved(5, 0, 300 + k * 2.0) is None
    assert a.moved(20, 0, 400.0) is None and a.moved(10, 0, 400.5) == Verdict("takeover", "mouse")


async def test_the_watch_threads_verdicts_reach_the_loop():
    i, _clock, _s, paused = interrupts()
    with i.acting("chat:a", 1.0):
        import threading
        t = threading.Thread(target=i._from_watch, args=(Verdict("takeover", "key"),))
        t.start()
        t.join()
        assert i.halted("chat:a", 1.0) is None              # not decided on the watch thread
        await settle()
    assert paused == [["chat:a"]] and i.halted("chat:a", 1.0) == PAUSED
    i.close()


async def test_esc_twice_still_stops_right_after_an_approval():
    i, _clock, stopped, _p = interrupts()

    async def confirm(request):
        return "declined"

    with i.acting("chat:a", 1.0):
        await i.quiet(confirm)(object())
        i.verdict(Verdict("stop", "esc"))
    await settle()
    assert stopped == [["chat:a"]]
    i.close()


@pytest.mark.skipif(sys.platform != "win32", reason="the low-level hook is Windows only")
def test_the_real_watch_installs_its_hook_and_goes_away():
    seen = []
    logged = []
    watch = InputWatch(seen.append, log=logged.append)
    watch.arm()
    try:
        assert watch.armed
        time.sleep(0.1)
    finally:
        watch.disarm()
    assert not watch.armed
    assert not [m for m in logged if "no keyboard hook" in m]


async def test_an_approved_command_does_not_run_once_the_run_was_halted_meanwhile():
    i, _clock, _s, _p = interrupts()
    driver = StepDriver()

    class Approve(FakeConfirm):
        async def __call__(self, request):
            i.verdict(Verdict("stop", "esc"))         # the user pressed Esc twice while the approval waited
            return await super().__call__(request)

    mac = mac_service(i, driver=driver)
    mac.desktop.confirm = Approve()
    mac.desktop.permissions().scripts["operate_windows_apps"] = "confirm"
    result = await mac.call("operate_windows_apps", {"command": "press", "args": ["ctrl+s"]}, CTX)
    assert not result.ok and "Esc twice" in result.error
    assert driver.ran == []
    i.close()


def test_a_command_the_helper_broke_off_reports_the_halt():
    from dictator.winctl.desktop import DesktopError, _halting
    reasons = iter([None, PAUSED])

    def typing():
        raise DesktopError("the user took the PC back (...), so the rest of the keys weren't sent", retry="safe")

    try:
        _halting(lambda: next(reasons), typing)
    except DesktopError as e:
        assert str(e) == PAUSED


async def test_the_mouse_on_its_way_to_an_approval_is_not_a_takeover_but_keys_elsewhere_are():
    i, _clock, _s, paused = interrupts()
    seen = []

    async def confirm(request):
        i.verdict(Verdict("takeover", "mouse"))      # crossing the agent's app on the way to Allow
        seen.append(i.halted("chat:a", 1.0))
        i.verdict(Verdict("takeover", "key"))        # typing into another app meanwhile: a real takeover
        seen.append(i.halted("chat:a", 1.0))
        return "approved"

    with i.acting("chat:a", 1.0):
        await i.quiet(confirm)(object())
    assert seen == [None, PAUSED]
    i.close()


async def test_a_script_approved_after_the_run_was_paused_does_not_run():
    from dictator.winctl.powershell import PowerShellError, PowerShellTool
    ran = []

    async def runner(script, timeout):
        ran.append(script)
        return {"exit_code": 0}

    perms = WindowsPermissions()
    perms.scripts["run_powershell"] = "confirm"
    tool = PowerShellTool(permissions=lambda: perms, confirm=FakeConfirm(), runner=runner, elevated=lambda: False)
    with pytest.raises(PowerShellError) as e:
        await tool.call({"script": "Get-Date"}, chat="c", halted=lambda: PAUSED)
    assert str(e.value) == PAUSED and ran == []
    assert await tool.call({"script": "Get-Date"}, chat="c", halted=lambda: None) == {"exit_code": 0}
