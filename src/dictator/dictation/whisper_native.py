"""Whisper in dictator-native.exe (whisper.cpp; docs/NATIVE_HELPER.md, `whisper` namespace) behind the dictation
engine kind `native` and the local `contracts.Transcriber`.

`NativeWhisper` keeps the helper's model in step with the dictation settings: the GGML file for `whisper_model`
(`ggml_models.py`, downloaded and SHA-256 checked in the background when it is missing), the Silero VAD model, the
thread count and the device. `whisper_device` `cpu` is the CPU; `cuda` is "the GPU" (the helper's GPU build, Vulkan
or CUDA: whatever it was built with); `auto` is the GPU when the helper reports one (`whisper.devices`, asked once per
helper process, off the events thread), else the CPU — and `auto` as the model is large-v3-turbo on the GPU, small on
the CPU, like faster-whisper. A new helper process has no model, so the loaded model (and the device list) is
forgotten on every `native.state` event and loaded again on the next use (no replay in `on_restart`: loading can take
longer than the replay's budget).

Audio goes to the helper as a temporary 32-bit float WAV under `DICTATOR_HOME\\tmp` (random name, deleted right
after the call): the dictation clip arrives here as samples, already read back from the helper's clip store when
the microphone is native, so this is one small file per transcription (about 640 KB for 10 s).

faster-whisper (`whisper_engine.py`) stays the fallback, per operation, when the helper cannot do the job: not
switched on or not ready, no `whisper` feature (an older CPU), its devices not known yet, the GPU asked for and the
helper having none (a CPU build), the model missing, still downloading or failing to load (not tried again until the
helper or the settings change), or the call
failing with `unavailable`, `not_running`, `lost`, `timeout` (the helper's job is cancelled first), `internal` or `bad_request`
(a request this side built wrongly). `busy` means the helper dropped a preview a newer transcription superseded, or a
cancelled one: nothing to fall back for. Everything the helper answers is untrusted.
"""
from __future__ import annotations

import contextlib
import os
import secrets
import struct
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from ..contracts import NATIVE_STATE_EVENT, NativeError, Transcript
from . import ggml_models
from .whisper_engine import DEFAULT_LANGUAGES, MAX_BYTES, MAX_SECONDS, WhisperTranscriber

CAPABILITY = "whisper"
FALLBACK_CODES = frozenset({"unavailable", "not_running", "lost", "timeout", "internal", "unknown_method",
                            "bad_request"})
STALE_WAV_SECONDS = 600                 # leftovers of a crash: older temporary WAVs are deleted on first use
LOAD_TIMEOUT = 180.0                    # large-v3-turbo from a slow disk
DEVICES_TIMEOUT = 30.0                  # the first look at the GPUs starts the Vulkan/CUDA driver (and may queue
RESOLVE_TIMEOUT = 3.0                   # behind a model load); a dictation waiting for it falls back sooner
_MAX_GPUS = 16
TOO_LONG = "The dictation is too long."
_MAX_TEXT = 1_000_000


def float_wav(samples: np.ndarray, rate: int = 16_000) -> bytes:
    """Mono 32-bit IEEE float WAV (format 3): no quantisation on the way to the helper."""
    data = np.ascontiguousarray(samples, dtype="<f4").tobytes()
    header = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE"
    header += b"fmt " + struct.pack("<IHHIIHH", 16, 3, 1, rate, rate * 4, 4, 32)
    header += b"data" + struct.pack("<I", len(data))
    return header + data


def call_timeout(samples: int) -> float:
    """Generous: a 15-minute clip on a slow CPU takes minutes."""
    return min(1800.0, 30.0 + 3.0 * samples / 16_000)


def _text(value: Any) -> str:
    return value[:_MAX_TEXT] if isinstance(value, str) else ""


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0.0
    value = float(value)
    return min(max(value, 0.0), 1.0) if value == value else 0.0


