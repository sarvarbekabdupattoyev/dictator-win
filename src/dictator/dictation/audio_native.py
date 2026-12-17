"""The microphone running in dictator-native.exe (docs/NATIVE_HELPER.md, `audio` namespace).

`AudioBackend` gives service.py and the session driver the same two objects as before, `microphone` (the surface of
`audio.Microphone`) and `recorder` (the surface of `audio_core.ClipRecorder`), and picks the implementation each time
the microphone is opened: `helper.use("audio")` and a successful `audio.start` mean native, anything else means the
existing PortAudio `Microphone` and the in-process `ClipRecorder` (the Python code is the fallback and is untouched).

Native audio never crosses the pipe. The helper keeps the ring and the clips; what Python gets is

- `audio.level` events (about 20 Hz): the HUD's level, and the "first audio" / "audio is flowing" ping the driver
  expects from `ingest` (an empty block carrying the time of the block's first sample);
- `audio.clip` events (a clip finished or failed) and the answers of `audio.clip_finish` / `audio.clip_expire`:
  statistics come from the helper (the same numbers as `Clip.stats`); the clip's samples, which the Python Whisper
  worker and the paste retry need, are read from a temporary 16-bit WAV the helper writes (`audio.clip_save`; random
  name under `DICTATOR_HOME\\tmp`, deleted right after reading). A native Whisper (T06) will not need that read;
- `recorder.samples(id)` (live preview) the same way, only the newest `last` samples.

Which implementation owns a clip is fixed when the clip begins, so a backend switch between dictations (a helper
restart, the user's switch) never mixes the two. Everything the helper sends is untrusted input.
"""
from __future__ import annotations

import contextlib
import os
import queue
import re
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ..contracts import NATIVE_STATE_EVENT, NativeError
from .audio import InputDevice, Microphone
from .audio_core import Clip, ClipEvent, ClipRecorder, ClipStats, read_wav

LEVEL_EVENT = "audio.level"
CLIP_EVENT = "audio.clip"
LOST_EVENT = "audio.device_lost"
MICROPHONE_STOPPED = "The microphone stopped."
START_TIMEOUT = 10.0            # the helper's own open timeout is 8 s
CALL_TIMEOUT = 2.0
EMPTY = np.zeros(0, dtype=np.float32)
_U64 = 2**64
_MAX_NAME = 200


def _uint(value: Any, limit: int = _U64) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < limit else None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    value = float(value)
    return value if value == value and abs(value) != float("inf") else None


@dataclass
class NativeClip(Clip):
    """A clip whose statistics the helper computed (on the unquantised samples)."""
    reported: ClipStats | None = None

    @property
    def stats(self) -> ClipStats:
        return self.reported if self.reported is not None else super().stats


def _tmp_dir() -> Path:
    from ..core.paths import default_home
    path = default_home() / "tmp"
    path.mkdir(parents=True, exist_ok=True)
    return path


STALE_WAV_SECONDS = 600         # dictated audio a crash left in tmp: older `audio-*.wav` files go on first use
LATE_UNLINK_SECONDS = 30.0      # a clip_save that timed out may still be written by the helper after we gave up
_LOCAL_DRIVE = re.compile(r"[A-Za-z]:[\\/]")


def _sweep(path: Path) -> None:
    import time
    limit = time.time() - STALE_WAV_SECONDS
    for old in path.glob("audio-*.wav"):
        with contextlib.suppress(OSError):
            if old.stat().st_mtime < limit:
                old.unlink()


def _unlink_later(path: Path) -> None:
    def unlink() -> None:
        with contextlib.suppress(OSError):
            os.unlink(path)
    timer = threading.Timer(LATE_UNLINK_SECONDS, unlink)
    timer.daemon = True
    timer.start()


