"""Whisper in the native helper: GGML model pins and fetch, NativeWhisper (load, transcribe, fallback rules),
NativeTranscriber, the `native` engine plan and the dictation recognizer's fallback to faster-whisper."""
from __future__ import annotations

import asyncio
import hashlib
import struct
import threading
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from dictator.contracts import NATIVE_STATE_EVENT, NativeError, Transcript
from dictator.dictation import ggml_models
from dictator.dictation.engine_plan import ENGINE_CHOICES, ENGINE_KINDS, EnginePlan, Fallback, failed, failure, success
from dictator.dictation.service import DictationService
from dictator.dictation.settings import ENGINE_CHOICES as SETTINGS_ENGINE_CHOICES
from dictator.dictation.settings import DictationSettings
from dictator.dictation.whisper_native import NativeTranscriber, NativeWhisper, call_timeout, float_wav


def read_float_wav(data: bytes) -> np.ndarray:
    assert data[:4] == b"RIFF" and data[8:12] == b"WAVE" and data[12:16] == b"fmt "
    tag, channels, rate, _byte_rate, _align, bits = struct.unpack("<HHIIHH", data[20:36])
    assert (tag, channels, rate, bits) == (3, 1, 16_000, 32)
    assert data[36:40] == b"data" and struct.unpack("<I", data[40:44])[0] == len(data) - 44
    return np.frombuffer(data[44:], "<f4")


class StubHelper:
    """NativeHelper with a `whisper` namespace answering from a script."""

    def __init__(self):
        self.ready = True
        self.calls: list[tuple[str, dict]] = []
        self.loaded = False
        self.fail: dict[str, list[NativeError]] = {}
        self.subscribers: dict[str, list] = {}
        self.heard: list[np.ndarray] = []
        self.reply = {"text": " Hello there ", "language": "en", "confidence": 0.9, "timings": {"total_ms": 5}}

    def use(self, capability, *, wait=0.0):
        assert capability == "whisper"
        return self.ready

    def on(self, event, fn):
        self.subscribers.setdefault(event, []).append(fn)
        return lambda: self.subscribers[event].remove(fn)

    def fire(self, event, data):
        for fn in list(self.subscribers.get(event, [])):
            fn(data)

    def call(self, method, params=None, timeout=5.0):
        self.calls.append((method, dict(params or {})))
        queued = self.fail.get(method)
        if queued:
            raise queued.pop(0)
        if method == "whisper.load":
            self.loaded = True
            return {"already_loaded": False, "status": {"state": "ready"}}
        if method == "whisper.transcribe":
            if not self.loaded:
                raise NativeError("unavailable", "no Whisper model is loaded")
            self.heard.append(read_float_wav(Path(params["wav"]).read_bytes()).copy())
            return self.reply
        return {}

    def names(self):
        return [m for m, _ in self.calls]


def place(root: Path, *models: ggml_models.GgmlModel) -> None:
    """Fake model files of the pinned sizes (sparse), as `present()` sees them."""
    root.mkdir(parents=True, exist_ok=True)
    for m in models:
        with (root / m.file).open("wb") as f:
            f.truncate(m.size)


@pytest.fixture
def native(tmp_path):
    helper = StubHelper()
    settings = {"model": "small", "device": "auto"}
    nw = NativeWhisper(lambda: helper, tmp_path / "cache", lambda: (settings["model"], settings["device"]),
                       tmp_dir=lambda: tmp_path, threads=4)
    place(nw.root, ggml_models.MODELS["small"], ggml_models.VAD)
    return SimpleNamespace(nw=nw, helper=helper, settings=settings, tmp=tmp_path)


# ------------------------------------------------------------------------------------------------- models and plan
def test_models_are_pinned_and_named_like_the_settings():
    assert ggml_models.native_model_name("auto") == "small"
    assert ggml_models.native_model_name("auto", gpu=True) == "large-v3-turbo"
    assert ggml_models.native_model_name("small") == "small"
    assert ggml_models.native_model_name("medium") is None and ggml_models.native_model_name("distil-large-v3") is None
    for m in [*ggml_models.MODELS.values(), ggml_models.VAD]:
        assert len(m.sha256) == 64 and int(m.sha256, 16) >= 0 and m.size > 100_000
        assert m.url.startswith("https://huggingface.co/") and m.url.endswith("/resolve/main/" + m.file)
    assert ggml_models.MODELS["large-v3-turbo-q5_0"].file == "ggml-large-v3-turbo-q5_0.bin"
    assert ggml_models.models_root(Path("C:/cache")) == Path("C:/cache/whisper/ggml")


