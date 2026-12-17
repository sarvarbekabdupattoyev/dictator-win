"""AudioBackend: the microphone and clip recorder of the native helper behind the Python surfaces (audio_native.py)."""
from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
import pytest

from dictator.contracts import NATIVE_STATE_EVENT, NativeError, NativeHelperStatus
from dictator.dictation.audio_core import ClipEvent, wav_bytes
from dictator.dictation.audio_native import AudioBackend

MS = 1_000_000


class StubHelper:
    """In-process stand-in for NativeHelper with an `audio` namespace that records calls and answers from a table."""

    def __init__(self, tmp_path: Path):
        self.ready = True
        self.calls: list[tuple[str, dict]] = []
        self.fail: dict[str, NativeError] = {}
        self.subscribers: dict[str, list] = {}
        self.clips: dict[int, np.ndarray] = {}            # what the "helper" holds, by clip id
        self.finish_event: dict | None = None
        self.expire_events: list[dict] = []
        self.status = {"blocks": 100, "zero_blocks": 0}
        self.tmp = tmp_path

    def use(self, capability, *, wait=0.0):
        assert capability == "audio"
        return self.ready

    def on(self, event, fn):
        self.subscribers.setdefault(event, []).append(fn)
        return lambda: self.subscribers[event].remove(fn)

    def fire(self, event, data):
        for fn in list(self.subscribers.get(event, [])):
            fn(data)

    def call(self, method, params=None, timeout=5.0):
        params = params or {}
        self.calls.append((method, params))
        if method in self.fail:
            raise self.fail[method]
        if method == "audio.start":
            return {"device": {"name": "Test Mic", "rate": 48000, "channels": 2, "default": True}, "reason": "system default"}
        if method == "audio.status":
            return self.status
        if method == "audio.clip_finish":
            return {"event": self.finish_event}
        if method == "audio.clip_expire":
            return {"events": self.expire_events}
        if method == "audio.clip_save":
            x = self.clips[params["id"]]
            if "last_samples" in params:
                x = x[-params["last_samples"]:]
            Path(params["path"]).write_bytes(wav_bytes(x))
            return {"samples": int(x.size)}
        return {}

    def names(self):
        return [m for m, _ in self.calls]


class FakePythonMic:
    def __init__(self, *_a):
        self.is_open = False
        self.device = None
        self.meter_callback = None
        self.delivers_only_zeros = False
        self.opened_with = None

    def open(self, preferred=None, avoid_bluetooth=True):
        self.is_open = True
        self.opened_with = (preferred, avoid_bluetooth)

    def close(self):
        self.is_open = False


@pytest.fixture
def made(tmp_path):
    helper = StubHelper(tmp_path)
    samples: list[tuple[int, int]] = []
    failures: list[str] = []
    logs: list[str] = []
    backend = AudioBackend(helper, lambda x, start: samples.append((x.size, start)), failures.append, logs.append,
                           tmp_dir=lambda: tmp_path)
    backend.helper_stub = helper
    backend.samples, backend.failures, backend.logs = samples, failures, logs
    yield backend
    backend.close()


