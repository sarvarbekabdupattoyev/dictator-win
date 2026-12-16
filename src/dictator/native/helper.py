"""NativeHelper: starts, watches and restarts dictator-native.exe, and carries requests and events.

Threads (all daemons):
- `native-supervisor`: the lifecycle, one at a time: spawn → hello (5 s) → replay (after an automatic restart) →
  ready → ping every 5 s; two missed pongs (3 s each) = hung → kill. An exit, hang or bad hello counts as a crash:
  restart after 0.5, 1, 2, 4 … 30 s; 5 crashes within 2 minutes → `failed` until retry() (or the next app start).
- per process: `native-reader` (stdout lines → futures and events), `native-writer` (the only stdin writer, fed by
  a bounded queue, so a helper that stops reading never blocks a caller), `native-stderr` (logs → journal).
- `native-events`: runs subscribers' callbacks in order, so a slow callback never delays responses or pings.

Everything the helper writes is untrusted (protocol.parse_line); journal lines from it are bounded and rate-limited.
docs/NATIVE_HELPER.md has the protocol and the rollout rules.
"""
from __future__ import annotations

import asyncio
import itertools
import os
import queue
import re
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import Future, InvalidStateError
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any, Callable

from ..contracts import NATIVE_CAPABILITIES, NATIVE_STATE_EVENT, NativeError, NativeHelperStatus
from . import protocol
from .job import KillOnCloseJob
from .locate import Located, find_exe
from .settings import NativeSettings, SettingsStore

CREATE_NO_WINDOW = 0x08000000           # console-subsystem exe: no console window flashes up
WRITE_QUEUE = 1024                       # requests waiting for the writer thread (then calls fail with busy)
EVENT_QUEUE = 10_000                     # events waiting for the dispatch thread (then events are dropped)
STDERR_LINE = 8192                       # longest stderr line read at once; the journal keeps the first 400 chars

# capability -> the hello features (helper namespaces) it needs
CAPABILITY_FEATURES: dict[str, tuple[str, ...]] = {
    "hook": ("hook",),
    "audio": ("audio",),
    "whisper": ("whisper",),
    "paste": ("clipboard", "input", "window"),
    "input": ("input",),
    "uia": ("uia",),
}
assert set(CAPABILITY_FEATURES) == set(NATIVE_CAPABILITIES)

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass(frozen=True)
class Timings:
    hello: float = 5.0             # the first line must come this soon
    ping_interval: float = 5.0
    ping_timeout: float = 3.0
    missed_pings: int = 2          # this many missed pongs in a row = hung
    backoff_first: float = 0.5
    backoff_max: float = 30.0
    crash_window: float = 120.0
    crash_limit: int = 5           # this many crashes within crash_window = failed
    stop_grace: float = 1.0        # sys.shutdown answer, then the exit, each within this


class _Limited:
    """At most `count` journal lines per `per` seconds for one kind of message; the rest are counted."""

    def __init__(self, log: Callable[[str], None], what: str, count: int = 50, per: float = 60.0):
        self._log, self._what, self._count, self._per = log, what, count, per
        self._lock = threading.Lock()
        self._start = time.monotonic()
        self._n = 0
        self._suppressed = 0

    def __call__(self, message: str) -> None:
        now = time.monotonic()
        summary = ""
        with self._lock:
            if now - self._start >= self._per:
                if self._suppressed:
                    summary = f"{self._suppressed} more {self._what} lines were not written"
                self._start, self._n, self._suppressed = now, 0, 0
            write = self._n < self._count
            if write:
                self._n += 1
            else:
                self._suppressed += 1
        if summary:
            self._log(summary)
        if write:
            self._log(message)


def _clean(text: str, limit: int = 400) -> str:
    return _CONTROL.sub(" ", text)[:limit]


@dataclass(eq=False)
class _Proc:
    """One helper process and the threads that serve its pipes."""
    popen: subprocess.Popen
    generation: int
    writes: queue.Queue = field(default_factory=lambda: queue.Queue(WRITE_QUEUE))
    hello_seen: threading.Event = field(default_factory=threading.Event)
    hello: protocol.Hello | None = None
    hello_error: BaseException | None = None
    dead: bool = False              # stdout reached EOF (the process ended or is ending); set under the lock
    threads: list[threading.Thread] = field(default_factory=list)