def test_fetch_keeps_only_a_file_whose_hash_matches(tmp_path):
    body = b"x" * 3000
    model = ggml_models.GgmlModel("t", "ggml-t.bin", "o/r", hashlib.sha256(body).hexdigest(), len(body))
    fractions = []
    path = ggml_models.fetch(model, tmp_path, fractions.append, chunks=lambda _u: [body[:1000], body[1000:]])
    assert path.read_bytes() == body and fractions[-1] == 1.0 and ggml_models.present(model, tmp_path)
    assert ggml_models.fetch(model, tmp_path, chunks=lambda _u: pytest.fail("downloaded twice")) == path

    wrong = ggml_models.GgmlModel("w", "ggml-w.bin", "o/r", "0" * 64, len(body))
    with pytest.raises(RuntimeError, match="SHA-256"):
        ggml_models.fetch(wrong, tmp_path, chunks=lambda _u: [body])
    too_much = ggml_models.GgmlModel("m", "ggml-m.bin", "o/r", model.sha256, 10)
    with pytest.raises(RuntimeError, match="pinned size"):
        ggml_models.fetch(too_much, tmp_path, chunks=lambda _u: [body])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ggml-t.bin"]       # no .part files, nothing unverified


def test_the_native_engine_kind_and_plan():
    assert "native" in ENGINE_KINDS and "native" in ENGINE_CHOICES and ENGINE_CHOICES == SETTINGS_ENGINE_CHOICES
    assert DictationSettings.from_json({"engine": "native"}).engine == "native"
    assert EnginePlan.choose("native", whisper_ready=False, native_ready=True) == EnginePlan("native", "native")
    assert EnginePlan.choose("native", whisper_ready=True, native_ready=False).primary == "native"
    p = EnginePlan.choose("native", whisper_ready=False, whisper_reason="no model", native_ready=False)
    assert p.primary is None and p.unavailable_reason == "no model"
    # automatic is unchanged (T09 decides), and native may fall back once to an external engine like whisper.
    assert EnginePlan.choose("automatic", whisper_ready=True, native_ready=True).primary == "whisper"
    plan = EnginePlan("automatic", "native", "external")
    assert Fallback.backup("native", plan, retried=False) == "external"
    assert Fallback.decide("native", failure(failed("x")), -10.0, plan, False).kind == "retry"
    assert Fallback.decide("native", success("hi"), -10.0, plan, False).kind == "accept"


def test_float_wav_and_timeouts():
    x = np.array([0.5, -0.25, 1.0], dtype=np.float32)
    assert np.array_equal(read_float_wav(float_wav(x)), x)
    assert call_timeout(0) == 30.0 and call_timeout(16_000 * 60) == 210.0 and call_timeout(10**9) == 1800.0


# ------------------------------------------------------------------------------------------------- NativeWhisper
def test_loads_once_then_transcribes_through_a_float_wav_that_is_deleted(native):
    samples = np.linspace(-0.5, 0.5, 1600, dtype=np.float32)
    reply = native.nw.transcribe(samples, ["uz", "ru"])
    assert reply["text"] == "Hello there" and reply["language"] == "en" and reply["confidence"] == 0.9
    load = native.helper.calls[0]
    assert load[0] == "whisper.load"
    assert load[1] == {"model_path": str(native.nw.root / "ggml-small.bin"), "threads": 4, "device": "cpu",
                       "vad_model_path": str(native.nw.root / "ggml-silero-v5.1.2.bin")}
    method, params = native.helper.calls[1]
    assert method == "whisper.transcribe" and params["languages"] == ["uz", "ru"] and params["preview"] is False
    assert np.array_equal(native.helper.heard[0], samples)
    assert not Path(params["wav"]).exists()
    native.nw.transcribe(samples, [], preview=True)
    assert native.helper.names() == ["whisper.load", "whisper.transcribe", "whisper.transcribe"]
    assert native.helper.calls[-1][1]["preview"] is True


def test_a_helper_state_change_forgets_the_model_and_a_lost_model_is_loaded_again(native):
    native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    native.helper.fire(NATIVE_STATE_EVENT, SimpleNamespace(state="restarting"))
    native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    assert native.helper.names().count("whisper.load") == 2
    native.helper.loaded = False                        # restarted behind our back: the helper says so
    native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    assert native.helper.names()[-3:] == ["whisper.transcribe", "whisper.load", "whisper.transcribe"]


def test_a_settings_change_loads_the_other_model(native):
    place(native.nw.root, ggml_models.MODELS["tiny"])
    native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    native.settings["model"] = "tiny"
    native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    loads = [p["model_path"] for m, p in native.helper.calls if m == "whisper.load"]
    assert [Path(p).name for p in loads] == ["ggml-small.bin", "ggml-tiny.bin"]


