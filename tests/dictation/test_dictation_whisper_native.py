"""Whisper in the native helper: GGML model pins and fetch, NativeWhisper (load, transcribe, fallback rules, the
helper's GPUs), NativeTranscriber, the `native` engine plan, `automatic` from the stored benchmark and the dictation
recognizer's fallback to faster-whisper."""
from __future__ import annotations

import asyncio
import hashlib
import struct
import sys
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
        self.switch = "auto"                            # `off` while native.enabled is false
        self.calls: list[tuple[str, dict]] = []
        self.loaded = False
        self.fail: dict[str, list[NativeError]] = {}
        self.subscribers: dict[str, list] = {}
        self.heard: list[np.ndarray] = []
        self.gpus: list[str] = []                       # the helper's GPU devices (a CPU build: none)
        self.reply = {"text": " Hello there ", "language": "en", "confidence": 0.9, "timings": {"total_ms": 5}}

    def use(self, capability, *, wait=0.0):
        assert capability == "whisper"
        return self.ready

    def mode(self, capability):
        assert capability == "whisper"
        return self.switch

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
        if method == "whisper.devices":
            return {"backends": ["vulkan"] if self.gpus else [], "devices": [{"description": g} for g in self.gpus]}
        if method == "whisper.load":
            self.loaded = True
            gpu = params["device"] == "gpu"
            return {"already_loaded": False, "status": {"state": "ready", "device": "gpu" if gpu else "cpu",
                                                        "gpu": self.gpus[0] if gpu else ""}}
        if method == "whisper.transcribe":
            if not self.loaded:
                raise NativeError("unavailable", "no Whisper model is loaded")
            self.heard.append(read_float_wav(Path(params["wav"]).read_bytes()).copy())
            return self.reply
        return {}

    def names(self):
        return [m for m, _ in self.calls]


def place(root: Path, *models: ggml_models.GgmlModel) -> None:
    """Fake model files of the pinned sizes, as `present()` sees them."""
    root.mkdir(parents=True, exist_ok=True)
    for m in models:
        with (root / m.file).open("wb") as f:
            _set_size(f, m.size)


def _set_size(f, size: int) -> None:
    """Python's truncate() writes the zeros out on Windows (1.6 GB for large-v3-turbo: seconds on a slow disk);
    SetEndOfFile only moves the end."""
    if sys.platform != "win32":
        f.truncate(size)
        return
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong, ctypes.c_void_p, wintypes.DWORD]
    kernel32.SetEndOfFile.argtypes = [wintypes.HANDLE]
    handle = msvcrt.get_osfhandle(f.fileno())
    if not (kernel32.SetFilePointerEx(handle, size, None, 0) and kernel32.SetEndOfFile(handle)):
        raise ctypes.WinError(ctypes.get_last_error())


@pytest.fixture
def native(tmp_path):
    helper = StubHelper()
    settings = {"model": "small", "device": "auto"}
    nw = NativeWhisper(lambda: helper, tmp_path / "cache", lambda: (settings["model"], settings["device"]),
                       tmp_dir=lambda: tmp_path, threads=4)
    place(nw.root, ggml_models.MODELS["small"], ggml_models.VAD)
    assert nw.devices() == []                          # a CPU-only helper, as the app asks it in prepare()
    helper.calls.clear()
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
    # automatic: native only when the benchmark prefers it and it can run (T09); native may fall back once to an
    # external engine like whisper.
    assert EnginePlan.choose("automatic", whisper_ready=True, native_ready=True).primary == "whisper"
    assert EnginePlan.choose("automatic", whisper_ready=True, native_ready=False, prefer_native=True).primary == "whisper"
    assert EnginePlan.choose("automatic", whisper_ready=False, native_ready=True, prefer_native=True, external=True) \
        == EnginePlan("automatic", "native", "external")
    plan = EnginePlan("automatic", "native", "external")
    assert Fallback.backup("native", plan, retried=False) == "external"
    assert Fallback.decide("native", failure(failed("x")), -10.0, plan, False).kind == "retry"
    assert Fallback.decide("native", success("hi"), -10.0, plan, False).kind == "accept"


def test_float_wav_and_timeouts():
    x = np.array([0.5, -0.25, 1.0], dtype=np.float32)
    assert np.array_equal(read_float_wav(float_wav(x)), x)
    # A float WAV (Python's `wave` reads PCM only) still decodes, through PyAV, instead of raising wave.Error.
    pytest.importorskip("av")
    from dictator.dictation.whisper_engine import decode
    tone = (0.5 * np.sin(np.arange(16_000) / 10)).astype(np.float32)
    assert np.allclose(decode(float_wav(tone)), tone, atol=1e-4)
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


