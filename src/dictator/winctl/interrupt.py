"""Esc twice stops the agent; the user's own mouse or keyboard pauses it.

The idea comes from Freefall's kill switch (MIT, github.com/walidboulanouar/freefall): a person must always be able
to take the PC back from an agent at once, without finding a Stop button.

- Armed only while the agent uses the PC: while a desktop-control or run_powershell call runs, and for ARM_GRACE
  seconds after the last one ends (the model thinks between steps). Disarmed, nothing is watched or hooked.
- While armed, a low-level keyboard hook on a thread of its own sees every key, and the mouse is polled (cursor
  position and buttons, every POLL seconds; Dictator's agent never moves the physical mouse, so any movement or
  button is the user's). The hook only queues; it never swallows a key.
- Keys the agent sends carry AGENT_MARKER in dwExtraInfo, dictation's paste carries VOICE_MARKER: neither is the
  user's. Every other key is (input another program injects counts as the user's: the safe side).
- Two Esc presses within STOP_WINDOW seconds: **stop**. Every run that used the PC in the armed window is
  cancelled (its turn ends as if Stop was pressed), a running PowerShell script is killed, and no further desktop
  or PowerShell call of that run is taken.
- Any other key, a mouse button, or MOVE_PX of cursor travel: **takeover** (when the user's `pauseOnInput` switch
  is on, the default). Not in Dictator's own windows: keys while one of them is in front and the mouse over one of
  them are the user talking to Dictator (a new message, an approval, the Stop button), not taking the PC back; Esc
  twice still stops there. A held key's auto-repeat is one press. The runs that used the PC are paused: their next desktop or PowerShell call is refused with
  a message telling the model to stop and ask, and typing in progress stops before its next batch of keys. A pause
  lasts for that run only: the user's next message starts a new run, which is free again.
"""
from __future__ import annotations

import asyncio
import contextlib
import math
import os
import queue
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

ESC = 0x1B
STOP_WINDOW = 1.0           # seconds between the two Esc presses
MOVE_PX = 24                # cursor travel (pixels, summed) that counts as the user taking the mouse
POLL = 0.03                 # seconds between mouse polls (and the hook thread's message pumping)
ARM_GRACE = 20.0            # seconds the watch stays armed after the last PC call ended
UNKNOWN_RUN_PAUSE = 60.0    # a pause of a call with no run id (CLI, tests) ends after this long
AFTER_ANSWER = 2.0          # the user's input this long after answering an approval is not a takeover
AGENT_MARKER = 0x4147454E54     # "AGENT": winctl/uia.py AGENT_INPUT_MARKER, native input.rs AGENT_MARKER
VOICE_MARKER = 0x564F494345     # "VOICE": dictation's own paste (dictation/win/api.py MARKER)
_BUTTONS = (0x01, 0x02, 0x04, 0x05, 0x06)  # VK_LBUTTON, RBUTTON, MBUTTON, XBUTTON1, XBUTTON2

PAUSED = ("The user took over the PC (they used the mouse or keyboard) while you were acting, so Windows control and "
          "run_powershell are paused for the rest of this turn. Stop acting now: tell the user in one or two "
          "sentences what you did and what is left, and wait for them to say go on.")
STOPPED = ("The user pressed Esc twice: everything you were doing on the PC was stopped. Don't act on the PC again "
           "in this turn.")

Kind = Literal["stop", "takeover"]


@dataclass(frozen=True)
class Verdict:
    kind: Kind
    reason: str                 # "esc" | "key" | "mouse"