def test_reasons_it_cannot_run(native):
    assert native.nw.usable() and native.nw.reason() is None
    native.helper.ready = False
    assert "not ready" in native.nw.reason()
    native.helper.ready = True
    native.settings["model"] = "medium"
    assert "no native model" in native.nw.reason()
    native.settings["model"] = "large-v3-turbo"
    assert "not downloaded" in native.nw.reason()
    with pytest.raises(NativeError) as e:
        native.nw.ensure_loaded()
    assert e.value.code == "unavailable"
    nobody = NativeWhisper(lambda: None, native.tmp, lambda: ("small", "auto"))
    assert not nobody.usable()


def test_too_long_and_errors_propagate(native):
    with pytest.raises(ValueError, match="too long"):
        native.nw.transcribe(np.zeros(15 * 60 * 16_000 + 1, np.float32), ["en"])
    native.helper.fail["whisper.transcribe"] = [NativeError("busy", "superseded by a newer transcription")]
    with pytest.raises(NativeError) as e:
        native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    assert e.value.code == "busy"
    assert not list(native.tmp.glob("whisper-*.wav"))


def test_prepare_downloads_what_is_missing_then_loads(tmp_path):
    helper = StubHelper()
    fetched = []

    def fetch(model, root, *_a):
        fetched.append(model.name)
        place(root, model)
        return root / model.file
    changed = threading.Event()
    nw = NativeWhisper(lambda: helper, tmp_path / "cache", lambda: ("auto", "auto"), fetch=fetch,
                       on_change=changed.set)
    assert not nw.usable()
    nw.prepare()
    assert changed.wait(5)
    assert fetched == ["silero-v5.1.2", "small"] and nw.usable() and helper.names() == ["whisper.load"]


def test_a_ready_helper_is_warmed_when_the_engine_is_chosen(native):
    native.nw._warm = lambda: True
    native.nw.helper()                                  # subscribes
    native.helper.fire(NATIVE_STATE_EVENT, SimpleNamespace(state="ready"))
    for _ in range(100):
        if native.helper.loaded:
            break
        threading.Event().wait(0.02)
    assert native.helper.names() == ["whisper.load"]


# ------------------------------------------------------------------------------------------------- NativeTranscriber
class FakeFallback:
    name = "whisper-local"
    worker = "the faster-whisper worker"

    def __init__(self):
        self.calls = []

    async def transcribe(self, wav, languages=None):
        self.calls.append(languages)
        return Transcript("from faster-whisper", "uz", 0.5)


def wav16(samples: np.ndarray) -> bytes:
    from dictator.dictation.audio_core import wav_bytes
    return wav_bytes(samples)


def test_the_transcriber_uses_native_when_chosen_and_falls_back(native):
    fallback = FakeFallback()
    active = {"on": True}
    t = NativeTranscriber(native.nw, fallback, lambda: active["on"], default_languages=lambda: ["uz", "ru"])
    assert t.name == "whisper-local" and t.worker == fallback.worker
    data = wav16(np.zeros(1600, np.float32))
    got = asyncio.run(t.transcribe(data))
    assert got == Transcript("Hello there", "en", 0.9)
    assert native.helper.calls[-1][1]["languages"] == ["uz", "ru"]

    native.helper.fail["whisper.transcribe"] = [NativeError("unavailable", "no such thing")]
    assert asyncio.run(t.transcribe(data, ["en"])).text == "from faster-whisper"
    native.helper.fail["whisper.transcribe"] = [NativeError("not_running")]
    assert asyncio.run(t.transcribe(data)).text == "from faster-whisper"
    native.helper.fail["whisper.transcribe"] = [NativeError("bad_request", "unsupported WAV file: x")]
    assert asyncio.run(t.transcribe(data)).text == "from faster-whisper"      # our own mistake: faster-whisper
    native.helper.fail["whisper.transcribe"] = [NativeError("busy", "cancelled")]
    with pytest.raises(RuntimeError, match="cancelled"):
        asyncio.run(t.transcribe(data))
    with pytest.raises(RuntimeError, match="too long"):
        asyncio.run(t.transcribe(b"RIFF" + b"\0" * (25 * 1024 * 1024)))
    active["on"] = False
    before = len(native.helper.calls)
    assert asyncio.run(t.transcribe(data)).text == "from faster-whisper"
    assert len(native.helper.calls) == before


# ------------------------------------------------------------------------------------------------- the service
class FakeWorker:
    def __init__(self):
        self.submitted = []
        self.status = SimpleNamespace(state="stopped", model="", device="", error="")
        self.usable = self.ready = False
        self.started = threading.Event()

    def start(self):
        self.status.state = "starting"
        self.started.set()

    def restart(self, config=None):
        self.start()

    def submit(self, *, audio=None, languages=None, preview=False, encoded=None):
        self.submitted.append((audio, languages, preview))
        f: Future = Future()
        f.set_result({"text": "faster", "language": "uz"})
        return f


