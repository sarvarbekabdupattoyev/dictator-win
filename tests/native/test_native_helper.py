"""NativeHelper (the supervisor) against tests/native/fake_helper.py: every way a helper can behave or break."""
from __future__ import annotations

import asyncio
import os
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from dictator.contracts import NATIVE_DROPPED_EVENT, NATIVE_STATE_EVENT, NativeError, NativeHelperLike
from dictator.native import helper as helper_mod
from dictator.native import install
from dictator.native.helper import NativeHelper, Timings
from dictator.native.locate import Located
from dictator.native.settings import SettingsStore

from .proc import alive

FAKE = Path(__file__).with_name("fake_helper.py")
# quick pings and restarts; a pong may take 3 s (a busy machine running the whole suite must not look hung)
FAST = Timings(hello=10.0, ping_interval=0.3, ping_timeout=3.0, missed_pings=2, backoff_first=0.05,
               backoff_max=0.2, crash_window=60.0, crash_limit=4, stop_grace=1.0)


def wait_for(predicate, timeout: float = 15.0, what: str = "condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    pytest.fail(f"timed out waiting for {what}")


class Rig:
    def __init__(self, tmp_path: Path):
        self.tmp = tmp_path
        self.lines: list[str] = []
        self.helpers: list[NativeHelper] = []

    def log(self, message: str) -> None:
        self.lines.append(message)

    def make(self, *args: str, timings: Timings = FAST, enabled: bool = True, **modes: str) -> NativeHelper:
        store = SettingsStore(self.tmp / f"native-{len(self.helpers)}.json")
        store.update(enabled=enabled, **modes)
        h = NativeHelper(store, log=self.log, command=[sys.executable, str(FAKE), *args], timings=timings)
        self.helpers.append(h)
        return h

    def journal(self, needle: str) -> list[str]:
        return [line for line in list(self.lines) if needle in line]

    def launches(self) -> int:
        try:
            return int((self.tmp / "state" / "launches").read_text())
        except OSError:
            return 0


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path)
    yield r
    for h in r.helpers:
        h.close()


def state_dir(rig: Rig) -> list[str]:
    return ["--state", str(rig.tmp / "state")]


# ---------------------------------------------------------------------------------------------------- basics

def test_start_call_and_stop(rig):
    h = rig.make()
    assert isinstance(h, NativeHelperLike)
    assert h.status().state == "off"
    with pytest.raises(NativeError) as e:
        h.call("sys.ping")
    assert e.value.code == "not_running"
    h.start()
    assert h.wait_ready(15)
    st = h.status()
    assert st.state == "ready" and st.version == "0.0.0-fake" and "sys" in st.features and st.error == ""
    assert h.call("sys.ping") == {"pong": True}
    assert h.call("test.echo", {"a": [1, "б"]}) == {"a": [1, "б"]}
    pid = h.call("test.pid")["pid"]
    with pytest.raises(NativeError) as e:
        h.call("test.error", {"code": "denied", "message": "UIPI"})
    assert (e.value.code, e.value.message) == ("denied", "UIPI")
    with pytest.raises(NativeError) as e:
        h.call("nope.nothing")
    assert e.value.code == "unknown_method"
    started = time.monotonic()
    h.stop()
    assert time.monotonic() - started < 3
    assert h.status().state == "off" and h.status().features == ()
    assert not alive(pid)
    assert not rig.journal("did not exit")          # it left on sys.shutdown, it was not killed
    with pytest.raises(NativeError):
        h.call("sys.ping")
    h.start()                                       # and starts again
    assert h.wait_ready(15)


def test_concurrent_calls_get_their_own_answers_out_of_order(rig):
    h = rig.make()
    h.start()
    assert h.wait_ready(15)
    results: dict[int, object] = {}

    def worker(n: int) -> None:
        results[n] = h.call("test.sleep", {"ms": (n * 37) % 200, "value": n}, timeout=10)["value"]

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert results == {n: n for n in range(40)}