class Arbiter:
    """What the user's input means while the agent acts. Pure: events in, verdicts out."""

    def __init__(self, stop_window: float = STOP_WINDOW, move_px: float = MOVE_PX):
        self.stop_window = stop_window
        self.move_px = move_px
        self._esc_at: float | None = None
        self._travel = 0.0
        self._held: set[int] = set()

    def reset(self) -> None:
        self._esc_at = None
        self._travel = 0.0
        self._held.clear()

    def key(self, vk: int, extra: int, at: float, down: bool = True) -> Verdict | None:
        """A key went down (or up). Auto-repeat of a held key is not a new press."""
        if extra in (AGENT_MARKER, VOICE_MARKER):
            return None
        if not down:
            self._held.discard(vk)
            return None
        if vk in self._held:
            return None
        self._held.add(vk)
        if vk == ESC:
            if self._esc_at is not None and 0 <= at - self._esc_at <= self.stop_window:
                self._esc_at = None
                return Verdict("stop", "esc")
            self._esc_at = at
            return Verdict("takeover", "esc")
        return Verdict("takeover", "key")

    @property
    def held(self) -> frozenset[int]:
        return frozenset(self._held)

    def button(self, at: float) -> Verdict:
        return Verdict("takeover", "mouse")

    def moved(self, dx: float, dy: float, at: float) -> Verdict | None:
        self._travel += math.hypot(dx, dy)
        if self._travel >= self.move_px:
            self._travel = 0.0
            return Verdict("takeover", "mouse")
        return None


class InputWatch:
    """The Windows side: a WH_KEYBOARD_LL hook and a mouse poll on one thread, running only between arm() and
    disarm(). Verdicts go to `on_verdict` on that thread."""

    def __init__(self, on_verdict: Callable[[Verdict], None], log: Callable[[str], None] = lambda m: None,
                 own_pid: int | None = None):
        self.on_verdict = on_verdict
        self.log = log
        self.own_pid = os.getpid() if own_pid is None else own_pid
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    @property
    def armed(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def arm(self) -> None:
        if sys.platform != "win32":
            return
        with self._lock:
            if self.armed:
                return
            self._stop.clear()
            started = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(started,), name="winctl-input-watch",
                                            daemon=True)
            self._thread.start()
        started.wait(2.0)

    def disarm(self) -> None:
        with self._lock:
            thread, self._thread = self._thread, None
            self._stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(2.0)

    def _run(self, started: threading.Event) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        LRESULT = ctypes.c_ssize_t  # noqa: N806 - Windows type name

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)  # noqa: N806
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = LRESULT
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
        user32.MsgWaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD,
                                                     wintypes.DWORD]
        user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
                                        wintypes.UINT]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.WindowFromPoint.argtypes = [wintypes.POINT]
        user32.WindowFromPoint.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        keys: queue.SimpleQueue[tuple[int, int, bool]] = queue.SimpleQueue()
        downs, ups = (0x0100, 0x0104), (0x0101, 0x0105)     # WM_(SYS)KEYDOWN, WM_(SYS)KEYUP

        def proc(code: int, wparam: int, lparam: int) -> int:
            # keep it short: Windows drops an LL hook whose callback is slow
            if code == 0 and (wparam in downs or wparam in ups):
                info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                keys.put((int(info.vkCode), int(info.dwExtraInfo), wparam in downs))
            return user32.CallNextHookEx(None, code, wparam, lparam)

        def owned(hwnd: int | None) -> bool:
            """A window of Dictator itself (its chat, an approval, Settings)."""
            if not hwnd:
                return False
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(user32.GetAncestor(hwnd, 2) or hwnd, ctypes.byref(pid))  # GA_ROOT
            return pid.value == self.own_pid

        callback = HOOKPROC(proc)
        hook = user32.SetWindowsHookExW(13, callback, kernel32.GetModuleHandleW(None), 0)  # WH_KEYBOARD_LL
        if not hook:
            self.log(f"input watch: no keyboard hook (error {ctypes.get_last_error()}); mouse only")
        arbiter = Arbiter()
        point = wintypes.POINT()
        last: tuple[int, int] | None = None
        if user32.GetCursorPos(ctypes.byref(point)):
            last = (point.x, point.y)
        held = {vk for vk in _BUTTONS if user32.GetAsyncKeyState(vk) & 0x8000}   # already down: not a new press
        started.set()
        msg = wintypes.MSG()
        try:
            while not self._stop.is_set():
                user32.MsgWaitForMultipleObjects(0, None, False, int(POLL * 1000), 0x04FF)    # QS_ALLINPUT
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):                  # PM_REMOVE
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                now = time.monotonic()
                verdicts: list[Verdict | None] = []
                typing_to_us = None
                while True:
                    try:
                        vk, extra, down = keys.get_nowait()
                    except queue.Empty:
                        break
                    verdict = arbiter.key(vk, extra, now, down)
                    if verdict is not None and verdict.kind == "takeover":
                        if typing_to_us is None:
                            typing_to_us = owned(user32.GetForegroundWindow())
                        if typing_to_us:
                            continue            # typing to Dictator itself; Esc twice still stops
                    verdicts.append(verdict)
                for vk in arbiter.held:     # a key-up the hook never saw (secure desktop...) must not stick
                    if not user32.GetAsyncKeyState(vk) & 0x8000:
                        arbiter.key(vk, 0, now, False)
                if user32.GetCursorPos(ctypes.byref(point)):
                    over_us = owned(user32.WindowFromPoint(point))
                    if last is not None and not over_us:
                        verdicts.append(arbiter.moved(point.x - last[0], point.y - last[1], now))
                    last = (point.x, point.y)
                    for vk in _BUTTONS:
                        down = bool(user32.GetAsyncKeyState(vk) & 0x8000)
                        if down and vk not in held and not over_us:
                            verdicts.append(arbiter.button(now))
                        held = (held | {vk}) if down else (held - {vk})
                for verdict in verdicts:
                    if verdict is not None:
                        try:
                            self.on_verdict(verdict)
                        except Exception as e:  # noqa: BLE001 - a broken listener must not end the watch
                            self.log(f"input watch: {type(e).__name__}: {e}")
        finally:
            if hook:
                user32.UnhookWindowsHookEx(hook)