@pytest.mark.parametrize(("gpus", "model", "device"), [([], "small", "cpu"), (["GPU X"], "large-v3-turbo", "gpu")])
def test_prepare_looks_for_a_gpu_downloads_what_is_missing_then_loads(tmp_path, gpus, model, device):
    helper = StubHelper()
    helper.gpus = gpus
    fetched = []

    def fetch(m, root, *_a):
        fetched.append(m.name)
        place(root, m)
        return root / m.file
    changed = threading.Event()
    nw = NativeWhisper(lambda: helper, tmp_path / "cache", lambda: ("auto", "auto"), fetch=fetch,
                       on_change=changed.set)
    assert not nw.usable() and "GPU" in nw.reason()
    nw.prepare()
    assert changed.wait(5)
    assert fetched == ["silero-v5.1.2", model] and nw.usable()
    assert helper.names() == ["whisper.devices", "whisper.load"] and helper.calls[1][1]["device"] == device
    assert nw.loaded_device == ("gpu (GPU X)" if gpus else "cpu")


def test_a_ready_helper_is_warmed_when_the_engine_is_chosen(native):
    native.nw._warm = lambda: True
    native.nw.helper()                                  # subscribes
    native.helper.fire(NATIVE_STATE_EVENT, SimpleNamespace(state="ready"))
    for _ in range(100):
        if native.helper.loaded:
            break
        threading.Event().wait(0.02)
    assert native.helper.names() == ["whisper.devices", "whisper.load"]     # a new helper: its GPUs asked again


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
    native.helper.fail["whisper.transcribe"] = [NativeError("lost", "the helper exited")]   # nothing typed: redo it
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
    service._started = service._worker_deferred = True  # as after start() with native chosen: faster-whisper stopped
    service._refresh_plan()
    assert service.status.engine == "native" and not service.worker.started.is_set()

    native.helper.ready = False                         # the helper goes away (crash, restart window, switched off)
    native.helper.fire(NATIVE_STATE_EVENT, SimpleNamespace(state="restarting"))
    assert service.status.engine == "native"            # still planned: the recognizer falls back per transcription
    assert service.worker.started.wait(5)               # and faster-whisper is warming up for it

    service.worker = FakeWorker()                       # leaving native with faster-whisper stopped
    service._worker_deferred = True
    native.helper.ready = True
    service.update_settings(engine="automatic")
    assert service.status.engine == "whisper"
    assert service.worker.started.wait(5)


class RestartingWorker(FakeWorker):
    """Like WhisperWorker: restart() is stop() (listeners hear "stopped" at once), the new config, start()."""

    def __init__(self, config):
        super().__init__()
        self.config = config
        self.listeners = []
        self.lock = threading.Lock()
        self.started_with: list[str] = []

    def on_status(self, fn):
        self.listeners.append(fn)

    def start(self):
        with self.lock:
            if self.status.state != "stopped":
                return
            self.started_with.append(self.config.model)
            self.status.state = "starting"
            self.started.set()

    def stop(self):
        self.status.state = "stopped"
        for fn in self.listeners:
            fn(self.status)

    def restart(self, config=None):
        self.stop()
        threading.Event().wait(0.05)                     # the window a background start() raced into (T11 review)
        if config is not None:
            self.config = config
        self.start()


def test_a_model_change_restarts_faster_whisper_with_the_new_model(tmp_path):
    service = DictationService(state_dir=tmp_path / "state", cache_dir=tmp_path / "cache")   # no helper at all
    worker = RestartingWorker(service._whisper_config())
    worker.on_status(lambda _s: service._refresh_plan())
    service.worker = worker
    service._started = True                             # as after start(): faster-whisper running
    worker.start()
    service.update_settings(whisper_model="large-v3")
    threading.Event().wait(0.2)
    assert worker.started_with == ["auto", "large-v3"]


def test_a_deferred_worker_that_fails_to_start_is_tried_again(tmp_path, native):
    service = service_with(tmp_path, native)
    service._started = service._worker_deferred = True

    class Broken(FakeWorker):
        def start(self):
            raise OSError("cannot spawn")
    service.worker = Broken()
    service._start_deferred_worker()
    assert service._worker_deferred                     # the next refresh starts it again


