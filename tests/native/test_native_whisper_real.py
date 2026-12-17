"""The `whisper` namespace and its Python adapter through the real dictator-native.exe and a real model.

Skipped until the exe is built and the test models are there: `cargo test --test whisper` (in native/) downloads
ggml-tiny.bin and the Silero VAD model into native/target/tmp/whisper-models (or `DICTATOR_WHISPER_TEST_MODELS`).
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

from dictator.contracts import Transcript
from dictator.dictation import ggml_models
from dictator.dictation.audio_core import read_wav, wav_bytes
from dictator.dictation.whisper_native import NativeTranscriber, NativeWhisper
from dictator.native.helper import NativeHelper, Timings
from dictator.native.locate import find_exe
from dictator.native.settings import SettingsStore

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "native" / "target" / "release" / "dictator-native.exe"
MODELS = Path(os.environ.get("DICTATOR_WHISPER_TEST_MODELS") or ROOT / "native" / "target" / "tmp" / "whisper-models")
FIXTURE = ROOT / "tests" / "native" / "fixtures" / "speech-en.wav"
NEEDED = (ggml_models.MODELS["tiny"], ggml_models.VAD)
pytestmark = [pytest.mark.skipif(sys.platform != "win32", reason="Windows only"),
              pytest.mark.skipif(not REAL.is_file(), reason="dictator-native.exe is not built"),
              pytest.mark.skipif(not all(ggml_models.present(m, MODELS) for m in NEEDED),
                                 reason="the Whisper test models are not downloaded (cargo test --test whisper)")]


def words(text: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


@pytest.fixture
def helper(tmp_path):
    lines: list[str] = []
    store = SettingsStore(tmp_path / "native.json")
    store.update(enabled=True, whisper="on")
    h = NativeHelper(store, log=lines.append, locate=lambda: find_exe({}, prefix=str(ROOT / ".venv")),
                     timings=Timings(ping_interval=0.3, backoff_first=0.05))
    h.start()
    assert h.wait_ready(10), lines
    yield h
    h.close()


@pytest.fixture
def native(helper, tmp_path):
    cache = tmp_path / "cache"
    root = ggml_models.models_root(cache)
    root.mkdir(parents=True)
    for m in NEEDED:
        try:
            os.link(MODELS / m.file, root / m.file)
        except OSError:
            shutil.copyfile(MODELS / m.file, root / m.file)
    nw = NativeWhisper(lambda: helper, cache, lambda: ("tiny", "auto"), tmp_dir=lambda: tmp_path)
    assert isinstance(nw.devices(), list)               # the helper's GPUs, as the app's prepare() asks them
    return nw


def test_the_fixture_is_transcribed_by_the_helper(helper, native):
    assert "whisper" in helper.status().features and native.usable()
    samples, rate = read_wav(FIXTURE.read_bytes())
    assert rate == 16_000
    reply = native.transcribe(samples, ["de", "en"])
    assert "quick brown fox" in words(reply["text"]) and reply["language"] == "en", reply
    assert 0.3 <= reply["confidence"] <= 1.0
    status = helper.call("whisper.status", {}, timeout=5)
    assert status["state"] == "ready" and status["model"] == "tiny" and status["vad"] is True
    preview = native.transcribe(samples[-16_000:], ["en"], preview=True)
    assert isinstance(preview["text"], str)
    assert not list(Path(native._tmp()).glob("whisper-*.wav"))


def test_the_local_transcriber_runs_natively(native):
    class NoFallback:
        name = "whisper-local"
        worker = None

        async def transcribe(self, wav, languages=None):
            raise AssertionError("faster-whisper was not needed")

    t = NativeTranscriber(native, NoFallback(), lambda: True)
    got = asyncio.run(t.transcribe(FIXTURE.read_bytes(), ["en"]))
    assert isinstance(got, Transcript) and "lazy dog" in words(got.text) and got.language == "en"
    silence = asyncio.run(t.transcribe(wav_bytes(np.zeros(16_000, np.float32)), ["uz"]))
    assert silence.text == "" and np.isfinite(silence.confidence)