def wait_for(predicate, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def finished_payload(id, start, samples, tail=0, loudest=-30.5, voiced=1.25):
    return {"kind": "finished", "id": id, "start": start, "samples": samples, "tail_samples": tail,
            "loudest_dbfs": loudest, "voiced_seconds": voiced}


def test_without_a_helper_the_python_microphone_and_recorder_are_used(tmp_path):
    backend = AudioBackend(None, lambda *_: None, lambda _r: None, tmp_dir=lambda: tmp_path)
    fake = FakePythonMic()
    backend.microphone._python = fake
    backend.microphone.open("Mic", False)
    assert fake.opened_with == ("Mic", False) and backend.microphone.backend_name == "python"
    assert not backend.native_open and backend.microphone.is_open
    assert backend.recorder.begin(1, 0).size == 0
    backend.microphone.close()
    assert not backend.microphone.is_open


def test_open_starts_the_native_microphone_with_the_device_and_close_stops_it(made):
    helper = made.helper_stub
    made.microphone.open("{0.0.1}.{guid}", True)
    assert helper.calls[0] == ("audio.start", {"device": "{0.0.1}.{guid}", "avoid_bluetooth": True})
    assert made.native_open and made.microphone.backend_name == "native"
    assert made.microphone.device.name == "Test Mic" and made.microphone.device.rate == 48000
    made.microphone.open()                                    # already open: nothing more is sent
    assert helper.names().count("audio.start") == 1
    made.microphone.close()
    assert helper.names()[-1] == "audio.stop" and not made.native_open and not made.microphone.is_open


def test_a_helper_that_cannot_open_the_microphone_falls_back_to_python(made):
    made.helper_stub.fail["audio.start"] = NativeError("unavailable", "no device")
    fake = FakePythonMic()
    made.microphone._python = fake
    made.microphone.open(None, True)
    assert fake.is_open and not made.native_open and made.microphone.backend_name == "python"
    assert any("could not open it (unavailable)" in line for line in made.logs)
    # ... and a helper that is not ready is not even asked
    made.microphone.close()
    made.helper_stub.ready = False
    made.helper_stub.calls.clear()
    made.microphone.open(None, True)
    assert made.helper_stub.calls == [] and fake.is_open


def test_levels_drive_the_hud_and_tell_the_driver_audio_is_flowing(made):
    levels = []
    made.level_callback = levels.append
    made.fire = made.helper_stub.fire
    made.fire("audio.level", {"rms_dbfs": -20.0, "start": 5_000_000_000, "at": 5_010_000_000})
    assert levels == [] and made.samples == []                  # not open yet: ignored
    made.microphone.open()
    made.fire("audio.level", {"rms_dbfs": -20.0, "peak_dbfs": -10.0, "start": 5_000_000_000, "at": 5_010_000_000})
    assert levels == [-20.0] and made.samples == [(0, 5_000_000_000)]
    for bad in (None, [], {"rms_dbfs": "x", "start": 1}, {"rms_dbfs": float("nan"), "start": 1},
                {"rms_dbfs": -1.0, "start": -5}, {"rms_dbfs": -1.0}):
        made.fire("audio.level", bad)
    assert levels == [-20.0], "malformed events are ignored"


def test_a_native_clip_finishes_by_itself_and_reaches_the_sink_with_the_helpers_numbers(made):
    helper = made.helper_stub
    events: list[ClipEvent] = []
    made.recorder.attach(events.append)
    made.microphone.open()
    made.recorder.begin(3, 1_000 * MS)
    assert helper.calls[-1] == ("audio.clip_begin", {"id": 3, "from_time": 1_000 * MS})
    audio = np.linspace(-0.5, 0.5, 8000, dtype=np.float32)
    helper.clips[3] = audio
    helper.fire("audio.clip", finished_payload(3, 900 * MS, 8000, tail=3200))
    assert wait_for(lambda: events)
    event = events[0]
    assert (event.kind, event.id) == ("finished", 3)
    clip = event.clip
    assert clip.start == 900 * MS and clip.tail_samples == 3200 and clip.samples.size == 8000
    np.testing.assert_allclose(clip.samples, audio, atol=1 / 32767)
    assert (clip.stats.samples, clip.stats.loudest_dbfs, clip.stats.voiced_seconds) == (8000, -30.5, 1.25)
    assert helper.names().count("audio.clip_release") == 1
    assert made.recorder.active_ids == []
    assert not list(Path(made.tmp_dir()).glob("audio-*.wav")), "the temporary WAV is deleted"


def test_a_failed_native_clip_is_reported_and_unreadable_events_are_dropped(made):
    events: list[ClipEvent] = []
    made.recorder.attach(events.append)
    made.microphone.open()
    made.recorder.begin(4, 0)
    made.helper_stub.fire("audio.clip", {"kind": "failed", "id": 4})
    assert wait_for(lambda: events)
    assert (events[0].kind, events[0].id) == ("failed", 4)
    for junk in ({"kind": "finished", "id": 0}, {"kind": "finished", "id": 5, "start": "x"}, {"kind": "samples", "id": 1},
                 "text", None):
        made.helper_stub.fire("audio.clip", junk)
    time.sleep(0.1)
    assert len(events) == 1


def test_finish_returns_the_event_when_the_helper_has_it_and_expire_collects_the_rest(made):
    helper = made.helper_stub
    made.microphone.open()
    made.recorder.begin(1, 0)
    made.recorder.begin(2, 0)
    helper.clips[1] = np.full(1600, 0.25, dtype=np.float32)
    helper.clips[2] = np.full(800, 0.1, dtype=np.float32)
    assert made.recorder.finish(1, 10, 20, 30) is None                     # the helper says: not complete yet
    assert helper.calls[-1] == ("audio.clip_finish", {"id": 1, "released_at": 10, "through": 20, "deadline": 30})
    helper.finish_event = finished_payload(1, 0, 1600, tail=160)
    event = made.recorder.finish(1, 10, 20, 30)
    assert event.kind == "finished" and event.clip.samples.size == 1600 and event.clip.tail_samples == 160
    assert made.recorder.active_ids == [2]
    helper.expire_events = [finished_payload(2, 0, 800)]
    expired = made.recorder.expire(99)
    assert [(e.kind, e.id) for e in expired] == [("finished", 2)]
    assert made.recorder.active_ids == []
    # no native clip is left: expiring asks the helper nothing
    count = helper.names().count("audio.clip_expire")
    made.recorder.expire(101)
    assert helper.names().count("audio.clip_expire") == count


def test_native_errors_become_a_failed_clip_never_an_exception(made):
    helper = made.helper_stub
    events: list[ClipEvent] = []
    made.recorder.attach(events.append)
    made.microphone.open()
    helper.fail["audio.clip_begin"] = NativeError("timeout")
    assert made.recorder.begin(1, 0).size == 0
    assert wait_for(lambda: events) and (events[0].kind, events[0].id) == ("failed", 1)
    del helper.fail["audio.clip_begin"]
    made.recorder.begin(2, 0)
    helper.fail["audio.clip_finish"] = NativeError("not_running")
    assert made.recorder.finish(2, 1, 2, 3).kind == "failed"
    made.recorder.begin(3, 0)
    helper.fail["audio.clip_save"] = NativeError("internal")
    assert made.recorder.samples(3).size == 0
    helper.fail["audio.clip_expire"] = NativeError("timeout")
    assert made.recorder.expire(5) == []


def test_samples_of_a_running_clip_come_from_a_wav_and_only_the_tail_when_asked(made):
    helper = made.helper_stub
    made.microphone.open()
    made.recorder.begin(1, 0)
    helper.clips[1] = np.arange(20_000, dtype=np.float32) / 40_000
    assert made.recorder.samples(1).size == 20_000
    tail = made.recorder.samples(1, 9000)
    assert tail.size == 9000
    assert helper.calls[-1][1]["last_samples"] == 9000
    np.testing.assert_allclose(tail, helper.clips[1][-9000:], atol=1 / 32767)


def test_a_clip_belongs_to_the_implementation_that_began_it(made):
    helper = made.helper_stub
    made.microphone.open()
    made.recorder.begin(1, 0)
    made.microphone.close()
    helper.calls.clear()
    helper.clips[1] = np.zeros(10, dtype=np.float32)
    assert made.recorder.samples(1).size == 10, "still the helper's, although the microphone closed"
    made.recorder.cancel(1)
    assert [m for m in helper.names() if m.startswith("audio.clip")] == ["audio.clip_save", "audio.clip_cancel",
                                                                          "audio.clip_release"]
    # a Python clip never touches the helper
    helper.ready = False
    helper.calls.clear()
    made.microphone._python = FakePythonMic()
    made.microphone.open()
    made.recorder.begin(2, 0)
    made.recorder.ingest(np.full(160, 0.1, dtype=np.float32), 100)
    assert made.recorder.samples(2).size == 160 and made.recorder.samples(2, 100).size == 100
    assert helper.calls == []


def test_ingest_of_the_native_ping_does_not_disturb_the_python_ring(made):
    made.microphone.open()
    assert made.recorder.ingest(np.zeros(0, dtype=np.float32), 5) == []
    assert made.python_recorder.ring.count == 0


def test_device_lost_and_helper_state_changes_fail_the_open_microphone(made):
    made.microphone.open()
    made.helper_stub.fire("audio.device_lost", {"message": "gone"})
    assert made.failures == ["The microphone stopped."] and not made.native_open
    made.helper_stub.fire("audio.device_lost", {"message": "again"})
    assert len(made.failures) == 1, "only while it is open"
    made.microphone.open()
    made.helper_stub.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="ready"))
    assert made.native_open
    made.helper_stub.fire(NATIVE_STATE_EVENT, NativeHelperStatus(state="restarting"))
    assert len(made.failures) == 2 and not made.native_open