def test_timeout_then_the_late_answer_is_ignored(rig):
    h = rig.make()
    h.start()
    assert h.wait_ready(15)
    with pytest.raises(NativeError) as e:
        h.call("test.sleep", {"ms": 400, "value": 1}, timeout=0.05)
    assert e.value.code == "timeout"
    time.sleep(0.5)
    assert h.call("test.echo", {"x": 2}) == {"x": 2}
    assert h.status().state == "ready" and h.status().restarts == 0


async def test_acall_does_not_block_the_loop(rig):
    h = rig.make()
    h.start()
    assert await asyncio.to_thread(h.wait_ready, 15)
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0.01)

    task = asyncio.create_task(ticker())
    values = await asyncio.gather(*(h.acall("test.sleep", {"ms": 200, "value": n}) for n in range(5)))
    task.cancel()
    assert [v["value"] for v in values] == list(range(5)) and ticks >= 5
    with pytest.raises(NativeError) as e:
        await h.acall("test.sleep", {"ms": 500}, timeout=0.05)
    assert e.value.code == "timeout"
    assert await h.acall("sys.ping") == {"pong": True}


def test_requests_are_checked_before_sending(rig):
    h = rig.make()
    h.start()
    assert h.wait_ready(15)
    for method, params in (("", None), ("test.echo", {"x": float("inf")}), ("test.echo", [1])):
        with pytest.raises(NativeError) as e:
            h.call(method, params)
        assert e.value.code == "bad_request"
    with pytest.raises(NativeError) as e:
        h.call("test.echo", {"t": "x" * (4 * 1024 * 1024)})
    assert e.value.code == "bad_request"
    assert h.call("sys.ping") == {"pong": True}


def test_a_full_write_queue_is_busy_not_a_blocked_caller(rig, monkeypatch):
    monkeypatch.setattr(helper_mod, "WRITE_QUEUE", 4)
    h = rig.make(timings=Timings(hello=10, ping_interval=60, ping_timeout=1, backoff_first=0.05))
    h.start()
    assert h.wait_ready(15)
    threading.Thread(target=lambda: _quiet(h.call, "test.hang", None, 30), daemon=True).start()
    time.sleep(0.3)                                     # the fake stops reading stdin
    big = {"t": "x" * 200_000}                          # fills the pipe, then the queue
    codes = []
    started = time.monotonic()
    for _ in range(40):
        try:
            h.call("test.echo", big, timeout=0.01)
        except NativeError as e:
            codes.append(e.code)
    assert "busy" in codes and time.monotonic() - started < 5


def _quiet(fn, *args):
    try:
        fn(*args)
    except NativeError:
        pass


# ---------------------------------------------------------------------------------------------------- events

def test_events_reach_subscribers_in_order_and_unsubscribe_works(rig):
    h = rig.make()
    got: list = []
    off = h.on("test.ev", got.append)
    h.start()
    assert h.wait_ready(15)
    h.call("test.emit", {"event": "test.ev", "data": {"n": 1}, "count": 3})
    wait_for(lambda: len(got) == 3, what="3 events")
    assert got == [{"n": 1}] * 3
    off()
    h.call("test.emit", {"event": "test.ev", "data": 2})
    h.call("sys.ping")
    time.sleep(0.2)
    assert len(got) == 3


def test_a_slow_or_broken_subscriber_does_not_stall_calls(rig):
    h = rig.make()
    release = threading.Event()
    h.on("test.slow", lambda _d: release.wait(10))
    h.on("test.bad", lambda _d: 1 / 0)
    h.start()
    assert h.wait_ready(15)
    h.call("test.emit", {"event": "test.slow"})
    h.call("test.emit", {"event": "test.bad"})
    started = time.monotonic()
    assert h.call("sys.ping") == {"pong": True}
    assert time.monotonic() - started < 1
    release.set()
    wait_for(lambda: rig.journal("ZeroDivisionError"), what="the broken subscriber in the journal")


