"""Session driver (port of DictationSessionDriver): runs the pure SessionMachine on one serial thread and turns
its effects into microphone / recognizer / paste / HUD calls. Also defines the recognizer interface.
"""
from __future__ import annotations

import heapq
import itertools
import queue
import threading
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from . import clock
from .audio_core import ClipRecorder, ClipStats, nanoseconds_for
from .engine_plan import EnginePlan, RecognitionError, Result, TranscriptUpdate, failed, failure, success, unavailable
from .gesture import Action
from .session import MAX_RECORDING, MICROPHONE_STOPPED, InsertOutcome, SessionMachine, SessionOutcome
from .text import shown_text


class Recognizer:
    """A recognition job for one capture: fed samples while recording, finished once."""
    kind = "whisper"

    def __init__(self) -> None:
        self.on_update: Callable[[TranscriptUpdate], None] | None = None
        self.detected_language: str | None = None

    def begin(self) -> None:
        pass

    def append(self, samples: np.ndarray) -> None:
        pass

    def finish(self) -> Future[Result]:
        raise NotImplementedError

    def cancel(self) -> None:
        pass


class BufferedRecognizer(Recognizer):
    """Collects the whole clip and runs `run(clip) -> Result` when finished (Whisper is not a live engine)."""

    def __init__(self, kind: str, run: Callable[[np.ndarray], Future[Result]]):
        super().__init__()
        self.kind = kind
        self._run = run
        self._chunks: list[np.ndarray] = []
        self.cancelled = False

    def append(self, samples: np.ndarray) -> None:
        self._chunks.append(np.asarray(samples, dtype=np.float32))

    @property
    def samples(self) -> np.ndarray:
        if len(self._chunks) > 1:
            self._chunks = [np.concatenate(self._chunks)]
        return self._chunks[0] if self._chunks else np.zeros(0, dtype=np.float32)

    def finish(self) -> Future[Result]:
        return self._run(self.samples)

    def cancel(self) -> None:
        self.cancelled = True


class Scheduler:
    """One thread running callbacks at monotonic nanosecond deadlines."""

    def __init__(self, now: Callable[[], int] = clock.now):
        self.now = now
        self._heap: list[tuple[int, int, Callable[[], None]]] = []
        self._counter = itertools.count()
        self._cv = threading.Condition()
        self._thread = threading.Thread(target=self._run, name="dictation-timers", daemon=True)
        self._stopped = False
        self._thread.start()

    def schedule(self, at: int, fn: Callable[[], None]) -> None:
        with self._cv:
            heapq.heappush(self._heap, (at, next(self._counter), fn))
            self._cv.notify()

    def stop(self) -> None:
        with self._cv:
            self._stopped = True
            self._cv.notify()

    def _run(self) -> None:
        while True:
            with self._cv:
                while not self._stopped and (not self._heap or self._heap[0][0] > self.now()):
                    timeout = (self._heap[0][0] - self.now()) / 1e9 if self._heap else None
                    self._cv.wait(timeout if timeout is None else max(timeout, 0.0005))
                if self._stopped:
                    return
                _at, _n, fn = heapq.heappop(self._heap)
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - a broken timer callback must not stop the others
                print(f"dictation timer callback failed: {type(e).__name__}: {e}")


@dataclass
class DriverDeps:
    make_recognizer: Callable[[str, int], Recognizer | None]
    insert: Callable[[int, str, Callable[[InsertOutcome, int], None]], None]
    now: Callable[[], int] = clock.now
    schedule: Callable[[int, Callable[[], None]], None] | None = None
    open_microphone: Callable[[], None] = lambda: None
    close_microphone: Callable[[], None] = lambda: None
    tone: Callable[[str], None] = lambda _t: None
    retract_start_tone: Callable[[], None] = lambda: None
    indicator: Callable[[tuple], None] = lambda _e: None
    snapshot_target: Callable[[int], None] = lambda _id: None
    unavailable: Callable[[str], None] = lambda _r: None
    release_gesture: Callable[[], None] = lambda: None
    report: Callable[[int, SessionOutcome], None] = lambda _id, _o: None
    transcript: Callable[[int, TranscriptUpdate], None] = lambda _id, _u: None
    activity: Callable[[int, bool], None] = lambda _id, _on: None
    log: Callable[[str], None] = lambda _m: None
    captured: Callable[[int, np.ndarray], None] = lambda _id, _s: None
    detected_language: Callable[[int, str], None] = lambda _id, _lang: None
    preview: Callable[[int, np.ndarray], Future[TranscriptUpdate] | None] | None = None
    preview_interval: int = 1_000 * clock.MS
    preview_window: int | None = None       # a preview needs only this many of the newest samples
    recorder: Any = None                    # a ClipRecorder-shaped object (the native helper's, see audio_native.py)