class AudioBackend:
    def __init__(self, helper: Any, on_samples: Callable[[np.ndarray, int], None],
                 on_failure: Callable[[str], None], log: Callable[[str], None] | None = None,
                 tmp_dir: Callable[[], Path] = _tmp_dir):
        self.helper = helper
        self.on_samples = on_samples
        self.on_failure = on_failure
        self.log = log or (lambda _m: None)
        self.tmp_dir = tmp_dir
        self._swept = False
        self._noted: set[str] = set()
        self.level_callback: Callable[[float], None] | None = None
        self.meter_callback: Callable[[np.ndarray, int], None] | None = None
        self.native_open = False                       # the helper's microphone is the one that is open
        self.python_recorder = ClipRecorder()
        self.recorder = SwitchedRecorder(self)
        self.microphone = SwitchedMicrophone(self)
        self._unsubscribe: list[Callable[[], None]] = []
        self._work: queue.SimpleQueue[dict | None] = queue.SimpleQueue()
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()
        if helper is not None:
            try:
                self._unsubscribe = [helper.on(LEVEL_EVENT, self._on_level), helper.on(CLIP_EVENT, self._on_clip),
                                     helper.on(LOST_EVENT, self._on_lost),
                                     helper.on(NATIVE_STATE_EVENT, self._on_state)]
            except Exception as e:  # noqa: BLE001 - a broken helper object means "use the Python code"
                self.log(f"dictation audio: native events unavailable ({type(e).__name__})")
                self.helper = None

    # ------------------------------------------------------------------ helper access
    def usable(self) -> Any | None:
        helper = self.helper
        try:
            if helper is None or not helper.use("audio"):
                return None
            if not _LOCAL_DRIVE.match(str(self.tmp_dir())):
                # the helper writes clips only to a plain local path (C:\...), not a network share: Python's mic then
                self._note("dictation microphone: DICTATOR_HOME is not on a local drive; the Python microphone is used")
                return None
            return helper
        except Exception:  # noqa: BLE001
            return None

    def _note(self, message: str) -> None:
        if message not in self._noted:
            self._noted.add(message)
            self.log(message)

    def tmp(self) -> Path:
        """Where clip WAVs are exchanged with the helper; the first look deletes ones a crash left behind."""
        path = self.tmp_dir()
        if not self._swept:
            self._swept = True
            _sweep(path)
        return path

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = CALL_TIMEOUT) -> Any:
        helper = self.helper
        if helper is None:
            raise NativeError("not_running", "no helper")
        return helper.call(method, params or {}, timeout=timeout)

    def close(self) -> None:
        for unsubscribe in self._unsubscribe:
            with contextlib.suppress(Exception):
                unsubscribe()
        self._unsubscribe = []
        self._work.put(None)

    # ------------------------------------------------------------------ helper events (native-events thread: quick)
    def _on_level(self, data: Any) -> None:
        if not self.native_open or not isinstance(data, dict):
            return
        start, dbfs = _uint(data.get("start")), _num(data.get("rms_dbfs"))
        if start is None or dbfs is None:
            return
        callback = self.level_callback
        if callback is not None:
            try:
                callback(dbfs)
            except Exception as e:  # noqa: BLE001 - a HUD problem must not stop the audio
                self.log(f"dictation audio level callback failed: {type(e).__name__}")
        self.on_samples(EMPTY, start)

    def _on_clip(self, data: Any) -> None:
        if isinstance(data, dict) and data.get("kind") in ("finished", "failed"):
            self._enqueue(data)

    def _on_lost(self, _data: Any) -> None:
        if self.native_open:
            self.native_open = False
            self.on_failure(MICROPHONE_STOPPED)

    def _on_state(self, data: Any) -> None:
        state = getattr(data, "state", None)
        if self.native_open and state is not None and state != "ready":
            self.native_open = False
            self.log(f"dictation microphone: the native helper is {state}")
            self.on_failure(MICROPHONE_STOPPED)

    # ------------------------------------------------------------------ clip events -> the driver
    def _enqueue(self, payload: dict) -> None:
        with self._lock:
            if self._worker is None:
                self._worker = threading.Thread(target=self._run, name="dictation-audio-clips", daemon=True)
                self._worker.start()
        self._work.put(payload)

    def _run(self) -> None:
        while True:
            payload = self._work.get()
            if payload is None:
                return
            try:
                event = self.recorder.native.event_of(payload)
                if event is not None:
                    self.recorder.deliver(event)
            except Exception as e:  # noqa: BLE001 - one unreadable clip file must not end this thread: later clips need it
                self.log(f"dictation audio: a native clip could not be delivered ({type(e).__name__})")

    def close_device(self) -> None:
        self.native_open = False