def test_helper_events_cannot_pose_as_state_events(rig):
    h = rig.make()
    states: list = []
    h.on(NATIVE_STATE_EVENT, states.append)
    h.start()
    assert h.wait_ready(15)
    wait_for(lambda: any(s.state == "ready" for s in states), what="ready state event")
    before = len(states)
    h.call("test.emit", {"event": NATIVE_STATE_EVENT, "data": {"state": "failed"}})
    h.call("sys.ping")
    time.sleep(0.2)
    assert len(states) == before
    assert rig.journal("reserved name")


def test_state_events_follow_the_lifecycle(rig):
    h = rig.make()
    states: list[str] = []
    h.on(NATIVE_STATE_EVENT, lambda s: states.append(s.state))
    h.start()
    assert h.wait_ready(15)
    h.stop()
    wait_for(lambda: states[-1:] == ["off"], what="off event")
    assert states == ["starting", "ready", "off"]


# ------------------------------------------------------------------------------------- crashes and restarts

def test_killing_the_helper_by_hand_restarts_it_and_replays_state(rig):
    h = rig.make()
    replays: list[int] = []
    policy = {"value": "v1"}

    def replay() -> None:
        replays.append(1)
        h.call("test.set", {"key": "policy", "value": policy["value"]}, timeout=5)

    h.on_restart(replay)
    states: list[str] = []
    h.on(NATIVE_STATE_EVENT, lambda s: states.append(s.state))
    h.start()
    assert h.wait_ready(15)
    assert replays == []                              # nothing to replay on the first start
    h.call("test.set", {"key": "policy", "value": "v1"})
    pid = h.call("test.pid")["pid"]
    caught: list[NativeError] = []
    waiter = threading.Thread(target=lambda: _catch(caught, h.call, "test.sleep", {"ms": 10_000}, 20))
    waiter.start()
    wait_for(lambda: h._pending, what="the call in flight")
    started = time.monotonic()
    os.kill(pid, signal.SIGTERM)                      # TerminateProcess
    waiter.join(5)
    assert caught and caught[0].code == "lost" and time.monotonic() - started < 3
    wait_for(lambda: h.status().state == "ready", what="the restart")
    assert h.call("test.pid")["pid"] != pid
    assert replays == [1]
    assert h.call("test.get", {"key": "policy"}) == {"value": "v1"}    # replayed into the new process
    st = h.status()
    assert st.restarts == 1 and st.error == "" and rig.journal("exited")
    assert "restarting" in states and states[-1] == "ready"
    assert not alive(pid)


def _catch(into: list, fn, *args):
    try:
        fn(*args)
    except NativeError as e:
        into.append(e)


def test_crash_after_n_requests_restarts_and_recovers(rig):
    h = rig.make(*state_dir(rig), "--faulty", "1", "--crash-after", "3")
    h.start()
    assert h.wait_ready(15)
    wait_for(lambda: h.status().restarts == 1 and h.status().state == "ready", what="crash and restart")
    assert rig.launches() == 2
    assert "exited with code 3" in h.status().error or rig.journal("exited with code 3")
    time.sleep(1.0)
    assert h.status().restarts == 1                   # the second process stays up


def test_a_hung_helper_is_killed_and_restarted(rig):
    t = Timings(hello=10.0, ping_interval=0.3, ping_timeout=0.5, backoff_first=0.05, backoff_max=0.2)
    h = rig.make(*state_dir(rig), "--faulty", "1", timings=t)
    h.start()
    assert h.wait_ready(15)
    pid = h.call("test.pid")["pid"]
    threading.Thread(target=lambda: _quiet(h.call, "test.hang", None, 30), daemon=True).start()
    wait_for(lambda: h.status().restarts == 1, timeout=20, what="hang detection")
    assert rig.journal("no pong")
    assert "stopped answering" in h.status().error or rig.journal("stopped answering")
    wait_for(lambda: h.status().state == "ready", what="ready again")
    assert not alive(pid)