def test_a_failed_load_is_not_retried_until_something_changes(native):
    native.helper.fail["whisper.load"] = [NativeError("unavailable", "cannot load the Whisper model")]
    with pytest.raises(NativeError):
        native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    assert "failed to load" in native.nw.reason()
    with pytest.raises(NativeError):
        native.nw.ensure_loaded()
    assert native.helper.names() == ["whisper.load"]   # not asked again
    native.helper.fire(NATIVE_STATE_EVENT, SimpleNamespace(state="ready"))
    assert not native.nw.usable()                       # a new helper: its GPUs are not known yet
    assert native.nw.usable(resolve=True)
    native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    assert native.helper.names() == ["whisper.load", "whisper.devices", "whisper.load", "whisper.transcribe"]


def test_a_switched_off_helper_downloads_nothing(native, monkeypatch):
    native.helper.switch = "off"                        # native.enabled false (or whisper off), engine `native`
    fetched = []
    monkeypatch.setattr(native.nw, "_fetch", lambda m, root: fetched.append(m.file))
    native.nw.prepare()
    assert not native.nw.pending() and not native.nw._fetching
    threading.Event().wait(0.1)
    assert fetched == [] and native.helper.calls == []


def test_a_gpu_setting_without_a_gpu_in_the_helper_leaves_it_to_faster_whisper(native):
    native.settings["device"] = "cuda"
    assert native.nw.reason() == "the native helper has no GPU to use"
    with pytest.raises(NativeError) as e:               # never the CPU model in place of the GPU one
        native.nw.transcribe(np.zeros(160, np.float32), ["en"])
    assert e.value.code == "unavailable" and "no GPU" in e.value.message
    native.nw.prepare()                                 # nothing to download or load either
    for _ in range(100):
        if not native.nw._fetching:
            break
        threading.Event().wait(0.02)
    assert "whisper.load" not in native.helper.names()


def test_an_unanswered_gpu_check_loads_nothing_and_the_dictation_does_not_wait_long(native):
    native.helper.fire(NATIVE_STATE_EVENT, SimpleNamespace(state="ready"))     # a new helper: GPUs unknown
    native.helper.fail["whisper.devices"] = [NativeError("timeout", "queued behind a load")] * 3
    timeouts = []
    call = native.helper.call
    native.helper.call = lambda m, p=None, timeout=5.0: (timeouts.append((m, timeout)), call(m, p, timeout))[1]
    assert not native.nw.usable(resolve=True)
    assert timeouts == [("whisper.devices", 3.0)]
    with pytest.raises(NativeError) as e:
        native.nw.ensure_loaded()
    assert e.value.code == "unavailable" and "GPU" in e.value.message
    assert "whisper.load" not in native.helper.names()


def test_the_gpu_of_a_gpu_build_runs_large_v3_turbo_for_auto(tmp_path):
    helper = StubHelper()
    helper.gpus = ["NVIDIA GeForce RTX X", "Intel UHD"]
    settings = {"model": "auto", "device": "auto"}
    nw = NativeWhisper(lambda: helper, tmp_path / "cache", lambda: (settings["model"], settings["device"]),
                       tmp_dir=lambda: tmp_path, threads=4)
    place(nw.root, ggml_models.MODELS["large-v3-turbo"], ggml_models.MODELS["small"], ggml_models.VAD)
    assert "not looked for a GPU" in nw.reason()
    assert nw.usable(resolve=True) and nw.gpu() and nw.model().name == "large-v3-turbo"
    nw.transcribe(np.zeros(160, np.float32), ["uz"])
    load = next(p for m, p in helper.calls if m == "whisper.load")
    assert load["device"] == "gpu" and load["model_path"].endswith("ggml-large-v3-turbo.bin")
    assert nw.loaded_device == "gpu (NVIDIA GeForce RTX X)"
    settings["device"] = "cpu"                         # the CPU asked for: small on the CPU, the GPU never used
    assert not nw.gpu() and nw.model().name == "small"
    nw.transcribe(np.zeros(160, np.float32), ["uz"])
    load = [p for m, p in helper.calls if m == "whisper.load"][-1]
    assert load["device"] == "cpu" and load["model_path"].endswith("ggml-small.bin")
    assert helper.names().count("whisper.devices") == 1       # asked once per helper process
    settings["device"] = "cuda"
    assert nw.reason() is None and nw._params(nw.model())["device"] == "gpu"


def test_an_older_helper_without_devices_means_the_cpu_and_a_timeout_asks_again(native):
    native.helper.fail["whisper.devices"] = [NativeError("timeout", "slow driver"), NativeError("unknown_method", "")]
    native.helper.fire(NATIVE_STATE_EVENT, SimpleNamespace(state="ready"))
    assert native.nw.devices() == [] and native.nw._gpus is None         # a timeout is not remembered
    assert native.nw.devices() == [] and native.nw._gpus == []           # unknown_method: the CPU only
    assert native.nw.usable() and not native.nw.gpu()
    assert native.helper.names() == ["whisper.devices", "whisper.devices"]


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