class NativeWhisper:
    def __init__(self, helper: Callable[[], Any], cache_dir: Path, settings: Callable[[], tuple[str, str]],
                 log: Callable[[str], None] | None = None, tmp_dir: Callable[[], Path] | None = None,
                 fetch: Callable[..., Path] | None = None, threads: int = 0,
                 warm: Callable[[], bool] | None = None, on_change: Callable[[], None] | None = None):
        self._helper = helper
        self.root = ggml_models.models_root(cache_dir)
        self._settings = settings                  # () -> (whisper_model, whisper_device)
        self.log = log or (lambda _m: None)
        self._tmp_dir = tmp_dir
        self._fetch = fetch or ggml_models.fetch
        self.threads = threads
        self._warm = warm or (lambda: False)       # load as soon as the helper is ready (the engine choice is native)
        self._on_change = on_change or (lambda: None)
        self._lock = threading.Lock()              # one load at a time (never taken on the native-events thread)
        self._generation = 0                       # bumped on every helper state change
        self._loaded: tuple | None = None          # what the current helper process has loaded
        self._failed: tuple | None = None          # what it failed to load (not tried again with the same key)
        self._gpus: list[str] | None = None        # the helper's GPU devices (descriptions); None: not asked yet
        self.loaded_device = ""                    # "cpu" / "gpu (<name>)" of the loaded model, for the status
        self._swept = False
        self._fetching: set[tuple] = set()
        self._fetch_lock = threading.Lock()
        self._subscribed: Any = None
        self._unsubscribe: Callable[[], None] | None = None

    # ---------------------------------------------------------------- what to load
    def model(self) -> ggml_models.GgmlModel | None:
        name = ggml_models.native_model_name(self._settings()[0], gpu=self.gpu())
        return ggml_models.MODELS.get(name) if name else None

    def _wanted(self) -> str:
        """The device setting as the helper understands it: cpu, auto or gpu."""
        device = self._settings()[1]
        return {"cpu": "cpu", "cuda": "gpu"}.get(device, "auto")

    def gpu(self) -> bool:
        """The model runs (or will run) on the helper's GPU."""
        return self._wanted() != "cpu" and bool(self._gpus)

    def _device(self) -> str:
        return "gpu" if self.gpu() else "cpu"

    def devices(self, timeout: float = DEVICES_TIMEOUT) -> list[str]:
        """The helper's GPUs (asked once per helper process; blocks: never on the events thread)."""
        if self._gpus is not None:
            return self._gpus
        helper = self.helper()
        if helper is None or not helper.use(CAPABILITY):
            return []
        generation = self._generation
        try:
            reply = helper.call("whisper.devices", {}, timeout)
        except NativeError as e:
            if e.code not in ("unknown_method", "unavailable", "bad_request"):
                return []                          # try again next time (timeout, restarting)
            reply = {}                             # an older or GPU-less helper: the CPU only
        found = reply.get("devices") if isinstance(reply, dict) else None
        gpus = [_text(d.get("description"))[:128] or "GPU" for d in (found if isinstance(found, list) else [])
                if isinstance(d, dict)][:_MAX_GPUS]
        if generation == self._generation:
            self._gpus = gpus
            if gpus:
                self.log(f"dictation native whisper: GPU {gpus[0]}")
        return gpus

    def helper(self) -> Any | None:
        helper = self._helper()
        if helper is not None and helper is not self._subscribed:
            if self._unsubscribe is not None:
                self._unsubscribe()
            self._unsubscribe = helper.on(NATIVE_STATE_EVENT, self._on_state)
            self._subscribed = helper
        return helper

    def _on_state(self, status: Any) -> None:
        # Runs on the native-events thread: quick, no waiting. A restarted or stopped helper has no model.
        self._generation += 1
        self._loaded = self._failed = self._gpus = None
        self.loaded_device = ""
        try:
            self._on_change()
        except Exception as e:  # noqa: BLE001
            self.log(f"dictation native whisper: state listener failed ({type(e).__name__})")
        if getattr(status, "state", "") == "ready" and self._warm():
            self.prepare()

    def reason(self) -> str | None:
        """Why the native engine cannot run now (None: it can)."""
        helper = self.helper()
        if helper is None or not helper.use(CAPABILITY):
            return "the native helper is off or not ready"
        if (why := self._device_reason()) is not None:
            return why
        model = self.model()
        if model is None:
            return f"no native model for {self._settings()[0]!r}"
        if not ggml_models.present(model, self.root) or not ggml_models.present(ggml_models.VAD, self.root):
            return "the native model is not downloaded yet"
        if self._failed is not None and self._failed == self._key(helper, model):
            return "the native model failed to load"
        return None

    def pending(self) -> bool:
        """A `prepare()` is still finding out which GPU (and so which model) the native engine will use: the
        service waits for it before warming up faster-whisper (no second model in memory for nothing)."""
        with self._fetch_lock:
            preparing = bool(self._fetching)
        return preparing and self._gpus is None and self._wanted() != "cpu"

    def usable(self, resolve: bool = False) -> bool:
        """The native engine can run now. `resolve`: first ask the helper for its GPUs if that is still unknown
        (blocks for that one call, at most RESOLVE_TIMEOUT: never on the events thread or the asyncio loop)."""
        if resolve and self._gpus is None and self._wanted() != "cpu":
            self.devices(RESOLVE_TIMEOUT)
        return self.reason() is None

    def _device_reason(self) -> str | None:
        """Why the device cannot be chosen yet: the GPU is wanted and the helper's GPUs are unknown or none."""
        if self._wanted() != "cpu" and self._gpus is None:
            return "the native engine has not looked for a GPU yet"
        if self._wanted() == "gpu" and not self._gpus:
            return "the native helper has no GPU to use"
        return None

    # ---------------------------------------------------------------- model download and load
    def prepare(self, download: bool = True) -> None:
        """In the background: look for the helper's GPUs (they decide the `auto` model), download what is missing
        (verified), then load it so the first dictation is warm. Nothing while the helper is switched off: it could
        not run the model (switching it on calls this again once the helper is ready)."""
        helper = self.helper()
        if helper is None or helper.mode(CAPABILITY) == "off":
            return
        key = (self._generation, self._settings())
        with self._fetch_lock:
            if key in self._fetching:
                return
            self._fetching.add(key)

        def run() -> None:
            try:
                if self._wanted() != "cpu":
                    self.devices()
                model = self.model()
                if model is None or self._device_reason() is not None:
                    return                         # no download or CPU load for a GPU that is not (yet) known
                for m in (ggml_models.VAD, model):
                    if not ggml_models.present(m, self.root):
                        if not download:
                            return
                        self.log(f"dictation native whisper: downloading {m.file}")
                        self._fetch(m, self.root)
                helper = self.helper()
                if helper is not None and helper.use(CAPABILITY):
                    self.ensure_loaded()
            except NativeError as e:
                self.log(f"dictation native whisper: loading failed ({e.code})")
            except Exception as e:  # noqa: BLE001 - a failed download leaves faster-whisper in charge
                self.log(f"dictation native whisper: download failed ({type(e).__name__}: {e})")
            finally:
                with self._fetch_lock:
                    self._fetching.discard(key)
                try:
                    self._on_change()              # after `pending()` turned false: the plan may start faster-whisper
                except Exception as e:  # noqa: BLE001
                    self.log(f"dictation native whisper: state listener failed ({type(e).__name__})")
        threading.Thread(target=run, name="dictation-native-whisper", daemon=True).start()

    def _params(self, model: ggml_models.GgmlModel) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model_path": str(ggml_models.path_of(model, self.root)),
            "threads": int(self.threads),
            "device": self._device(),
        }
        if ggml_models.present(ggml_models.VAD, self.root):
            params["vad_model_path"] = str(ggml_models.path_of(ggml_models.VAD, self.root))
        return params

    def _key(self, helper: Any, model: ggml_models.GgmlModel) -> tuple:
        return (id(helper), self._generation, tuple(sorted(self._params(model).items())))

    def ensure_loaded(self) -> None:
        helper = self.helper()
        if self._wanted() != "cpu":
            self.devices()
        if (why := self._device_reason()) is not None:
            raise NativeError("unavailable", why)  # never a CPU model in place of the GPU one
        model = self.model()
        if helper is None or model is None or not ggml_models.present(model, self.root):
            raise NativeError("unavailable", "the native model is not available")
        with self._lock:
            key = self._key(helper, model)
            if self._loaded == key:
                return
            if self._failed == key:
                raise NativeError("unavailable", "the native model failed to load")
            try:
                reply = helper.call("whisper.load", self._params(model), LOAD_TIMEOUT)
            except NativeError as e:
                if e.code in ("unavailable", "bad_request"):
                    self._failed = key             # same helper, same files: it would fail again
                raise
            self._loaded = key                     # a state change during the load bumped the generation: reload
            status = reply.get("status") if isinstance(reply, dict) else None
            status = status if isinstance(status, dict) else {}
            gpu = _text(status.get("gpu"))[:128]
            self.loaded_device = f"gpu ({gpu})" if status.get("device") == "gpu" else "cpu"
            self.log(f"dictation native whisper: {model.name} loaded on the {self.loaded_device}")

    # ---------------------------------------------------------------- transcription
    def transcribe(self, samples: np.ndarray, languages: list[str] | None, *, preview: bool = False) -> dict:
        """The helper's transcript ({text, language, confidence, ...}); NativeError when it cannot."""
        samples = np.asarray(samples, dtype=np.float32).reshape(-1)
        if samples.size > MAX_SECONDS * 16_000:
            raise ValueError(TOO_LONG)
        helper = self.helper()
        if helper is None:
            raise NativeError("not_running", "no native helper")
        self.ensure_loaded()
        path = self._tmp() / f"whisper-{secrets.token_hex(8)}.wav"
        params = {"wav": str(path), "languages": [c for c in languages or [] if isinstance(c, str)][:16],
                  "preview": bool(preview)}
        try:
            path.write_bytes(float_wav(samples))
            try:
                result = helper.call("whisper.transcribe", params, call_timeout(samples.size))
            except NativeError as e:
                if e.code == "timeout":
                    self.cancel()                  # don't let it go on computing next to the fallback
                if e.code != "unavailable" or "no Whisper model" not in e.message:
                    raise
                self._loaded = None                # the helper lost its model (restarted): load and try once more
                self.ensure_loaded()
                result = helper.call("whisper.transcribe", params, call_timeout(samples.size))
        finally:
            with contextlib.suppress(OSError):
                os.unlink(path)
        if not isinstance(result, dict):
            raise NativeError("internal", "unreadable transcript")
        return {"text": _text(result.get("text")).strip(), "language": _text(result.get("language"))[:8],
                "confidence": _number(result.get("confidence")), "timings": result.get("timings")}

    def cancel(self) -> None:
        helper = self.helper()
        if helper is not None:
            with contextlib.suppress(NativeError):
                helper.call("whisper.cancel", {}, 2.0)

    def _tmp(self) -> Path:
        if self._tmp_dir is not None:
            path = self._tmp_dir()
        else:
            from ..core.paths import default_home
            path = default_home() / "tmp"
            path.mkdir(parents=True, exist_ok=True)
        if not self._swept:
            self._swept = True
            self._sweep(path)
        return path

    @staticmethod
    def _sweep(path: Path) -> None:
        """Deletes temporary WAVs (dictated audio) a crash left behind."""
        import time
        limit = time.time() - STALE_WAV_SECONDS
        for old in path.glob("whisper-*.wav"):
            with contextlib.suppress(OSError):
                if old.stat().st_mtime < limit:
                    old.unlink()