class SwitchedMicrophone:
    """`audio.Microphone`'s surface; native when the helper opened it, else the PortAudio microphone."""

    def __init__(self, backend: AudioBackend):
        self._backend = backend
        self._python: Microphone | None = None
        self._lock = threading.Lock()
        self.device: InputDevice | None = None
        self.backend_name = "none"                     # native | python | none

    # The service sets these like it did on `Microphone`
    @property
    def meter_callback(self) -> Callable[[np.ndarray, int], None] | None:
        return self._backend.meter_callback

    @meter_callback.setter
    def meter_callback(self, callback: Callable[[np.ndarray, int], None] | None) -> None:
        self._backend.meter_callback = callback
        if self._python is not None:
            self._python.meter_callback = callback

    @property
    def level_callback(self) -> Callable[[float], None] | None:
        return self._backend.level_callback

    @level_callback.setter
    def level_callback(self, callback: Callable[[float], None] | None) -> None:
        self._backend.level_callback = callback

    @property
    def is_open(self) -> bool:
        return self._backend.native_open or (self._python is not None and self._python.is_open)

    def _python_mic(self) -> Microphone:
        if self._python is None:
            self._python = Microphone(self._backend.on_samples, self._backend.on_failure, self._backend.log)
            self._python.meter_callback = self._backend.meter_callback
        return self._python

    def open(self, preferred: str | None = None, avoid_bluetooth: bool = True) -> None:
        with self._lock:
            if self.is_open:
                return
            backend = self._backend
            if backend.usable() is not None:
                try:
                    result = backend.call("audio.start", {"device": preferred or None,
                                                          "avoid_bluetooth": bool(avoid_bluetooth)}, START_TIMEOUT)
                except NativeError as e:
                    backend.log(f"dictation microphone: the native helper could not open it ({e.code}); using Python")
                else:
                    self.device = _device_of(result)
                    backend.native_open = True
                    self.backend_name = "native"
                    backend.log(f"dictation microphone opened by the native helper: "
                                f"{self.device.name if self.device else '?'}")
                    return
            self.backend_name = "python"
            self._python_mic().open(preferred, avoid_bluetooth)
            self.device = self._python.device if self._python is not None else None

    def close(self) -> None:
        with self._lock:
            backend = self._backend
            if backend.native_open:
                backend.native_open = False
                try:
                    backend.call("audio.stop", {}, START_TIMEOUT)
                except NativeError as e:
                    backend.log(f"dictation microphone: the native helper did not confirm the close ({e.code})")
            if self._python is not None:
                self._python.close()
            self.backend_name = "none"

    @property
    def delivers_only_zeros(self) -> bool:
        """Privacy denial often yields a working stream of zeros (study 05 §5.2)."""
        backend = self._backend
        if backend.native_open:
            try:
                status = backend.call("audio.status", {}, CALL_TIMEOUT)
            except NativeError:
                return False
            blocks, zero = _uint(status.get("blocks")), _uint(status.get("zero_blocks"))
            return blocks is not None and zero is not None and blocks >= 10 and zero == blocks
        return self._python is not None and self._python.delivers_only_zeros


def _device_of(result: Any) -> InputDevice | None:
    device = result.get("device") if isinstance(result, dict) else None
    if not isinstance(device, dict):
        return None
    name = device.get("name")
    return InputDevice(-1, name[:_MAX_NAME] if isinstance(name, str) else "", _uint(device.get("channels"), 65536) or 0,
                       _uint(device.get("rate"), 10**7) or 0, bool(device.get("default")))


class SwitchedRecorder:
    """`ClipRecorder`'s surface. A clip belongs to the implementation that was recording when it began."""

    def __init__(self, backend: AudioBackend):
        self._backend = backend
        self.native = _NativeRecorder(backend)
        self._owner: dict[int, str] = {}
        self._sink: Callable[[ClipEvent], None] | None = None
        self._lock = threading.Lock()

    def attach(self, sink: Callable[[ClipEvent], None]) -> None:
        """Where clips that finish on their own (native: they complete in the helper) are delivered."""
        self._sink = sink

    def deliver(self, event: ClipEvent) -> None:
        with self._lock:
            self._owner.pop(event.id, None)
        sink = self._sink
        if sink is not None:
            sink(event)

    @property
    def ring(self):
        return self._backend.python_recorder.ring

    @property
    def active_ids(self) -> list[int]:
        with self._lock:
            return sorted(self._owner)

    def reset(self) -> None:
        self._backend.python_recorder.reset()
        if self._backend.usable() is not None:
            try:
                self._backend.call("audio.reset", {}, CALL_TIMEOUT)
            except NativeError as e:
                self._backend.log(f"dictation audio: the native ring was not reset ({e.code})")

    def begin(self, id: int, from_time: int) -> np.ndarray:
        native = self._backend.native_open
        with self._lock:
            self._owner[id] = "native" if native else "python"
        if not native:
            return self._backend.python_recorder.begin(id, from_time)
        try:
            self._backend.call("audio.clip_begin", {"id": id, "from_time": from_time}, CALL_TIMEOUT)
        except NativeError as e:
            self._backend.log(f"dictation audio: the native clip could not begin ({e.code})")
            self._backend._enqueue({"kind": "failed", "id": id})
        return EMPTY

    def _owned_natively(self, id: int) -> bool:
        with self._lock:
            return self._owner.get(id) == "native"

    def cancel(self, id: int) -> None:
        with self._lock:
            owner = self._owner.pop(id, None)
        if owner == "native":
            self.native.cancel(id)
        else:
            self._backend.python_recorder.cancel(id)

    def samples(self, id: int, last: int | None = None) -> np.ndarray:
        if self._owned_natively(id):
            return self.native.samples(id, last)
        x = self._backend.python_recorder.samples(id)
        return x if last is None else x[-last:]

    def finish(self, id: int, released_at: int, through: int, deadline: int) -> ClipEvent | None:
        if self._owned_natively(id):
            event = self.native.finish(id, released_at, through, deadline)
            if event is not None:
                with self._lock:
                    self._owner.pop(id, None)
            return event
        event = self._backend.python_recorder.finish(id, released_at, through, deadline)
        if event is not None:
            with self._lock:
                self._owner.pop(id, None)
        return event

    def ingest(self, samples, start: int) -> list[ClipEvent]:
        if self._backend.native_open and np.asarray(samples).size == 0:
            return []                                  # the "audio is flowing" ping of a native level event
        events = self._backend.python_recorder.ingest(samples, start)
        with self._lock:
            for event in events:
                if event.kind != "samples":
                    self._owner.pop(event.id, None)
        return events

    def expire(self, now: int) -> list[ClipEvent]:
        events = self._backend.python_recorder.expire(now)
        with self._lock:
            native_clips = any(o == "native" for o in self._owner.values())
            for event in events:
                self._owner.pop(event.id, None)
        if native_clips:
            native_events = self.native.expire(now)
            with self._lock:
                for event in native_events:
                    self._owner.pop(event.id, None)
            events = events + native_events
        return events


