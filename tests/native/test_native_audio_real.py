"""The `audio` namespace and its Python adapter through the real dictator-native.exe (skipped until it is built).

No microphone is opened here (that is an interactive test: `cargo test --release --test audio -- --ignored
--nocapture` in native/). What runs: device listing, the clip bookkeeping, and the adapter reading a clip back through
the helper's WAV export.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from dictator.dictation.audio_native import AudioBackend
from dictator.native.helper import NativeHelper, Timings
from dictator.native.locate import find_exe
from dictator.native.settings import SettingsStore

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "native" / "target" / "release" / "dictator-native.exe"
pytestmark = [pytest.mark.skipif(not REAL.is_file(), reason="dictator-native.exe is not built"),
              pytest.mark.skipif(sys.platform != "win32", reason="Windows only")]

MS = 1_000_000


@pytest.fixture
def helper(tmp_path):
    lines: list[str] = []
    store = SettingsStore(tmp_path / "native.json")
    store.update(enabled=True, audio="on")
    h = NativeHelper(store, log=lines.append, locate=lambda: find_exe({}, prefix=str(ROOT / ".venv")),
                     timings=Timings(ping_interval=0.3, backoff_first=0.05))
    h.start()
    assert h.wait_ready(10), lines
    yield h
    h.close()


def test_the_helper_offers_audio_and_lists_devices_or_says_why_not(helper):
    assert "audio" in helper.status().features and helper.use("audio")
    try:
        devices = helper.call("audio.devices", {}, timeout=10)["devices"]
    except Exception as e:  # noqa: BLE001 - a machine with no capture device answers `unavailable`
        assert getattr(e, "code", "") == "unavailable", e
        return
    for device in devices:
        assert device["name"] and device["id"] and device["rate"] >= 8000


def test_an_empty_clip_goes_through_the_adapter_and_the_wav_export(helper, tmp_path):
    events = []
    backend = AudioBackend(helper, lambda *_: None, lambda _r: None, tmp_dir=lambda: tmp_path)
    backend.recorder.attach(events.append)
    backend.native_open = True                      # no microphone is opened: only the clip bookkeeping is exercised
    try:
        start = 5_000 * MS
        backend.recorder.reset()
        backend.recorder.begin(7, start)
        assert backend.recorder.active_ids == [7]
        assert backend.recorder.samples(7).size == 0
        event = backend.recorder.finish(7, start, start, start + 100 * MS)
        assert event is not None and event.kind == "finished"
        assert event.clip.start == start and event.clip.samples.size == 0 and event.clip.tail_samples == 0
        assert event.clip.stats.loudest_dbfs == -120.0
        assert helper.call("audio.status", {})["kept_clips"] == [], "the adapter released the helper's copy"
        assert not list(tmp_path.glob("audio-*.wav"))
        # a clip that waits for a tail that never comes
        backend.recorder.begin(8, start)
        assert backend.recorder.finish(8, start + 10 * MS, start + 20 * MS, start + 100 * MS) is None
        assert backend.recorder.expire(start + 99 * MS) == []
        expired = backend.recorder.expire(start + 100 * MS)
        assert [(e.kind, e.id) for e in expired] == [("finished", 8)]
        assert helper.call("audio.status", {})["kept_clips"] == []
    finally:
        backend.native_open = False
        backend.close()