class NativeTranscriber:
    """The local `contracts.Transcriber` (voice notes from the bot / chat): the native engine when the dictation engine
    choice is `native` and the helper can run it, faster-whisper otherwise and whenever the helper fails."""
    name = WhisperTranscriber.name

    def __init__(self, native: NativeWhisper, fallback: WhisperTranscriber, active: Callable[[], bool],
                 default_languages: Callable[[], list[str]] | None = None, log: Callable[[str], None] | None = None):
        self.native = native
        self.fallback = fallback
        self.active = active
        self.default_languages = default_languages or (lambda: list(DEFAULT_LANGUAGES))
        self.log = log or (lambda _m: None)

    @property
    def worker(self) -> Any:
        return self.fallback.worker

    async def transcribe(self, wav: bytes, languages: list[str] | None = None) -> Transcript:
        import asyncio

        if self.active() and self.native.usable():
            if len(wav) > MAX_BYTES:
                raise RuntimeError(TOO_LONG)
            try:
                reply = await asyncio.to_thread(self._native, wav, languages or self.default_languages())
                return Transcript(reply["text"], reply["language"], reply["confidence"])
            except NativeError as e:
                if e.code not in FALLBACK_CODES:
                    raise RuntimeError(e.message or e.code) from e
                self.log(f"dictation native whisper failed ({e.code}); using faster-whisper")
            except ValueError as e:
                raise RuntimeError(str(e)) from e
        return await self.fallback.transcribe(wav, languages)

    def _native(self, wav: bytes, languages: list[str]) -> dict:
        from .whisper_engine import decode
        return self.native.transcribe(decode(wav), languages)
