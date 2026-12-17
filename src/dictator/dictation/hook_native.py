"""The keyboard hook running in dictator-native.exe (docs/NATIVE_HELPER.md, `hook` namespace).

`NativeKeyboardHook` has `KeyboardHook`'s surface (what service.py, the paster and the settings page's shortcut
recorder use: `events`, `policy`, `recorder`, `start/stop/reinstall`, `modifier_flags`, `drop_stale_modifiers`,
`input_revision`, `last_event_tick`, `running`), so the gesture machine cannot tell the two apart. The helper's hook
decides swallowing inside its callback from the last policy pushed to it (`hook.set_policy`, on every change) and
reports `hook.input` events with the fields of `RawInput`, stamped on the same clock (`clock.now`).

The hook must never be gone: while the helper cannot be used (starting, restarting after a crash, failed, switched
off) or its hook thread stopped (`hook.stopped`), the Python `KeyboardHook` runs instead, in this process. When the
helper is ready again the Python hook is stopped first and the native one started with the current policy, so the
two never run together (two hooks would see and swallow every key twice). The switch happens on a worker thread,
triggered by the helper's `native.state` events; a restart is replayed this way (stop Python, `hook.set_policy`,
`hook.start`), not from an `on_restart` callback, which would run while the Python fallback still hooks.

Everything the helper sends is untrusted input: events that are not well-formed `RawInput`s are dropped.
"""
from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from typing import Any

from ..contracts import NATIVE_DROPPED_EVENT, NATIVE_STATE_EVENT, NativeError
from . import clock
from .shortcut import SIDES, ShortcutBinding
from .win.hook import KeyboardHook, RawInput, SwallowPolicy

INPUT_EVENT = "hook.input"
STOPPED_EVENT = "hook.stopped"
KINDS = frozenset({"flags", "key", "mouse", "tapDisabled", "foreground"})
CALL_TIMEOUT = 2.0
START_TIMEOUT = 5.0             # the helper waits up to 1 s for another helper's hook to go, then installs
QUICK_TIMEOUT = 0.5             # calls on the gesture controller's thread
RESELECT_INTERVAL = 5.0         # the worker re-checks where the hook should run even without a state event
# A check of a running native hook that gets no answer (`timeout`, or the client's queue `busy`) is retried at the next
# look this many times before the Python hook takes over: a hung helper is the supervisor's to kill and restart (its
# `native.state` switches the hook then), and every switch cancels a dictation in progress.
KEEP_TRIES = 3
KEEP_TOLERATED = frozenset({"timeout", "busy"})
DEFAULT_SETTLE_NS = 250_000_000
_U32 = 2**32
_U64 = 2**64
_MAX_DETAIL = 200
_NATIVE_REVISION_SHIFT = 40     # native revisions live above every Python one: they never compare equal


def _int(value: Any, limit: int) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < limit else None


def raw_input_of(data: Any) -> RawInput | None:
    """A `hook.input` event's data as a `RawInput`, or None when it is not a well-formed one."""
    if not isinstance(data, dict) or not isinstance(data.get("kind"), str) or data["kind"] not in KINDS:
        return None
    at, flags, code = _int(data.get("at"), _U64), _int(data.get("flags", 0), _U32), _int(data.get("code", 0), _U64)
    down, detail = data.get("down", False), data.get("detail", "")
    if at is None or flags is None or code is None or not isinstance(down, bool) or not isinstance(detail, str):
        return None
    return RawInput(data["kind"], at, flags=flags, code=code, down=down, detail=detail[:_MAX_DETAIL])


def binding_params(binding: ShortcutBinding | None) -> dict[str, Any] | None:
    """A binding in `hook.set_policy`'s wire form."""
    if binding is None:
        return None
    m = binding.modifiers

    def side(value: Any) -> str | None:
        return None if value is None else value if value in SIDES else "either"
    key = _int(binding.key_code, 256)
    return {"key": key or None, "control": side(m.control), "alt": side(m.alt), "shift": side(m.shift),
            "win": side(m.win)}