class _NativeRecorder:
    """The calls of `audio.clip_*` and the conversion of the helper's answers into `ClipEvent`s."""

    def __init__(self, backend: AudioBackend):
        self._backend = backend

    def cancel(self, id: int) -> None:
        for method in ("audio.clip_cancel", "audio.clip_release"):
            try:
                self._backend.call(method, {"id": id}, CALL_TIMEOUT)
            except NativeError as e:
                self._backend.log(f"dictation audio: {method} failed ({e.code})")

    def finish(self, id: int, released_at: int, through: int, deadline: int) -> ClipEvent | None:
        try:
            result = self._backend.call("audio.clip_finish", {"id": id, "released_at": released_at, "through": through,
                                                              "deadline": deadline}, 10.0)
        except NativeError as e:
            self._backend.log(f"dictation audio: the native clip could not finish ({e.code})")
            return ClipEvent("failed", id)
        payload = result.get("event") if isinstance(result, dict) else None
        return self.event_of(payload) if isinstance(payload, dict) else None

    def expire(self, now: int) -> list[ClipEvent]:
        try:
            result = self._backend.call("audio.clip_expire", {"now": now}, 10.0)
        except NativeError as e:
            self._backend.log(f"dictation audio: the native clips could not expire ({e.code})")
            return []
        payloads = result.get("events") if isinstance(result, dict) else None
        out = []
        for payload in payloads if isinstance(payloads, list) else []:
            event = self.event_of(payload) if isinstance(payload, dict) else None
            if event is not None:
                out.append(event)
        return out

    def samples(self, id: int, last: int | None = None) -> np.ndarray:
        try:
            return self._load(id, last)
        except (NativeError, OSError, ValueError) as e:
            self._backend.log(f"dictation audio: the native clip's samples could not be read ({type(e).__name__})")
            return EMPTY

    def _load(self, id: int, last: int | None) -> np.ndarray:
        path = self._backend.tmp() / f"audio-{secrets.token_hex(8)}.wav"
        params: dict[str, Any] = {"id": id, "path": str(path)}
        if last is not None:
            params["last_samples"] = int(last)
        try:
            self._backend.call("audio.clip_save", params, 10.0)
            samples, rate = read_wav(path.read_bytes())
        except NativeError as e:
            if e.code == "timeout":
                _unlink_later(path)              # the helper may still write it: dictated audio never stays
            raise
        finally:
            with contextlib.suppress(OSError):
                os.unlink(path)
        if rate != 16_000:
            raise ValueError("unexpected sample rate")
        return samples.astype(np.float32, copy=False)

    def event_of(self, payload: dict) -> ClipEvent | None:
        id = _uint(payload.get("id"))
        if id is None or id == 0:
            return None
        if payload.get("kind") == "failed":
            return ClipEvent("failed", id)
        start, count = _uint(payload.get("start")), _uint(payload.get("samples"))
        tail, loudest = _uint(payload.get("tail_samples")), _num(payload.get("loudest_dbfs"))
        voiced = _num(payload.get("voiced_seconds"))
        if None in (start, count, tail, loudest, voiced) or payload.get("kind") != "finished":
            return None
        try:
            samples = self._load(id, None)
        except (NativeError, OSError, ValueError) as e:
            self._backend.log(f"dictation audio: a finished native clip could not be read ({type(e).__name__})")
            return ClipEvent("failed", id)
        finally:
            with contextlib.suppress(NativeError):
                self._backend.call("audio.clip_release", {"id": id}, CALL_TIMEOUT)
        stats = ClipStats(count, loudest, voiced)
        return ClipEvent("finished", id, clip=NativeClip(id, start, samples, tail, stats))