def test_a_helper_that_never_says_hello_is_restarted(rig):
    t = Timings(hello=2.0, ping_interval=0.3, ping_timeout=1.0, backoff_first=0.05, backoff_max=0.2, crash_limit=4)
    h = rig.make(*state_dir(rig), "--faulty", "1", "--no-hello", timings=t)
    h.start()
    assert h.wait_ready(15)
    assert h.status().restarts == 1 and rig.launches() == 2
    assert rig.journal("no hello within")


@pytest.mark.parametrize("kind", ["nonjson", "notello"])
def test_bad_hello_counts_as_a_crash(rig, kind):
    h = rig.make(*state_dir(rig), "--faulty", "2", "--bad-hello", kind)
    h.start()
    assert h.wait_ready(20)
    assert h.status().restarts == 2 and rig.launches() == 3
    assert rig.journal("bad hello")


def test_another_protocol_major_fails_at_once(rig):
    h = rig.make(*state_dir(rig), "--faulty", "99", "--bad-hello", "protocol2")
    h.start()
    assert not h.wait_ready(15)
    st = h.status()
    assert st.state == "failed" and "protocol 2" in st.error and rig.launches() == 1
    assert not h.use("hook")


def test_a_helper_windows_cannot_load_fails_at_once_with_the_reason(rig):
    # Windows' loader ends a process whose DLL is missing with STATUS_DLL_NOT_FOUND before any of its code runs;
    # starting it again can't help, so no restarts: failed at once, with a reason a person can act on.
    h = rig.make(*state_dir(rig), "--faulty", "99", "--exit-before-hello", "0xC0000135")
    h.start()
    assert not h.wait_ready(15)
    st = h.status()
    assert st.state == "failed" and rig.launches() == 1 and st.restarts == 0
    assert "DLL" in st.error and "0xC0000135" in st.error
    assert not h.use("hook")


def test_another_exit_before_hello_still_counts_as_a_crash(rig):
    h = rig.make(*state_dir(rig), "--faulty", "1", "--exit-before-hello", "3", "--features", "hook")
    h.start()
    assert h.wait_ready(15)
    assert rig.launches() == 2 and h.status().restarts == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows error modes")
def test_the_helper_inherits_an_error_mode_without_dialogs():
    # A missing DLL or a crash in the helper must never put a Windows dialog in front of the user: the child
    # inherits the error mode set around its start, and Dictator's own mode is left as it was.
    import ctypes
    import subprocess

    kernel32 = ctypes.WinDLL("kernel32")
    before = kernel32.GetErrorMode()
    with helper_mod.child_error_mode():
        child = subprocess.run([sys.executable, "-c", "import ctypes; print(ctypes.WinDLL('kernel32').GetErrorMode())"],
                               capture_output=True, text=True, timeout=60)
    assert kernel32.GetErrorMode() == before
    mode = int(child.stdout.strip())
    assert mode & helper_mod.SEM_FAILCRITICALERRORS and mode & helper_mod.SEM_NOGPFAULTERRORBOX, mode


def test_crash_budget_then_failed_then_retry(rig):
    h = rig.make(*state_dir(rig), "--faulty", "8", "--exit-after-hello-ms", "0", "--features", "hook")
    states: list[str] = []
    h.on(NATIVE_STATE_EVENT, lambda s: states.append(s.state))
    h.start()
    wait_for(lambda: h.status().state == "failed", timeout=30, what="failed")
    st = h.status()
    assert rig.launches() == FAST.crash_limit and "4 times within" in st.error
    assert st.features == () and st.version == ""
    with pytest.raises(NativeError) as e:
        h.call("sys.ping")
    assert e.value.code == "not_running"
    assert not h.use("hook", wait=0.5)                # failed: the Python code is used, nothing restarts
    time.sleep(0.3)
    assert rig.launches() == FAST.crash_limit
    h.start()                                         # start() does not undo failed
    assert h.status().state == "failed"
    h.retry()                                         # Settings' Retry: the crash count starts over
    wait_for(lambda: h.status().state == "failed" and rig.launches() == 2 * FAST.crash_limit, timeout=30,
             what="failed again")
    assert states.count("failed") == 2