def policy_params(policy: SwallowPolicy) -> dict[str, Any]:
    return {"binding": binding_params(policy.binding), "cancel": binding_params(policy.cancel),
            "cancel_active": bool(policy.cancel_active), "passthrough": bool(policy.passthrough)}


class NativeSwallowPolicy(SwallowPolicy):
    """`SwallowPolicy` that reports every change (the helper must hear about it; the Python hook reads it live)."""

    def __init__(self, on_change: Callable[[], None]):
        object.__setattr__(self, "_on_change", None)
        super().__init__()
        object.__setattr__(self, "_on_change", on_change)

    def __setattr__(self, name: str, value: Any) -> None:
        changed = getattr(self, name, None) != value
        object.__setattr__(self, name, value)
        if changed and self._on_change is not None:
            self._on_change()


class NativeKeyboardHook:
    def __init__(self, helper: Any, on_input: Callable[[RawInput], None] | None = None,
                 log: Callable[[str], None] | None = None,
                 python_hook: Callable[[], Any] | None = None):
        self.events: queue.SimpleQueue[RawInput] = queue.SimpleQueue()
        self._helper = helper
        self._on_input = on_input
        self.log = log or (lambda _m: None)
        self._make_python = python_hook or (lambda: KeyboardHook(on_input=self._deliver, log=self.log))
        self.policy = NativeSwallowPolicy(self._policy_changed)
        self._recorder: Callable[[RawInput], None] | None = None
        self._lock = threading.RLock()                  # backend switches
        self._backend = "none"                          # none | native | python
        self._python: Any = None
        self._wanted = False
        self._native_broken = False                     # its hook thread stopped; until the helper process changes
        self._flags = 0                                 # modifier flags, mirrored from the native events
        self._generation = 0                            # native starts, so a revision never repeats across them
        self._misses = 0
        self._has_run = False                           # a hook ran before: a switch tells the gesture machine
        self._keep_failures = 0                         # unanswered checks of the running native hook in a row
        self._reported: set[str] = set()
        self._unsubscribe: list[Callable[[], None]] = []
        self._work: queue.SimpleQueue[str | None] = queue.SimpleQueue()
        self._worker: threading.Thread | None = None

    # ------------------------------------------------------------------------------------------------ surface
    @property
    def backend(self) -> str:
        """Where the hook runs now: native | python | none."""
        return self._backend

    @property
    def recorder(self) -> Callable[[RawInput], None] | None:
        return self._recorder

    @recorder.setter
    def recorder(self, callback: Callable[[RawInput], None] | None) -> None:
        self._recorder = callback
        python = self._python
        if python is not None:
            python.recorder = callback

    @property
    def running(self) -> bool:
        python = self._python
        if self._backend == "python" and python is not None:
            return bool(python.running)
        return self._backend == "native"

    @property
    def reinstalls(self) -> int:
        python = self._python
        return int(getattr(python, "reinstalls", 0)) if python is not None else 0

    def start(self, timeout: float = 5.0) -> None:
        """Starts the hook: native when the helper can take it, else Python. RuntimeError when neither works."""
        with self._lock:
            if self._wanted:
                return
            self._wanted = True
            self._native_broken = False
            helper = self._helper
            self._unsubscribe = [helper.on(INPUT_EVENT, self._on_hook_input),
                                 helper.on(STOPPED_EVENT, self._on_hook_stopped),
                                 helper.on(NATIVE_STATE_EVENT, self._on_state),
                                 helper.on(NATIVE_DROPPED_EVENT, self._on_dropped)]
            self._worker = threading.Thread(target=self._work_loop, name="dictation-native-hook", daemon=True)
            self._worker.start()
            try:
                self._select(wait=min(timeout, 2.0), raise_errors=True)
                return
            except RuntimeError as e:
                error = e
                worker = self._stop_locked()
        self._join(worker)
        raise error

    def stop(self) -> None:
        with self._lock:
            worker = self._stop_locked()
        self._join(worker)

    def _stop_locked(self) -> threading.Thread | None:
        """Under self._lock: stop the hook; returns the worker to join outside the lock (it may wait for it)."""
        self._wanted = False
        for off in self._unsubscribe:
            try:
                off()
            except Exception:  # noqa: BLE001 - unsubscribing from a gone helper
                pass
        self._unsubscribe = []
        self._switch("none")
        worker, self._worker = self._worker, None
        if worker is not None:
            self._work.put(None)
        return worker

    @staticmethod
    def _join(worker: threading.Thread | None) -> None:
        if worker is not None and worker is not threading.current_thread():
            worker.join(3)

    def reinstall(self) -> None:
        if self._backend == "python" and self._python is not None:
            self._python.reinstall()
        elif self._backend == "native":
            self._call_quietly("hook.reinstall", None, CALL_TIMEOUT)

    def modifier_flags(self) -> int:
        python = self._python
        if self._backend == "python" and python is not None:
            return python.modifier_flags()
        return self._flags if self._backend == "native" else 0

    def drop_stale_modifiers(self, physically_down: Callable[[int], bool],
                             settle_ns: int = DEFAULT_SETTLE_NS) -> int | None:
        """As `KeyboardHook.drop_stale_modifiers`. Natively the helper reads the physical key state itself
        (GetAsyncKeyState, as `api.key_down`), so `physically_down` is used only by the Python hook."""
        python = self._python
        if self._backend == "python" and python is not None:
            return python.drop_stale_modifiers(physically_down, settle_ns)
        if self._backend != "native" or not self._flags:
            return None
        result = self._call_quietly("hook.drop_stale_modifiers", {"settle_ns": int(settle_ns)}, QUICK_TIMEOUT)
        flags = _int(result.get("flags"), _U32) if isinstance(result, dict) else None
        if flags is None:
            return None
        self._flags = flags
        return flags

    @property
    def input_revision(self) -> int:
        """Counts the user's typing, clicks and window switches (the paster compares it before and after)."""
        python = self._python
        if self._backend == "python" and python is not None:
            return python.input_revision
        if self._backend == "native":
            result = self._call_quietly("window.input_revision", None, QUICK_TIMEOUT)
            revision = _int(result.get("revision"), 2**_NATIVE_REVISION_SHIFT) if isinstance(result, dict) else None
            if revision is not None:
                return (self._generation << _NATIVE_REVISION_SHIFT) | revision
        self._misses += 1
        return -self._misses                          # unknown: never equal to an earlier answer (no joining)

    @property
    def last_event_tick(self) -> int:
        python = self._python
        if self._backend == "python" and python is not None:
            return python.last_event_tick
        result = self._call_quietly("hook.status", None, QUICK_TIMEOUT) if self._backend == "native" else None
        tick = _int(result.get("last_event_tick"), _U32) if isinstance(result, dict) else None
        return tick or 0

    # ------------------------------------------------------------------------------------------------ events
    def _emit(self, raw: RawInput) -> None:
        recorder = self._recorder
        if recorder is not None and raw.kind in ("flags", "key"):
            recorder(raw)
            return
        self._deliver(raw)

    def _deliver(self, raw: RawInput) -> None:
        """To the gesture machine (the Python fallback hook delivers here too, after its own recorder routing)."""
        if self._on_input is not None:
            self._on_input(raw)
        else:
            self.events.put(raw)

    def _on_hook_input(self, data: Any) -> None:
        if self._backend != "native":
            return                                    # late events of a native hook being left
        raw = raw_input_of(data)
        if raw is None:
            self._report("bad-event", "native keyboard hook: an event that is not a RawInput was ignored")
            return
        if raw.kind in ("flags", "key"):
            self._flags = raw.flags
        elif raw.kind == "tapDisabled":
            self._work.put("flags")                   # the helper may have forgotten its modifiers
        self._emit(raw)

    def _on_hook_stopped(self, data: Any) -> None:
        reason = data.get("reason") if isinstance(data, dict) else None
        self.log(f"native keyboard hook stopped ({str(reason)[:_MAX_DETAIL]}); using the Python hook")
        self._native_broken = True
        self._work.put("select")

    def _on_state(self, status: Any) -> None:
        if getattr(status, "state", "") != "ready":
            self._native_broken = False               # another helper process comes next: it gets a new chance
        self._work.put("select")

    def _on_dropped(self, data: Any) -> None:
        if not isinstance(data, dict):
            return
        if NATIVE_STATE_EVENT in data:
            self._work.put("select")                  # a missed state change: look again
        if self._backend == "native" and INPUT_EVENT in data:
            self._emit(RawInput("tapDisabled", clock.now(), detail="hook events dropped"))
            self._work.put("flags")

    # ------------------------------------------------------------------------------------------------ worker
    def _policy_changed(self) -> None:
        if self._wanted:
            self._work.put("policy")                  # pushed by the worker once the native hook runs

    def _work_loop(self) -> None:
        while True:
            try:
                item = self._work.get(timeout=RESELECT_INTERVAL)
            except queue.Empty:
                item = "select"                       # a safety net for a state event that never came
            items = {item}
            while True:                               # coalesce: the latest policy / state is what counts
                try:
                    items.add(self._work.get_nowait())
                except queue.Empty:
                    break
            if None in items:
                return
            try:
                if "select" in items:
                    with self._lock:
                        if self._wanted:
                            self._select()
                if "policy" in items:
                    with self._lock:                  # never interleaved with a start's own policy push
                        if self._backend == "native":
                            self._call_quietly("hook.set_policy", policy_params(self.policy), CALL_TIMEOUT)
                if "flags" in items and self._backend == "native":
                    result = self._call_quietly("hook.modifiers", None, CALL_TIMEOUT)
                    flags = _int(result.get("flags"), _U32) if isinstance(result, dict) else None
                    if flags is not None:
                        self._flags = flags
            except Exception as e:  # noqa: BLE001 - the worker must survive anything
                self.log(f"native keyboard hook worker error: {type(e).__name__}: {e}")

    # ------------------------------------------------------------------------------------------------ backends
    def _native_usable(self, wait: float = 0.0) -> bool:
        if self._native_broken:
            return False
        try:
            return bool(self._helper.use("hook", wait=wait))
        except Exception:  # noqa: BLE001 - a broken helper object means "use the Python hook"
            return False

    def _select(self, wait: float = 0.0, raise_errors: bool = False) -> None:
        """Under self._lock: run the hook where it can run now (and restart a native one the helper lost)."""
        target = "native" if self._native_usable(wait) else "python"
        if target == "native" and self._backend == "native":
            # Still the same helper? A restarted one answers `already: false` and gets the policy first.
            self._start_native(keep=True)
            if self._backend == "native":
                return
            target = "python"
        if target == self._backend:
            return
        self._switch(target, raise_errors)

    def _switch(self, target: str, raise_errors: bool = False) -> None:
        """Under self._lock. Stops the old hook before starting the new one: never two hooks at once."""
        old = self._backend
        if old == "python" and target != "python":
            python, self._python = self._python, None
            self._backend = "none"
            if python is not None:
                python.stop()
        elif old == "native" and target != "native":
            self._backend = "none"
            self._call_quietly("hook.stop", None, CALL_TIMEOUT)
            self._flags = 0
        if target == "native":
            self._start_native()
            if self._backend == "native":
                return
            target = "python"
        if target == "python":
            self._start_python(raise_errors)

    def _start_native(self, keep: bool = False) -> None:
        """Under self._lock: (re)start the helper's hook with the current policy. On failure the backend is `none`
        and the helper was asked to stop its hook: a start that timed out may have installed it anyway, and the
        Python hook must not run beside it. (If even that stop gets no answer the helper is hung and is about to be
        killed; the Python hook, installed last, is called first by Windows meanwhile.) `keep`: a check of the
        native hook already running, where an unanswered call is tolerated KEEP_TRIES - 1 times in a row."""
        sent = policy_params(self.policy)
        try:
            self._helper.call("hook.set_policy", sent, timeout=CALL_TIMEOUT)
            result = self._helper.call("hook.start", {}, timeout=START_TIMEOUT)
        except Exception as e:  # noqa: BLE001 - NativeError, or a broken helper object
            if keep and self._backend == "native" and isinstance(e, NativeError) and e.code in KEEP_TOLERATED:
                self._keep_failures += 1
                if self._keep_failures < KEEP_TRIES:
                    self._report(f"keep:{e.code}", f"native keyboard hook: a check got no answer ({e.code}); "
                                                   "looking again")
                    return
            self._keep_failures = 0
            self._backend = "none"
            what = f"{e.code}: {e.message[:_MAX_DETAIL]}" if isinstance(e, NativeError) else type(e).__name__
            self.log(f"native keyboard hook unavailable ({what}); using the Python hook")
            self._call_quietly("hook.stop", None, QUICK_TIMEOUT)
            self._flags = 0
            return
        self._keep_failures = 0
        already = isinstance(result, dict) and result.get("already") is True
        if self._backend == "native" and already:
            return
        self._generation += 1
        self._flags = 0
        self._backend = "native"
        if policy_params(self.policy) != sent:        # changed while starting: the worker sends the new one
            self._work.put("policy")
        self.log("dictation keyboard hook runs in the native helper")
        self._announce()

    def _start_python(self, raise_errors: bool) -> None:
        hook = self._make_python()
        hook.policy = self.policy                     # the same object: it reads every change live
        hook.recorder = self._recorder
        try:
            hook.start()
        except RuntimeError as e:
            self._backend = "none"
            if raise_errors:
                raise
            self.log(f"dictation keyboard hook failed: {e}")
            return
        self._python = hook
        self._backend = "python"
        self._announce()

    def _announce(self) -> None:
        """A new hook took over from another one: it knows nothing of the keys held before (their ups may have gone
        to the old one), so the gesture machine cancels and waits for a neutral keyboard, as after a reinstall."""
        if self._has_run:
            self._deliver(RawInput("tapDisabled", clock.now(), detail="dictation hook switched"))
        self._has_run = True

    def _call_quietly(self, method: str, params: dict[str, Any] | None, timeout: float) -> Any:
        """The helper's answer, or None (journaled once per kind of failure)."""
        try:
            return self._helper.call(method, params or {}, timeout=timeout)
        except NativeError as e:
            self._report(f"{method}:{e.code}", f"native keyboard hook: {method} failed ({e.code})")
        except Exception as e:  # noqa: BLE001 - a broken helper object
            self._report(f"{method}:{type(e).__name__}", f"native keyboard hook: {method} failed ({type(e).__name__})")
        return None

    def _report(self, key: str, message: str) -> None:
        if key not in self._reported:
            self._reported.add(key)
            self.log(message)


def make_keyboard_hook(helper: Any, on_input: Callable[[RawInput], None] | None,
                       log: Callable[[str], None]) -> Any:
    """The hook dictation starts: `NativeKeyboardHook` when the native helper's `hook` switch is not off, else
    the plain Python `KeyboardHook` (switching it on later takes effect at the next dictation start)."""
    mode = "off"
    if helper is not None:
        try:
            mode = helper.mode("hook")
        except Exception:  # noqa: BLE001 - a broken helper object means "Python"
            mode = "off"
    if mode == "off":
        return KeyboardHook(on_input=on_input, log=log)
    return NativeKeyboardHook(helper, on_input=on_input, log=log)