def test_reset_resets_both_rings_and_a_silent_stream_is_reported(made):
    helper = made.helper_stub
    made.python_recorder.ingest(np.full(160, 0.1, dtype=np.float32), 100)
    made.recorder.reset()
    assert made.python_recorder.ring.count == 0 and helper.names() == ["audio.reset"]
    helper.fail["audio.reset"] = NativeError("timeout")
    made.recorder.reset()                                                    # logged, not raised
    made.microphone.open()
    helper.status = {"blocks": 12, "zero_blocks": 12}
    assert made.microphone.delivers_only_zeros
    helper.status = {"blocks": 12, "zero_blocks": 11}
    assert not made.microphone.delivers_only_zeros
    helper.status = {"blocks": 5, "zero_blocks": 5}
    assert not made.microphone.delivers_only_zeros
    helper.fail["audio.status"] = NativeError("timeout")
    assert not made.microphone.delivers_only_zeros


def test_concurrent_events_and_calls_do_not_deadlock(made):
    helper = made.helper_stub
    made.microphone.open()
    helper.clips.update({i: np.zeros(160, dtype=np.float32) for i in range(1, 30)})
    done = []

    def fire():
        for i in range(1, 30):
            helper.fire("audio.level", {"rms_dbfs": -30.0, "start": i})
            helper.fire("audio.clip", finished_payload(i, 0, 160))
        done.append(1)

    events: list[ClipEvent] = []
    made.recorder.attach(events.append)
    thread = threading.Thread(target=fire)
    thread.start()
    for i in range(1, 30):
        made.recorder.begin(100 + i, 0)
        made.recorder.cancel(100 + i)
    thread.join(5)
    assert done and wait_for(lambda: len(events) == 29)