def test_garbage_from_the_helper_is_skipped_and_logged(rig):
    h = rig.make("--garbage")
    h.start()
    assert h.wait_ready(15)
    for n in range(5):
        assert h.call("test.echo", {"n": n}) == {"n": n}
    time.sleep(1.0)                                   # a few pings, each with junk around the pong
    st = h.status()
    assert st.state == "ready" and st.restarts == 0
    assert rig.journal("skipped a line") and rig.journal("client bug") and rig.journal("over 4 MiB")
    assert len(rig.journal("skipped a line")) <= 21  # rate-limited


def test_stderr_is_drained_and_rate_limited(rig):
    h = rig.make("--stderr-flood", "20000")           # ~2 MB: far more than a pipe buffer
    h.start()
    assert h.wait_ready(15)
    assert h.call("sys.ping", timeout=10) == {"pong": True}
    h.call("test.stderr", {"lines": 3, "text": "\x1b[31mred\x07"}, timeout=10)
    lines = rig.journal("helper: ")
    assert 10 <= len(lines) <= 51
    assert all("\x1b" not in line and "\x07" not in line for line in rig.lines)


def test_a_missing_executable_fails_with_the_reason(rig):
    store = SettingsStore(rig.tmp / "n.json")
    h = NativeHelper(store, log=rig.log, locate=lambda: Located(None, "", "dictator-native.exe was not found"),
                     timings=FAST)
    rig.helpers.append(h)
    h.start()
    assert not h.wait_ready(5)
    assert h.status().state == "failed" and "not found" in h.status().error


def test_a_restart_with_a_failing_replay_still_comes_up(rig):
    h = rig.make()
    h.on_restart(lambda: 1 / 0)
    h.start()
    assert h.wait_ready(15)
    pid = h.call("test.pid")["pid"]
    os.kill(pid, signal.SIGTERM)
    wait_for(lambda: h.status().restarts == 1 and h.status().state == "ready", what="restart")
    assert rig.journal("replay") and rig.journal("ZeroDivisionError")


# ------------------------------------------------------------------------------------------------- switches

def test_use_follows_the_switches_and_the_features(rig):
    off = rig.make("--features", "hook", enabled=False)
    assert off.use("hook", wait=1) is False and off.status().state == "off"     # nothing started
    with pytest.raises(ValueError):
        off.use("telepathy")

    h = rig.make("--features", "hook,input", audio="off")
    assert h.mode("hook") == "auto" and h.mode("audio") == "off"
    assert h.use("hook", wait=15) is True                 # started by the first capability that needs it
    assert h.use("input") is True
    assert h.use("audio") is False                        # switched off
    assert h.use("paste") is False                        # needs clipboard + input + window
    assert h.use("uia") is False                          # not in hello

    full = rig.make("--features", "clipboard,input,window", paste="on")
    assert full.use("paste", wait=15) is True


def test_configure_starts_and_stops(rig):
    h = rig.make(enabled=False)
    h.configure(enabled=True)
    assert h.wait_ready(15)
    h.configure(hook="off")
    assert h.status().state == "ready"
    h.configure(enabled=False)
    assert h.status().state == "off" and h.mode("hook") == "off"


def test_install_registers_the_helper_and_starts_nothing_while_disabled(tmp_path):
    from dictator.core.harness import Harness
    from dictator.core.paths import Paths

    harness = Harness(Paths(tmp_path / "home"))
    helper = install(harness)
    assert harness.components["native"] is helper and isinstance(helper, NativeHelperLike)
    asyncio.run(harness.start())
    try:
        assert helper.status().state == "off" and helper.use("hook") is False
        assert not (tmp_path / "home" / "state" / "native.json").exists() or not helper.settings.enabled
    finally:
        asyncio.run(harness.stop())


# ----------------------------------------------------------------------------------------- stop/start races