@dataclass
class _Run:
    run: float                  # ToolContext.run_started of the run (0.0: unknown)
    seen: float                 # monotonic time of its last PC call
    busy: int = 0               # its PC calls in flight


@dataclass
class _Halt:
    run: float
    kind: Kind
    at: float


class Interrupts:
    """Which runs are using the PC, and which of them the user paused or stopped.

    The tool service calls `enter()` before a desktop or PowerShell call and `leave()` after it; `halted()` says
    why a run may not act (None: it may). `on_stop(session_keys)` and `on_takeover(session_keys)` run on the event
    loop that made the calls.
    """

    def __init__(self, *, pause_enabled: Callable[[], bool] = lambda: True,
                 on_stop: Callable[[list[str]], None] = lambda keys: None,
                 on_takeover: Callable[[list[str]], None] = lambda keys: None,
                 watch: Callable[[Callable[[Verdict], None]], InputWatch] | None = None,
                 now: Callable[[], float] = time.monotonic, grace: float = ARM_GRACE,
                 log: Callable[[str], None] = lambda m: None):
        self.pause_enabled = pause_enabled
        self.on_stop = on_stop
        self.on_takeover = on_takeover
        self.now = now
        self.grace = grace
        self.log = log
        self.watch = (watch or (lambda cb: InputWatch(cb, log=log)))(self.verdict)
        self._lock = threading.RLock()
        self._runs: dict[str, _Run] = {}
        self._halts: dict[str, _Halt] = {}
        self._busy = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._timer: asyncio.TimerHandle | None = None
        self._tasks: dict[str, set[asyncio.Task]] = {}
        self._asking = 0                # approvals on screen: the user's input there answers them
        self._quiet_until = 0.0

    def quiet(self, confirm: Callable[[Any], Awaitable[Any]]) -> Callable[[Any], Awaitable[Any]]:
        """`confirm`, wrapped: while an approval waits for the user (and AFTER_ANSWER seconds after it), their mouse
        and keys answer it and never count as taking the PC back. Esc twice still stops."""
        async def asking(request: Any) -> Any:
            with self._lock:
                self._asking += 1
            try:
                return await confirm(request)
            finally:
                with self._lock:
                    self._asking -= 1
                    self._quiet_until = self.now() + AFTER_ANSWER
        return asking

    # --- calls ---
    def halted(self, session_key: str, run: float) -> str | None:
        """PAUSED or STOPPED when this run was halted by the user, else None."""
        with self._lock:
            halt = self._halts.get(session_key)
            if halt is None:
                return None
            if halt.run != run or (run == 0.0 and self.now() - halt.at > UNKNOWN_RUN_PAUSE):
                del self._halts[session_key]           # a new run (the user wrote again): free
                return None
            return STOPPED if halt.kind == "stop" else PAUSED

    @contextlib.contextmanager
    def acting(self, session_key: str, run: float):
        """Around one PC call of a run: armed while it lasts (and for `grace` after)."""
        self.enter(session_key, run)
        try:
            yield
        finally:
            self.leave(session_key)

    def enter(self, session_key: str, run: float) -> None:
        with contextlib.suppress(RuntimeError):
            self._loop = asyncio.get_running_loop()
        with self._lock:
            old = self._runs.get(session_key)
            busy = old.busy if old is not None and old.run == run else 0
            self._runs[session_key] = _Run(run, self.now(), busy + 1)
            self._busy += 1
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        self.watch.arm()

    def leave(self, session_key: str) -> None:
        with self._lock:
            self._busy = max(0, self._busy - 1)
            run = self._runs.get(session_key)
            if run is not None:
                run.seen = self.now()
                run.busy = max(0, run.busy - 1)
            if self._busy == 0 and self._loop is not None:
                self._timer = self._loop.call_later(self.grace, self._expire)

    def track(self, session_key: str, task: asyncio.Task) -> None:
        """A task Esc twice should cancel (a PowerShell script running for this run)."""
        with self._lock:
            self._tasks.setdefault(session_key, set()).add(task)
        task.add_done_callback(lambda t: self._untrack(session_key, t))

    def _untrack(self, session_key: str, task: asyncio.Task) -> None:
        with self._lock:
            tasks = self._tasks.get(session_key)
            if tasks is not None:
                tasks.discard(task)
                if not tasks:
                    del self._tasks[session_key]

    def _expire(self) -> None:
        with self._lock:
            self._timer = None
            if self._busy:
                return
            cutoff = self.now() - self.grace
            for key in [k for k, r in self._runs.items() if not r.busy and r.seen <= cutoff]:
                del self._runs[key]
            idle = not self._runs
        if idle:
            self.watch.disarm()
        elif self._loop is not None:
            with self._lock:
                self._timer = self._loop.call_later(self.grace, self._expire)

    @property
    def armed(self) -> bool:
        return self.watch.armed

    # --- the user's input (on the watch thread) ---
    def verdict(self, verdict: Verdict) -> None:
        with self._lock:
            now = self.now()
            if verdict.kind == "takeover" and (self._asking or now < self._quiet_until):
                return
            cutoff = now - self.grace
            keys = []
            for key, r in self._runs.items():
                old = self._halts.get(key)
                if not (r.busy or r.seen > cutoff):
                    continue
                if old is not None and old.run == r.run and (old.kind == "stop" or verdict.kind == "takeover"):
                    continue                    # already halted at least this hard
                keys.append(key)
        # the switch is a file read: only when a takeover would halt something new (and outside the lock)
        if not keys or (verdict.kind == "takeover" and not self.pause_enabled()):
            return
        with self._lock:
            fresh = []
            for key in keys:
                run = self._runs.get(key)
                if run is None:
                    continue
                old = self._halts.get(key)
                if old is not None and old.run == run.run and (old.kind == "stop" or verdict.kind == "takeover"):
                    continue
                self._halts[key] = _Halt(run.run, verdict.kind, now)
                fresh.append(key)
            tasks = [t for k in fresh for t in self._tasks.get(k, ())] if verdict.kind == "stop" else []
            loop = self._loop
        if not fresh:
            return
        self.log(f"user {'stopped' if verdict.kind == 'stop' else 'paused'} the agent ({verdict.reason}): "
                 f"{len(fresh)} run(s)")
        if loop is None or loop.is_closed():
            return
        callback = self.on_stop if verdict.kind == "stop" else self.on_takeover

        def deliver() -> None:
            for task in tasks:
                task.cancel()
            try:
                callback(fresh)
            except Exception as e:  # noqa: BLE001 - the halt itself already holds
                self.log(f"{verdict.kind} callback failed: {type(e).__name__}: {e}")
        loop.call_soon_threadsafe(deliver)

    def close(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        self.watch.disarm()