def test_dictated_audio_a_crash_left_behind_is_deleted_once(tmp_path):
    import os
    import time

    from dictator.dictation.audio_native import STALE_WAV_SECONDS
    old, fresh, other = tmp_path / "audio-0a.wav", tmp_path / "audio-0b.wav", tmp_path / "keep.wav"
    for f in (old, fresh, other):
        f.write_bytes(b"RIFF")
    past = time.time() - STALE_WAV_SECONDS - 60
    os.utime(old, (past, past))
    os.utime(other, (past, past))
    backend = AudioBackend(None, lambda *_: None, lambda _r: None, tmp_dir=lambda: tmp_path)
    assert backend.tmp() == tmp_path
    assert not old.exists() and fresh.exists() and other.exists()
    os.utime(fresh, (past, past))
    backend.tmp()                                       # once per backend: a running dictation's files are safe
    assert fresh.exists()


def test_a_clip_save_that_timed_out_is_deleted_later_too(tmp_path, monkeypatch):
    from dictator.dictation import audio_native
    monkeypatch.setattr(audio_native, "LATE_UNLINK_SECONDS", 0.05)
    written = []

    class Helper:
        def on(self, event, fn):
            return lambda: None

        def call(self, method, params=None, timeout=5.0):
            written.append(Path(params["path"]))
            raise NativeError("timeout", "no answer")

    backend = AudioBackend(Helper(), lambda *_: None, lambda _r: None, tmp_dir=lambda: tmp_path)
    recorder = audio_native._NativeRecorder(backend)
    assert len(recorder.samples(7)) == 0
    written[0].write_bytes(b"late")                     # the helper finished writing after Python gave up
    for _ in range(100):
        if not written[0].exists():
            break
        time.sleep(0.02)
    assert not written[0].exists()


def test_a_home_on_a_network_share_keeps_the_python_microphone(tmp_path):
    class Helper:
        def on(self, event, fn):
            return lambda: None

        def use(self, capability, wait=0.0):
            return True

    logs = []
    backend = AudioBackend(Helper(), lambda *_: None, lambda _r: None, log=logs.append,
                           tmp_dir=lambda: Path("//server/share/Dictator/tmp"))
    assert backend.usable() is None and backend.usable() is None
    assert len([m for m in logs if "local drive" in m]) == 1
    local = AudioBackend(Helper(), lambda *_: None, lambda _r: None, tmp_dir=lambda: tmp_path)
    assert local.usable() is not None