def test_stop_during_the_backoff_returns_at_once(rig):
    t = Timings(hello=10.0, ping_interval=0.3, ping_timeout=3.0, backoff_first=20.0, backoff_max=30.0)
    h = rig.make("--exit-after-hello-ms", "0", timings=t)
    h.start()
    wait_for(lambda: h.status().state == "restarting", what="the first crash")
    started = time.monotonic()
    h.stop()
    assert time.monotonic() - started < 3 and h.status().state == "off"


def test_start_never_blocks_and_a_start_stop_storm_settles(rig):
    h = rig.make()
    h.start()
    assert h.wait_ready(15)
    stopper = threading.Thread(target=h.stop)
    stopper.start()
    started = time.monotonic()
    h.start()                                       # while the stop is in progress
    assert time.monotonic() - started < 0.5
    stopper.join(15)
    assert h.wait_ready(15)
    for _ in range(5):
        h.start()
        h.stop()
        h.start()
    assert h.wait_ready(15)
    assert h.call("sys.ping") == {"pong": True} and h.status().state == "ready"
    h.stop()
    assert h.status().state == "off"


def test_a_crash_settles_every_call_in_flight(rig):
    h = rig.make()
    h.start()
    assert h.wait_ready(15)
    pid = h.call("test.pid")["pid"]
    errors: list[NativeError] = []
    threads = [threading.Thread(target=_catch, args=(errors, h.call, "test.sleep", {"ms": 20_000}, 30))
               for _ in range(20)]
    for t in threads:
        t.start()
    wait_for(lambda: len(h._pending) >= 20, what="20 calls in flight")
    os.kill(pid, signal.SIGTERM)
    for t in threads:
        t.join(5)
    assert len(errors) == 20 and {e.code for e in errors} == {"lost"}


async def test_a_cancelled_acall_is_forgotten(rig):
    h = rig.make()
    h.start()
    assert await asyncio.to_thread(h.wait_ready, 15)
    task = asyncio.create_task(h.acall("test.sleep", {"ms": 5000}, timeout=30))
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert all(p[0].cancelled() for p in h._pending.values()) and not h._pending


def test_a_full_event_queue_drops_and_says_so(rig, monkeypatch):
    monkeypatch.setattr(helper_mod, "EVENT_QUEUE", 5)
    h = rig.make()
    release = threading.Event()
    got: list = []
    dropped: list[dict] = []
    h.on("test.ev", lambda d: (release.wait(10), got.append(d)))
    h.on(NATIVE_DROPPED_EVENT, dropped.append)
    h.start()
    assert h.wait_ready(15)
    h.call("test.emit", {"event": "test.ev", "data": 1, "count": 50})
    h.call("sys.ping")
    release.set()
    lost = lambda: sum(d.get("test.ev", 0) for d in dropped)  # noqa: E731
    wait_for(lambda: dropped and lost() + len(got) == 50, what="every event delivered or reported dropped")
    assert lost() > 0 and len(got) >= 5
    assert rig.journal("dropped a test.ev event")


def test_a_replay_that_does_not_finish_counts_as_a_hang(rig):
    t = Timings(hello=10.0, ping_interval=0.3, ping_timeout=3.0, backoff_first=0.05, backoff_max=0.2, replay=0.5)
    h = rig.make(timings=t)
    calls: list[int] = []

    def slow_once() -> None:
        calls.append(1)
        if len(calls) == 1:
            time.sleep(2)

    h.on_restart(slow_once)
    h.start()
    assert h.wait_ready(15)
    os.kill(h.call("test.pid")["pid"], signal.SIGTERM)
    wait_for(lambda: h.status().restarts == 2 and h.status().state == "ready", what="two restarts")
    assert len(calls) == 2 and rig.journal("replay did not finish")


def test_switching_off_clears_failed_and_switching_on_tries_again(rig):
    h = rig.make(*state_dir(rig), "--faulty", "4", "--exit-after-hello-ms", "0")
    h.start()
    wait_for(lambda: h.status().state == "failed", timeout=30, what="failed")
    h.configure(enabled=False)
    assert h.status().state == "off" and h.switches()["enabled"] is False
    h.configure(enabled=True)
    assert h.wait_ready(15)                         # launch 5 behaves