class NativeHelper:
    """`contracts.NativeHelperLike` (harness.components["native"])."""

    def __init__(self, settings: SettingsStore, *, log: Callable[[str], None] | None = None,
                 command: list[str] | None = None, locate: Callable[[], Located] = find_exe,
                 timings: Timings | None = None, env: dict[str, str] | None = None):
        self._store = settings
        self._log = log or (lambda _m: None)
        self._command = list(command) if command else None
        self._locate = locate
        self.timings = timings or Timings()
        self._env = env

        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._state = "off"
        self._error = ""
        self._version = ""
        self._features: tuple[str, ...] = ()
        self._exe = ""
        self._restarts = 0
        self._want = False
        self._closed = False
        self._proc: _Proc | None = None
        self._generation = 0
        self._supervisor: threading.Thread | None = None
        self._crashes: deque[float] = deque()

        self._ids = itertools.count(1)
        self._pending: dict[int, tuple[Future, _Proc]] = {}

        self._subs: dict[str, list[Callable[[Any], None]]] = {}
        self._restart_fns: list[Callable[[], None]] = []
        self._events: queue.Queue = queue.Queue(EVENT_QUEUE)
        self._dispatcher: threading.Thread | None = None

        self._job = KillOnCloseJob(log=self._log)
        self._log_stderr = _Limited(self._log, "helper log")
        self._log_protocol = _Limited(self._log, "protocol problem", count=20)
        self._log_events = _Limited(self._log, "event problem", count=20)

    # ------------------------------------------------------------------------------------------------ switches
    @property
    def settings(self) -> NativeSettings:
        return self._store.settings

    def mode(self, capability: str) -> str:
        return self._store.settings.mode(capability)

    def configure(self, *, enabled: bool | None = None, **modes: str) -> NativeSettings:
        """Change the switches (Settings); starts the helper when it is now wanted, stops it when it is not."""
        settings = self._store.update(enabled=enabled, **modes)
        if settings.wanted:
            self.start()
        else:
            self.stop()
        return settings

    def use(self, capability: str, *, wait: float = 0.0) -> bool:
        if self.mode(capability) == "off":
            return False
        with self._lock:
            state = self._state
        if state == "off":
            self.start()
        if wait > 0:
            self.wait_ready(wait)
        with self._lock:
            return self._state == "ready" and all(f in self._features for f in CAPABILITY_FEATURES[capability])

    # ----------------------------------------------------------------------------------------------- lifecycle
    def start(self) -> None:
        """Start the helper in the background (no-op while it runs, or after `failed`: use retry())."""
        with self._lock:
            if self._closed or self._want or self._state == "failed":
                return
            old = self._supervisor
        if old is not None and old is not threading.current_thread():
            old.join(30)            # a stop() still finishing
        with self._lock:
            if self._closed or self._want or self._state == "failed":
                return
            self._want = True
            self._crashes.clear()
            self._restarts = 0
            self._error = ""
            self._set_state("starting")
            self._supervisor = threading.Thread(target=self._run, name="native-supervisor", daemon=True)
            self._supervisor.start()

    def retry(self) -> None:
        with self._lock:
            if self._state == "failed":
                self._error = ""
                self._set_state("off")
        self.start()

    def stop(self) -> None:
        """Ask the helper to shut down (sys.shutdown, then stdin EOF, then kill) and wait for it."""
        with self._cond:
            self._want = False
            self._cond.notify_all()
            supervisor = self._supervisor
        if supervisor is not None and supervisor is not threading.current_thread():
            supervisor.join(self.timings.stop_grace * 3 + 5)

    def close(self) -> None:
        """stop(), then end the dispatch thread and the job (app exit)."""
        self.stop()
        with self._lock:
            self._closed = True
            dispatcher, self._dispatcher = self._dispatcher, None
        if dispatcher is not None:
            self._events.put(None)
            if dispatcher is not threading.current_thread():
                dispatcher.join(2)
        self._job.close()

    def wait_ready(self, timeout: float | None = None) -> bool:
        """Wait until the helper is ready, failed or off; True when ready."""
        with self._cond:
            self._cond.wait_for(lambda: self._state in ("ready", "failed", "off"), timeout)
            return self._state == "ready"

    def status(self) -> NativeHelperStatus:
        with self._lock:
            return NativeHelperStatus(state=self._state, version=self._version, features=self._features,
                                      error=self._error, restarts=self._restarts, exe=self._exe)

    # ---------------------------------------------------------------------------------------------- requests
    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float | None = 5.0) -> Any:
        id, future = self._submit(method, params)
        try:
            return future.result(timeout)
        except FutureTimeout:
            self._forget(id)
            raise NativeError("timeout", f"{method}: no answer within {timeout} s") from None

    async def acall(self, method: str, params: dict[str, Any] | None = None, timeout: float | None = 5.0) -> Any:
        id, future = self._submit(method, params)       # never blocks: the writer thread does the I/O
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future), timeout)
        except TimeoutError:
            self._forget(id)
            raise NativeError("timeout", f"{method}: no answer within {timeout} s") from None
        except asyncio.CancelledError:
            self._forget(id)
            raise

    def _submit(self, method: str, params: dict[str, Any] | None, proc: _Proc | None = None) -> tuple[int, Future]:
        id = next(self._ids)
        line = protocol.encode_request(id, method, params)
        future: Future = Future()
        with self._lock:
            target = proc or self._proc
            if target is None or target.dead:
                raise NativeError("not_running", f"the native helper is {self._state}")
            self._pending[id] = (future, target)
        try:
            target.writes.put_nowait(line)
        except queue.Full:
            self._forget(id)
            raise NativeError("busy", "too many requests are waiting for the native helper") from None
        return id, future

    def _forget(self, id: int) -> None:
        with self._lock:
            entry = self._pending.pop(id, None)
        if entry is not None:
            entry[0].cancel()

    def _fail_pending(self, proc: _Proc, message: str) -> None:
        with self._lock:
            ids = [id for id, (_f, p) in self._pending.items() if p is proc]
            futures = [self._pending.pop(id)[0] for id in ids]
        for future in futures:
            _settle(future, error=NativeError("not_running", message))

    # ------------------------------------------------------------------------------------------------ events
    def on(self, event: str, fn: Callable[[Any], None]) -> Callable[[], None]:
        with self._lock:
            self._subs[event] = [*self._subs.get(event, []), fn]
            if self._dispatcher is None and not self._closed:
                self._dispatcher = threading.Thread(target=self._dispatch, name="native-events", daemon=True)
                self._dispatcher.start()

        def off() -> None:
            with self._lock:
                self._subs[event] = [f for f in self._subs.get(event, []) if f is not fn]

        return off

    def on_restart(self, fn: Callable[[], None]) -> Callable[[], None]:
        with self._lock:
            self._restart_fns.append(fn)

        def off() -> None:
            with self._lock:
                self._restart_fns = [f for f in self._restart_fns if f is not fn]

        return off

    def _emit(self, name: str, data: Any) -> None:
        with self._lock:
            if not self._subs.get(name) or self._dispatcher is None:
                return
        try:
            self._events.put_nowait((name, data))
        except queue.Full:
            self._log_events(f"event queue full: dropped a {name} event")

    def _dispatch(self) -> None:
        while True:
            item = self._events.get()
            if item is None:
                return
            name, data = item
            with self._lock:
                fns = list(self._subs.get(name, []))
            for fn in fns:
                try:
                    fn(data)
                except Exception as e:  # noqa: BLE001 - one broken subscriber must not stop the others
                    self._log_events(f"{name} subscriber {getattr(fn, '__qualname__', fn)} failed: "
                                     f"{e.__class__.__name__}: {e}")

    # ------------------------------------------------------------------------------------------------- state
    def _set_state(self, state: str, error: str | None = None) -> None:
        """Under self._lock."""
        changed = state != self._state or (error is not None and error != self._error)
        self._state = state
        if error is not None:
            self._error = error
        self._cond.notify_all()
        if changed:
            self._log(f"helper {state}" + (f": {self._error}" if self._error and state != "ready" else ""))
            self._emit(NATIVE_STATE_EVENT, self.status())

    # -------------------------------------------------------------------------------------------- supervisor
    def _run(self) -> None:
        try:
            self._supervise()
        except Exception as e:  # noqa: BLE001 - never leave the state at starting/ready with no supervisor
            with self._lock:
                self._set_state("failed", f"supervisor error: {e.__class__.__name__}: {e}")
        finally:
            with self._lock:
                self._want = False
                self._proc = None
                self._version, self._features = "", ()
                if self._state != "failed":
                    self._set_state("off")

    def _supervise(self) -> None:
        was_ready = False           # an earlier process of this run was ready: capabilities may have state to replay
        while self._wanted():
            argv, cwd, problem = self._argv()
            if argv is None:
                with self._lock:
                    self._set_state("failed", problem)
                return
            try:
                proc = self._spawn(argv, cwd)
            except OSError as e:
                with self._lock:
                    self._set_state("failed", f"could not start the helper: {e.__class__.__name__}: {e}")
                return
            outcome = self._handshake(proc)
            if outcome == "stop":
                self._shutdown(proc)
                return
            if outcome == "incompatible":
                self._kill(proc, "the helper speaks another protocol")
                with self._lock:
                    self._set_state("failed", str(proc.hello_error))
                return
            if outcome != "ok":
                if not self._crashed(proc, outcome):
                    return
                continue
            hello = proc.hello
            assert hello is not None
            with self._lock:
                self._proc = proc
                self._version, self._features = hello.version, hello.features
            if was_ready:
                self._replay()
            with self._lock:
                if not proc.dead and self._want:
                    self._set_state("ready", "")
                    was_ready = True
            outcome = self._watch(proc)
            if outcome == "stop":
                self._shutdown(proc)
                return
            if not self._crashed(proc, outcome):
                return

    def _wanted(self) -> bool:
        with self._lock:
            return self._want

    def _argv(self) -> tuple[list[str] | None, str | None, str]:
        if self._command:
            return self._command, None, ""
        located = self._locate()
        if located.path is None:
            return None, None, located.problem or "dictator-native.exe was not found"
        with self._lock:
            self._exe = str(located.path)
        return [str(located.path)], str(located.path.parent), ""

    def _spawn(self, argv: list[str], cwd: str | None) -> _Proc:
        env = dict(self._env) if self._env is not None else dict(os.environ)
        popen = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 cwd=cwd, env=env, close_fds=True,
                                 creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
        self._job.add(popen.pid)
        with self._lock:
            self._generation += 1
            proc = _Proc(popen=popen, generation=self._generation)
        for name, target in (("reader", self._read_stdout), ("writer", self._write_stdin),
                             ("stderr", self._read_stderr)):
            t = threading.Thread(target=target, args=(proc,), name=f"native-{name}-{proc.generation}", daemon=True)
            proc.threads.append(t)
            t.start()
        return proc

    def _handshake(self, proc: _Proc) -> str:
        """ok | stop | incompatible | <crash reason>."""
        deadline = time.monotonic() + self.timings.hello
        with self._cond:
            while True:
                if not self._want:
                    return "stop"
                if proc.hello_seen.is_set() or proc.dead:
                    break
                left = deadline - time.monotonic()
                if left <= 0:
                    return f"no hello within {self.timings.hello:g} s"
                self._cond.wait(left)
        if isinstance(proc.hello_error, protocol.IncompatibleProtocol):
            return "incompatible"
        if proc.hello_error is not None:
            return f"bad hello: {proc.hello_error}"
        if proc.hello is None:
            return self._exit_reason(proc, "before hello")
        return "ok"

    def _replay(self) -> None:
        with self._lock:
            fns = list(self._restart_fns)
        for fn in fns:
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - one capability's replay must not stop the others
                self._log(f"replay {getattr(fn, '__qualname__', fn)} failed: {e.__class__.__name__}: {e}")

    def _watch(self, proc: _Proc) -> str:
        """stop | <crash reason>, after pinging the ready helper every ping_interval."""
        t = self.timings
        missed = 0
        next_ping = time.monotonic() + t.ping_interval
        while True:
            with self._cond:
                while self._want and not proc.dead and (left := next_ping - time.monotonic()) > 0:
                    self._cond.wait(left)
                if not self._want:
                    return "stop"
                if proc.dead:
                    return self._exit_reason(proc)
            started = time.monotonic()
            next_ping = started + t.ping_interval
            try:
                id, future = self._submit("sys.ping", None, proc)
            except NativeError:
                future = None
            if future is not None:
                future.add_done_callback(lambda _f: self._wake())
                deadline = started + t.ping_timeout
                with self._cond:
                    while (self._want and not proc.dead and not future.done()
                           and (left := deadline - time.monotonic()) > 0):
                        self._cond.wait(left)
                    if not self._want:
                        return "stop"
                    if proc.dead:
                        return self._exit_reason(proc)
            if future is not None and future.done() and not future.cancelled() and not _not_running(future):
                missed = 0
                continue
            if future is not None:
                self._forget(id)
            missed += 1
            self._log(f"no pong within {t.ping_timeout:g} s ({missed} of {t.missed_pings})")
            if missed >= t.missed_pings:
                return "the helper stopped answering"

    def _wake(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def _exit_reason(self, proc: _Proc, when: str = "") -> str:
        try:
            code = proc.popen.wait(1)
        except subprocess.TimeoutExpired:
            return "the helper closed its output" + (f" {when}" if when else "")
        return f"the helper exited with code {code}" + (f" {when}" if when else "")

    def _crashed(self, proc: _Proc, reason: str) -> bool:
        """Count a crash, kill what is left and wait the backoff. False = give up (failed, or stop asked)."""
        self._kill(proc, reason)
        t = self.timings
        now = time.monotonic()
        with self._lock:
            self._crashes.append(now)
            while self._crashes and now - self._crashes[0] > t.crash_window:
                self._crashes.popleft()
            crashes = len(self._crashes)
            self._version, self._features = "", ()
            if crashes >= t.crash_limit:
                self._set_state("failed", f"{reason} ({crashes} times within {t.crash_window:g} s)")
                self._want = False
                return False
            if not self._want:
                return False
            self._restarts += 1
            self._set_state("restarting", reason)
            delay = min(t.backoff_first * 2 ** (crashes - 1), t.backoff_max)
            deadline = now + delay
            while self._want and (left := deadline - time.monotonic()) > 0:
                self._cond.wait(left)
            return self._want

    def _kill(self, proc: _Proc, reason: str) -> None:
        with self._lock:
            if self._proc is proc:
                self._proc = None
        if proc.popen.poll() is None:
            try:
                proc.popen.kill()
            except OSError:
                pass
        try:
            proc.popen.wait(5)
        except subprocess.TimeoutExpired:
            pass
        self._end(proc, reason)

    def _shutdown(self, proc: _Proc) -> None:
        """Polite stop: sys.shutdown, stdin EOF, then kill after stop_grace."""
        grace = self.timings.stop_grace
        try:
            _id, future = self._submit("sys.shutdown", None, proc)
            future.result(grace)
        except (NativeError, FutureTimeout):
            pass
        try:
            proc.writes.put_nowait(None)        # the writer closes stdin: EOF
        except queue.Full:
            pass
        try:
            proc.popen.wait(grace)
        except subprocess.TimeoutExpired:
            self._log("the helper did not exit after shutdown; killing it")
        self._kill(proc, "the helper stopped")

    def _end(self, proc: _Proc, reason: str) -> None:
        with self._lock:
            proc.dead = True
            if self._proc is proc:
                self._proc = None
        self._fail_pending(proc, reason)
        try:
            proc.writes.put_nowait(None)
        except queue.Full:
            pass
        for t in proc.threads:
            if t is not threading.current_thread():
                t.join(2)
        for pipe in (proc.popen.stdin, proc.popen.stdout, proc.popen.stderr):
            try:
                if pipe is not None:
                    pipe.close()
            except OSError:
                pass

    # ------------------------------------------------------------------------------------------- pipe threads
    def _read_stdout(self, proc: _Proc) -> None:
        stdout = proc.popen.stdout
        try:
            while True:
                try:
                    raw = stdout.readline(protocol.MAX_LINE + 1)
                except (OSError, ValueError):
                    break
                if not raw:
                    break
                if not raw.endswith(b"\n") and len(raw) > protocol.MAX_LINE:
                    if not _skip_line(stdout):
                        break
                    self._violation(proc, protocol.ProtocolViolation("a line over 4 MiB"))
                    if proc.hello_error is not None:
                        break
                    continue
                try:
                    message = protocol.parse_line(raw)
                except protocol.ProtocolViolation as e:
                    self._violation(proc, e)
                    if proc.hello_error is not None:
                        break
                    continue
                if message is None:
                    continue
                if proc.hello is None:
                    self._on_hello(proc, message)
                    if proc.hello_error is not None:
                        break
                    continue
                if isinstance(message, protocol.Response):
                    self._on_response(message)
                else:
                    self._on_event(message)
        finally:
            with self._cond:
                proc.dead = True
                if self._proc is proc:
                    self._proc = None
                    if self._want and self._state == "ready":   # at once, so use() stops saying yes
                        self._set_state("restarting", "the native helper exited")
                self._cond.notify_all()
            proc.hello_seen.set()
            self._fail_pending(proc, "the native helper exited")

    def _violation(self, proc: _Proc, e: protocol.ProtocolViolation) -> None:
        if proc.hello is None and proc.hello_error is None:
            proc.hello_error = e
            proc.hello_seen.set()
            self._wake()
            return
        self._log_protocol(f"skipped a line from the helper: {e}")

    def _on_hello(self, proc: _Proc, message: protocol.Response | protocol.Event) -> None:
        try:
            if not isinstance(message, protocol.Event):
                raise protocol.ProtocolViolation("the first line is not hello")
            proc.hello = protocol.parse_hello(message)
            self._log(f"helper {proc.hello.version} (protocol {proc.hello.protocol}) features: "
                      f"{', '.join(proc.hello.features) or 'none'}")
        except (protocol.ProtocolViolation, protocol.IncompatibleProtocol) as e:
            proc.hello_error = e
        proc.hello_seen.set()
        self._wake()

    def _on_response(self, message: protocol.Response) -> None:
        if message.id is None:
            self._log_protocol(f"the helper could not read a request (client bug): {message.code}: "
                               f"{_clean(message.message, 200)}")
            return
        with self._lock:
            entry = self._pending.pop(message.id, None)
        if entry is None:
            return              # answered after its caller gave up (timeout)
        future = entry[0]
        if message.ok:
            _settle(future, result=message.result)
        else:
            _settle(future, error=NativeError(message.code, message.message))

    def _on_event(self, message: protocol.Event) -> None:
        if message.name.startswith("native."):
            self._log_protocol(f"skipped a helper event with a reserved name: {message.name}")
            return
        if message.name in ("log", "sys.log"):
            data = message.data if isinstance(message.data, dict) else {}
            level = data.get("level") if isinstance(data.get("level"), str) else "info"
            text = data.get("message") if isinstance(data.get("message"), str) else ""
            self._log_stderr(f"helper {_clean(level, 10)}: {_clean(text)}")
        self._emit(message.name, message.data)

    def _write_stdin(self, proc: _Proc) -> None:
        stdin = proc.popen.stdin
        try:
            while True:
                line = proc.writes.get()
                if line is None:
                    break
                try:
                    stdin.write(line)
                    stdin.flush()
                except (OSError, ValueError):
                    break           # the helper is gone; the reader sees EOF
        finally:
            try:
                stdin.close()
            except OSError:
                pass

    def _read_stderr(self, proc: _Proc) -> None:
        """Drain stderr all the time (a full pipe would stall the helper); journal it, bounded."""
        stderr = proc.popen.stderr
        while True:
            try:
                raw = stderr.readline(STDERR_LINE)
            except (OSError, ValueError):
                return
            if not raw:
                return
            if not raw.endswith(b"\n") and len(raw) >= STDERR_LINE and not _skip_line(stderr):
                return
            text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if text.strip():
                self._log_stderr(f"helper: {_clean(text)}")


def _skip_line(stream: Any) -> bool:
    """Read up to the end of an overlong line. False at EOF."""
    while True:
        try:
            rest = stream.readline(65536)
        except (OSError, ValueError):
            return False
        if not rest:
            return False
        if rest.endswith(b"\n"):
            return True


def _settle(future: Future, *, result: Any = None, error: BaseException | None = None) -> None:
    if future.done():
        return
    try:
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(result)
    except InvalidStateError:
        pass                # cancelled meanwhile (the caller timed out)


def _not_running(future: Future) -> bool:
    error = future.exception()
    return isinstance(error, NativeError) and error.code == "not_running"