@dataclass
class _Stream:
    engine: str
    recognizer: Recognizer
    future: Future[Result] | None = None
    previews: int = 0
    preview_busy: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


class SessionDriver:
    def __init__(self, machine: SessionMachine | None, deps: DriverDeps):
        self.machine = machine or SessionMachine()
        self.deps = deps
        self._scheduler: Scheduler | None = None
        if deps.schedule is None:
            self._scheduler = Scheduler(deps.now)
            deps.schedule = self._scheduler.schedule
        self.recorder = deps.recorder if deps.recorder is not None else ClipRecorder()
        attach = getattr(self.recorder, "attach", None)
        if attach is not None:      # clips that finish by themselves (inside the helper) arrive as events
            attach(lambda event: self.async_(lambda: self._clip_event(event)))
        self._streams: dict[int, _Stream] = {}
        self._clips: dict[int, np.ndarray] = {}
        self._awaiting_audio: set[int] = set()
        self._open_requested_at: int | None = None
        self._stopped_at_limit: set[int] = set()
        self._heard: dict[int, TranscriptUpdate] = {}
        self._queue: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, name="dictation-session", daemon=True)
        self._thread_id: int | None = None
        self._thread.start()

    # --- thread plumbing ---
    def _run(self) -> None:
        self._thread_id = threading.get_ident()
        while True:
            job = self._queue.get()
            if job is None:
                return
            try:
                job()
            except Exception as e:  # noqa: BLE001 - keep the session alive; report what broke
                self.deps.log(f"dictation session error: {type(e).__name__}: {e}")

    def async_(self, fn: Callable[[], None]) -> None:
        self._queue.put(fn)

    def sync(self, timeout: float = 5.0) -> None:
        """Wait until every job queued so far has run (tests, shutdown)."""
        if threading.get_ident() == self._thread_id:
            return
        done = threading.Event()
        self._queue.put(done.set)
        done.wait(timeout)

    def call(self, fn: Callable[[], Any], timeout: float = 5.0) -> Any:
        box: list[Any] = []
        done = threading.Event()

        def job() -> None:
            box.append(fn())
            done.set()
        self._queue.put(job)
        done.wait(timeout)
        return box[0] if box else None

    def close(self) -> None:
        self._queue.put(None)
        if self._scheduler is not None:
            self._scheduler.stop()

    # --- inputs ---
    def send(self, event: tuple) -> None:
        self.async_(lambda: self.handle(event))

    def gesture(self, action: Action, at: int) -> None:
        self.send(("gesture", action, at))

    def ingest(self, samples: np.ndarray, at: int) -> None:
        self.async_(lambda: self._receive(samples, at))

    def microphone_failed(self, reason: str) -> None:
        def job() -> None:
            cap = self.machine.capture
            if cap is not None:
                self.handle(("audioFailed", cap.id, reason))
        self.async_(job)

    def set_plan(self, plan: EnginePlan) -> None:
        self.send(("plan", plan))

    # --- core ---
    def handle(self, event: tuple) -> None:
        for effect in self.machine.handle(event):
            self._run_effect(effect)

    def _receive(self, samples: np.ndarray, start: int) -> None:
        if self._awaiting_audio and self._open_requested_at is not None:
            waited = clock.saturating(self.deps.now(), self._open_requested_at) // clock.MS
            self._open_requested_at = None
            self.deps.log(f"dictation microphone heard its first audio {waited} ms after the shortcut opened it")
        for id in sorted(self._awaiting_audio):
            self._awaiting_audio.discard(id)
            self.handle(("audioOpened", id, start))
        for event in self.recorder.ingest(samples, start):
            self._clip_event(event)
        cap = self.machine.capture
        now = self.deps.now()
        if (cap is not None and cap.phase == "recording" and cap.id not in self._stopped_at_limit
                and clock.saturating(now, cap.pressed_at) >= MAX_RECORDING):
            self._stopped_at_limit.add(cap.id)
            self.deps.log("dictation stopped itself after 15 minutes of recording")
            self.handle(("menuStop", now))
            self.deps.release_gesture()

    def _clip_event(self, event) -> None:
        if event.kind == "samples":
            stream = self._streams.get(event.id)
            if stream is not None:
                stream.recognizer.append(event.samples)
        elif event.kind == "finished":
            clip = event.clip
            self._clips[clip.id] = clip.samples
            self.deps.captured(clip.id, clip.samples)
            self.handle(("captured", clip.id, clip.stats))
        elif event.kind == "failed":
            cap = self.machine.capture
            if cap is not None and cap.id == event.id and cap.phase == "finishing":
                self.handle(("captured", event.id, ClipStats(0, -120.0)))
            else:
                self.handle(("audioFailed", event.id, MICROPHONE_STOPPED))

    def _schedule(self, at: int, fn: Callable[[], None]) -> None:
        assert self.deps.schedule is not None
        self.deps.schedule(at, lambda: self.async_(fn))

    def _run_effect(self, effect: tuple) -> None:
        kind = effect[0]
        d = self.deps
        if kind == "openMicrophone":
            self.recorder.reset()
            self._awaiting_audio.add(effect[1])
            self._open_requested_at = d.now()
            try:
                d.open_microphone()
            except Exception as e:  # noqa: BLE001 - becomes audioFailed (retried once by the machine)
                d.log(f"dictation microphone open failed: {e}")
                id = effect[1]
                self.async_(lambda: self.handle(("audioFailed", id, "The microphone isn't available.")))
        elif kind == "closeMicrophone":
            self._awaiting_audio.clear()
            self._open_requested_at = None
            d.close_microphone()
        elif kind == "beginClip":
            self.recorder.begin(effect[1], effect[2])
        elif kind == "captureTail":
            id, through, deadline = effect[1], effect[2], effect[3]
            released = clock.saturating(through, self.machine.options.timing.tail)
            event = self.recorder.finish(id, released, through, deadline)
            if event is not None:
                self._clip_event(event)
            else:
                def expire() -> None:
                    for e in self.recorder.expire(max(d.now(), deadline)):
                        self._clip_event(e)
                self._schedule(deadline, expire)
        elif kind == "discardClip":
            self.recorder.cancel(effect[1])
            self._clips.pop(effect[1], None)
        elif kind == "schedule":
            timer, id, at = effect[1], effect[2], effect[3]
            self._schedule(at, lambda: self.handle(("timer", timer, id, max(d.now(), at))))
        elif kind == "tone":
            d.tone(effect[1])
        elif kind == "retractStartTone":
            d.retract_start_tone()
        elif kind == "indicator":
            d.indicator(effect[1])
        elif kind == "beginActivity":
            d.activity(effect[1], True)
        elif kind == "endActivity":
            d.activity(effect[1], False)
        elif kind == "beginRecognizer":
            id, engine = effect[1], effect[2]
            recognizer = d.make_recognizer(engine, id)
            if recognizer is None:
                return
            recognizer.on_update = lambda update, id=id: self.send(("transcript", id, update))
            recognizer.begin()
            stream = _Stream(engine, recognizer)
            self._streams[id] = stream
            samples = self.recorder.samples(id)
            if samples.size:
                recognizer.append(samples)
            if d.preview is not None:
                self._schedule(d.now() + d.preview_interval, lambda id=id: self._preview(id))
        elif kind == "cancelRecognizer":
            stream = self._streams.pop(effect[1], None)
            if stream is not None:
                stream.recognizer.on_update = None
                stream.recognizer.cancel()
        elif kind == "finishRecognizer":
            id = effect[1]
            stream = self._streams.get(id)
            if stream is None:
                engine = next((j.engine for j in self.machine.jobs if j.id == id), "whisper")
                self.handle(("recognized", id, engine, failure(unavailable(EnginePlan.NO_ENGINE))))
                return
            self._collect(id, stream)
        elif kind == "rerun":
            id, engine = effect[1], effect[2]
            old = self._streams.pop(id, None)
            if old is not None:
                old.recognizer.on_update = None
            recognizer = d.make_recognizer(engine, id)
            if recognizer is None:
                self.handle(("recognized", id, engine, failure(unavailable(EnginePlan.EXTERNAL_UNAVAILABLE))))
                return
            heard = self._heard.pop(id, None)
            if heard is not None and heard.language:
                recognizer.detected_language = heard.language
            stream = _Stream(engine, recognizer)
            self._streams[id] = stream
            recognizer.begin()
            recognizer.append(self._clips.get(id, np.zeros(0, dtype=np.float32)))
            self._collect(id, stream)
        elif kind == "releaseClip":
            id = effect[1]
            self._clips.pop(id, None)
            self._streams.pop(id, None)
            self._heard.pop(id, None)
        elif kind == "snapshotTarget":
            d.snapshot_target(effect[1])
        elif kind == "insert":
            id, text = effect[1], effect[2]
            d.insert(id, text, lambda outcome, at, id=id: self.send(("inserted", id, outcome, at)))
        elif kind == "unavailable":
            d.unavailable(effect[1])
        elif kind == "releaseGesture":
            d.release_gesture()
        elif kind == "report":
            d.report(effect[1], effect[2])
        elif kind == "transcript":
            id, update = effect[1], effect[2]
            if update.decided:
                self._heard[id] = update
            d.transcript(id, update)

    def _collect(self, id: int, stream: _Stream) -> None:
        engine = stream.engine
        try:
            future = stream.recognizer.finish()
        except Exception as e:  # noqa: BLE001
            future = Future()
            future.set_result(failure(failed(str(e))))
        stream.future = future

        def done(f: Future[Result]) -> None:
            try:
                result = f.result()
            except RecognitionError as e:
                result = failure(e)
            except Exception as e:  # noqa: BLE001
                result = failure(failed(str(e)))
            if result.ok and stream.recognizer.detected_language:
                self.deps.detected_language(id, stream.recognizer.detected_language)
            self.send(("recognized", id, engine, result))
        future.add_done_callback(done)
        samples = self._clips.get(id)
        at = self.deps.now() + self.machine.options.timing.recognition_watchdog(engine, 0 if samples is None else samples.size)
        self._schedule(at, lambda: self._expire_recognition(id, engine))

    def _expire_recognition(self, id: int, engine: str) -> None:
        job = next((j for j in self.machine.jobs if j.id == id), None)
        if job is None or job.phase != "transcribing" or job.engine != engine:
            return
        stream = self._streams.pop(id, None)
        if stream is not None:
            stream.recognizer.on_update = None
            stream.recognizer.cancel()
        self.handle(("recognized", id, engine, failure(RecognitionError("timedOut"))))

    # --- live preview (Whisper re-transcribes the growing clip to fill the live pill) ---
    def _preview(self, id: int) -> None:
        d = self.deps
        cap = self.machine.capture
        stream = self._streams.get(id)
        if cap is None or cap.id != id or cap.phase != "recording" or stream is None or d.preview is None:
            return
        if not stream.preview_busy:
            samples = self.recorder.samples(id, d.preview_window)
            if samples.size >= 8000:
                future = d.preview(id, samples)
                if future is not None:
                    stream.preview_busy = True

                    def done(f: Future[TranscriptUpdate], stream=stream) -> None:
                        stream.preview_busy = False
                        try:
                            update = f.result()
                        except Exception:  # noqa: BLE001 - previews are best effort
                            return
                        if update is not None:
                            self.send(("transcript", id, update))
                    future.add_done_callback(done)
        self._schedule(d.now() + d.preview_interval, lambda: self._preview(id))


def whisper_result(text: str) -> Result:
    return success(text)


__all__ = ["BufferedRecognizer", "DriverDeps", "Recognizer", "Scheduler", "SessionDriver", "nanoseconds_for",
           "shown_text", "whisper_result"]