# ------------------------------------------------------------------------------------------------- automatic
def stored_measurement(service, *, native_seconds: float, native_errors: int = 5):
    from dictator import __version__
    from dictator.dictation import engine_bench as eb

    def run(engine, seconds, errors):
        return eb.EngineRun(engine, "small", "cpu", 1.0, [
            eb.ClipResult(clip, clip.split("-")[0], seconds, seconds, errors, 100, errors, 500) for clip in eb.CLIPS])
    s = service.settings
    m = eb.Measurement(s.whisper_model, s.whisper_device, eb.machine_id(), __version__, "2026-12-17T10:00:00Z",
                       run("native", native_seconds, native_errors), run("whisper", 1.0, 5))
    eb.store(service.state_dir / eb.RECORD_FILE, m)


def test_automatic_uses_native_only_when_the_stored_benchmark_prefers_it(tmp_path, native):
    service = service_with(tmp_path, native)
    service.update_settings(engine="automatic")
    service.worker.status.state = "ready"
    service._refresh_plan()
    assert service.status.engine == "whisper"           # no measurement: faster-whisper, as before

    stored_measurement(service, native_seconds=0.5)     # as accurate and faster
    service.reload_benchmark()
    assert service._native_chosen() and service.status.engine == "native"
    assert service.status.device == "cpu (native)" and service.transcriber.active()

    stored_measurement(service, native_seconds=0.5, native_errors=8)       # 3 points worse: faster-whisper
    service.reload_benchmark()
    assert service.status.engine == "whisper" and not service.transcriber.active()

    stored_measurement(service, native_seconds=2.0)     # slower: faster-whisper
    service.reload_benchmark()
    assert service.status.engine == "whisper"


def test_automatic_needs_a_measurement_for_the_current_settings(tmp_path, native):
    service = service_with(tmp_path, native)
    service.update_settings(engine="automatic")
    service.worker.status.state = "ready"
    stored_measurement(service, native_seconds=0.5)
    service.reload_benchmark()
    assert service.status.engine == "native"
    service.update_settings(whisper_device="cpu")       # measured for auto, not for cpu
    assert service.status.engine == "whisper"
    native.helper.ready = False                         # preferred but the helper cannot run it now
    service.update_settings(whisper_device="auto")
    assert service._native_chosen() and service.status.engine == "whisper"


def test_the_benchmark_is_read_when_the_service_is_made(tmp_path, native):
    first = service_with(tmp_path, native)
    first.update_settings(engine="automatic")
    stored_measurement(first, native_seconds=0.5)
    second = DictationService(state_dir=tmp_path / "state", cache_dir=tmp_path / "cache")
    assert second._native_chosen()


@pytest.mark.parametrize("gpu_check", ["answers", "times out"])
def test_faster_whisper_waits_for_the_native_gpu_check_only_while_it_runs(tmp_path, native, gpu_check):
    service = service_with(tmp_path, native)
    native.helper.gpus = ["GPU X"]
    place(native.nw.root, ggml_models.MODELS["large-v3-turbo"])
    native.helper.fire(NATIVE_STATE_EVENT, SimpleNamespace(state="restarting"))   # a new helper: GPUs unknown
    release = threading.Event()
    call = native.helper.call

    def slow_devices(method, params=None, timeout=5.0):
        if method == "whisper.devices":
            assert release.wait(5)
            if gpu_check == "times out":
                raise NativeError("timeout", "the driver is slow")
        return call(method, params, timeout)
    native.helper.call = slow_devices
    service._started = service._worker_deferred = True  # as start() with native chosen and its GPU check running
    native.nw.prepare()
    assert native.nw.pending()
    service._refresh_plan()
    assert not service.worker.started.is_set()          # not while the GPU check runs
    release.set()
    for _ in range(250):
        if not native.nw.pending():
            break
        threading.Event().wait(0.02)
    if gpu_check == "answers":                          # native on the GPU: faster-whisper never needed
        for _ in range(250):
            if native.helper.loaded:
                break
            threading.Event().wait(0.02)
        assert native.nw.usable() and native.nw.gpu() and not service.worker.started.wait(0.3)
        assert service.status.engine == "native" and service.status.device.startswith("gpu")
    else:                                               # no answer: faster-whisper is warmed up after all
        assert service.worker.started.wait(5)