def service_with(tmp_path, native) -> DictationService:
    service = DictationService(state_dir=tmp_path / "state", cache_dir=tmp_path / "cache")
    service.update_settings(engine="native")
    service.native_whisper = native.nw
    native.nw._on_change = service._refresh_plan        # as DictationService wires its own NativeWhisper
    service.worker = FakeWorker()
    service._languages = ["uz", "ru"]
    return service


def test_the_native_recognizer_transcribes_and_remembers_the_language(tmp_path, native):
    service = service_with(tmp_path, native)
    recognizer = service._make_recognizer("native", 1)
    assert recognizer.kind == "native"
    recognizer.append(np.zeros(800, np.float32))
    result = recognizer.finish().result(10)
    assert result.ok and result.text == "Hello there"
    assert recognizer.detected_language == "en" and service.worker.submitted == []


def test_the_native_recognizer_falls_back_to_faster_whisper(tmp_path, native):
    service = service_with(tmp_path, native)
    native.helper.fail["whisper.load"] = [NativeError("unavailable", "this CPU lacks the instructions")]
    recognizer = service._make_recognizer("native", 1)
    recognizer.append(np.zeros(800, np.float32))
    result = recognizer.finish().result(10)
    assert result.ok and result.text == "faster"
    assert service.worker.submitted[0][1] == ["uz", "ru"]

    native.helper.ready = False                         # helper off: straight to faster-whisper
    recognizer = service._make_recognizer("native", 2)
    recognizer.append(np.zeros(800, np.float32))
    assert recognizer.finish().result(10).text == "faster"

    native.helper.ready = True                          # back (a new helper process: the failed load is forgotten)
    native.helper.fire(NATIVE_STATE_EVENT, SimpleNamespace(state="ready"))
    # a cancelled or superseded job is not retried elsewhere
    native.helper.fail["whisper.transcribe"] = [NativeError("busy", "cancelled")]
    recognizer = service._make_recognizer("native", 3)
    recognizer.append(np.zeros(800, np.float32))
    result = recognizer.finish().result(10)
    assert not result.ok and result.error.detail == "cancelled" and len(service.worker.submitted) == 2


def test_the_plan_and_status_name_the_native_engine(tmp_path, native):
    service = service_with(tmp_path, native)
    service._refresh_plan()
    assert service.status.engine == "native" and service.status.model == "small"
    assert service.status.device == "cpu (native)"
    preview = service._native_preview(np.zeros(32_000, np.float32), ["en"]).result(10)
    assert preview.volatile == "Hello there" and native.helper.calls[-1][1]["preview"] is True


def test_losing_the_helper_or_leaving_native_keeps_dictation_available(tmp_path, native):
    service = service_with(tmp_path, native)
    service._started = True                             # as after start() with native chosen: faster-whisper stopped
    service._refresh_plan()
    assert service.status.engine == "native" and not service.worker.started.is_set()

    native.helper.ready = False                         # the helper goes away (crash, restart window, switched off)
    native.helper.fire(NATIVE_STATE_EVENT, SimpleNamespace(state="restarting"))
    assert service.status.engine == "native"            # still planned: the recognizer falls back per transcription
    assert service.worker.started.wait(5)               # and faster-whisper is warming up for it

    service.worker = FakeWorker()                       # leaving native with faster-whisper stopped
    native.helper.ready = True
    service.update_settings(engine="automatic")
    assert service.status.engine == "whisper"
    assert service.worker.started.wait(5)


def test_a_failed_load_is_not_retried_until_something_changes(native):
    native.helper.fail["whisper.load"] = [NativeError("unavailable", "cannot load the Whisper model")]
    with pytest.raises(NativeError):
        native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    assert "failed to load" in native.nw.reason()
    with pytest.raises(NativeError):
        native.nw.ensure_loaded()
    assert native.helper.names() == ["whisper.load"]   # not asked again
    native.helper.fire(NATIVE_STATE_EVENT, SimpleNamespace(state="ready"))
    assert native.nw.usable()
    native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    assert native.helper.names() == ["whisper.load", "whisper.load", "whisper.transcribe"]


def test_a_gpu_setting_leaves_it_to_faster_whisper(native):
    native.settings["device"] = "cuda"
    assert native.nw.reason() == "the native engine runs on the CPU only"


def test_a_timeout_cancels_the_helpers_job_before_falling_back(native):
    native.helper.fail["whisper.transcribe"] = [NativeError("timeout", "no answer in time")]
    with pytest.raises(NativeError):
        native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    assert native.helper.calls[-1] == ("whisper.cancel", {})


def test_temporary_wavs_left_by_a_crash_are_swept(native):
    import os
    old = native.tmp / "whisper-0123456789abcdef.wav"
    fresh = native.tmp / "whisper-fedcba9876543210.wav"
    old.write_bytes(b"x")
    fresh.write_bytes(b"y")
    os.utime(old, (1, 1))
    native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    assert not old.exists() and fresh.exists()
