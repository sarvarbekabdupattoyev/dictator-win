"""faster-whisper on the host, in a worker process (study 05 §2.4, §5.4).

The model loads once and stays warm. It runs in its own process so a long transcription never holds this
process's GIL: the low-level keyboard hook lives here and Windows drops LL hooks that answer too slowly.

Languages follow the Whisper-in-VM server: one candidate → forced; several → detect, restricted to the
candidates, then transcribe with the winner (Whisper's own detection confuses Uzbek with Turkish/Russian, so
the restriction matters). `beam_size` 5 on CUDA, 1 on CPU; `vad_filter=True`; `condition_on_previous_text=False`.
"""
from __future__ import annotations

import io
import itertools
import multiprocessing as mp
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from ..contracts import Transcript

MAX_SECONDS = 15 * 60
MAX_BYTES = 25 * 1024 * 1024          # same limit as the Whisper server ("The dictation is too long")
DEFAULT_LANGUAGES = ("uz", "ru", "en")


@dataclass
class WhisperConfig:
    model: str = "auto"               # auto: large-v3-turbo on CUDA, small on CPU
    device: str = "auto"              # auto | cpu | cuda
    download_root: str | None = None
    cpu_threads: int = 0              # 0: min(8, cores)
    local_files_only: bool = False

    def resolved(self, cuda: bool) -> tuple[str, str, str]:
        device = "cuda" if (self.device == "cuda" or (self.device == "auto" and cuda)) else "cpu"
        model = self.model if self.model != "auto" else ("large-v3-turbo" if device == "cuda" else "small")
        compute = "float16" if device == "cuda" else "int8"
        return model, device, compute


# --------------------------------------------------------------------------------------------------------------
# worker process
# --------------------------------------------------------------------------------------------------------------

def add_cuda_dll_directories() -> list[str]:
    """CTranslate2 needs cuBLAS 12 + cuDNN 9 DLLs. Add the bin folders of the `nvidia-cublas-cu12` /
    `nvidia-cudnn-cu12` wheels (when installed) and of a CUDA toolkit (CUDA_PATH) to the DLL search path."""
    import site
    import sys
    found = []
    roots = [Path(p) / "nvidia" for p in [*site.getsitepackages(), site.getusersitepackages()]]
    candidates = [b for r in roots if r.is_dir() for b in r.glob("*/bin")]
    if os.environ.get("CUDA_PATH"):
        candidates.append(Path(os.environ["CUDA_PATH"]) / "bin")
    for path in candidates:
        if path.is_dir() and sys.platform == "win32":
            try:
                os.add_dll_directory(str(path))
                os.environ["PATH"] = str(path) + os.pathsep + os.environ.get("PATH", "")
                found.append(str(path))
            except OSError:
                pass
    return found


def _load_model(config: WhisperConfig, send: Callable[[dict], None]):
    add_cuda_dll_directories()
    try:
        import truststore  # TLS is intercepted on some networks: trust the Windows store
        truststore.inject_into_ssl()
    except ImportError:
        pass
    import ctranslate2
    from faster_whisper import WhisperModel
    cuda = False
    try:
        cuda = ctranslate2.get_cuda_device_count() > 0
    except Exception:  # noqa: BLE001
        cuda = False
    model_name, device, compute = config.resolved(cuda)
    threads = config.cpu_threads or min(8, os.cpu_count() or 4)
    send({"op": "status", "state": "loading", "model": model_name, "device": device})
    attempts = [(device, compute)]
    if device == "cuda":
        attempts.append(("cpu", "int8"))
    last: Exception | None = None
    for dev, comp in attempts:
        try:
            name = model_name if dev == device else (config.model if config.model != "auto" else "small")
            model = WhisperModel(name, device=dev, compute_type=comp, cpu_threads=threads,
                                 download_root=config.download_root, local_files_only=config.local_files_only)
            # A tiny warm-up decodes 0.5 s of silence: CUDA DLL problems (cuDNN/cuBLAS) surface here, not later.
            list(model.transcribe(np.zeros(8000, dtype=np.float32), language="en", beam_size=1)[0])
            send({"op": "status", "state": "ready", "model": name, "device": dev, "compute": comp})
            return model, dev
        except Exception as e:  # noqa: BLE001 - try the CPU next
            last = e
            send({"op": "log", "text": f"whisper {name} on {dev}/{comp} failed: {type(e).__name__}: {e}"})
    raise RuntimeError(f"couldn't load the Whisper model: {last}")


def _choose_language(model, audio: np.ndarray, languages: list[str]) -> str | None:
    if not languages:
        return None
    if len(languages) == 1:
        return languages[0]
    try:
        _lang, _prob, probs = model.detect_language(audio=audio, vad_filter=True)
        scores = dict(probs or [])
        best = max(languages, key=lambda code: scores.get(code, 0.0))
        return best
    except Exception:  # noqa: BLE001 - older faster-whisper: detect inside transcribe
        return None


def decode(data: bytes) -> np.ndarray:
    """Any audio (WAV, OGG/Opus voice notes, MP3, M4A...) to 16 kHz mono float32. PCM WAV is read directly;
    everything else goes through PyAV (faster-whisper's own decode_audio breaks with newer PyAV releases)."""
    import wave

    from .audio_core import read_wav, resample
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        try:
            samples, rate = read_wav(data)
            return resample(samples, rate)
        except (ValueError, EOFError, wave.Error):
            pass                      # e.g. a float or compressed WAV (`wave` reads PCM only): PyAV handles it
    import av
    chunks = []
    with av.open(io.BytesIO(data)) as container:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return (np.concatenate(chunks).astype(np.float32) / 32768.0)


def _transcribe(model, device: str, request: dict) -> dict:
    if request.get("encoded") is not None:
        audio = decode(request["encoded"])
    else:
        audio = np.frombuffer(request["audio"], dtype=np.float32)
    if audio.size == 0:
        return {"text": "", "language": ""}
    if audio.size > MAX_SECONDS * 16000:
        return {"error": "The dictation is too long."}
    languages = [code for code in request.get("languages") or [] if code]
    preview = bool(request.get("preview"))
    language = _choose_language(model, audio, languages)
    beam = 1 if preview or device == "cpu" else 5
    segments, info = model.transcribe(audio, language=language, beam_size=beam, vad_filter=True,
                                      condition_on_previous_text=False, without_timestamps=True)
    detected = language or info.language
    if not language and languages and detected not in languages:
        probs = dict(getattr(info, "all_language_probs", None) or [])
        detected = max(languages, key=lambda code: probs.get(code, 0.0))
        segments, info = model.transcribe(audio, language=detected, beam_size=beam, vad_filter=True,
                                          condition_on_previous_text=False, without_timestamps=True)
    pieces = []
    logprobs = []
    for segment in segments:
        pieces.append(segment.text)
        logprobs.append(segment.avg_logprob)
    text = "".join(pieces).strip()
    confidence = float(np.exp(np.mean(logprobs))) if logprobs else 0.0
    return {"text": text, "language": detected or "", "confidence": confidence}


def _worker_main(conn, config: WhisperConfig) -> None:
    lock = threading.Lock()

    def send(message: dict) -> None:
        with lock:
            conn.send(message)
    try:
        model, device = _load_model(config, send)
    except Exception as e:  # noqa: BLE001
        send({"op": "status", "state": "failed", "error": str(e)})
        return
    while True:
        try:
            request = conn.recv()
        except (EOFError, OSError):
            return
        if request.get("op") == "quit":
            return
        started = time.monotonic()
        try:
            reply = _transcribe(model, device, request)
        except Exception as e:  # noqa: BLE001
            reply = {"error": f"{type(e).__name__}: {e}"}
        reply.update({"op": "result", "id": request.get("id"), "seconds": time.monotonic() - started})
        send(reply)


# --------------------------------------------------------------------------------------------------------------
# parent side
# --------------------------------------------------------------------------------------------------------------

class WhisperUnavailable(RuntimeError):
    pass


@dataclass
class WhisperStatus:
    state: str = "stopped"            # stopped | starting | loading | ready | failed
    model: str = ""
    device: str = ""
    compute: str = ""
    error: str = ""
    listeners: list[Callable[[WhisperStatus], None]] = field(default_factory=list, repr=False)


class WhisperWorker:
    def __init__(self, config: WhisperConfig | None = None, log: Callable[[str], None] | None = None):
        self.config = config or WhisperConfig()
        self.log = log or (lambda _m: None)
        self.status = WhisperStatus()
        self._process: mp.Process | None = None
        self._conn = None
        self._ids = itertools.count(1)
        self._pending: dict[int, Future] = {}
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._ready = threading.Event()
        self._reader: threading.Thread | None = None

    # --- lifecycle ---
    def start(self) -> None:
        with self._lock:
            if self._process is not None and self._process.is_alive():
                return
            ctx = mp.get_context("spawn")
            parent, child = ctx.Pipe()
            self._ready.clear()
            self._set_status(state="starting", error="")
            self._process = ctx.Process(target=_worker_main, args=(child, self.config), name="dictation-whisper",
                                        daemon=True)
            self._process.start()
            child.close()
            self._conn = parent
            self._reader = threading.Thread(target=self._read, name="dictation-whisper-reader", daemon=True)
            self._reader.start()

    def stop(self) -> None:
        with self._lock:
            process, conn = self._process, self._conn
            self._process = self._conn = None
        if conn is not None:
            try:
                with self._send_lock:
                    conn.send({"op": "quit"})
            except OSError:
                pass
        if process is not None:
            process.join(3)
            if process.is_alive():
                process.terminate()
        self._fail_pending("The Whisper worker stopped.")
        self._set_status(state="stopped")

    def restart(self, config: WhisperConfig | None = None) -> None:
        self.stop()
        if config is not None:
            self.config = config
        self.start()

    @property
    def ready(self) -> bool:
        return self.status.state == "ready"

    @property
    def usable(self) -> bool:
        """Ready or still loading (requests queue until the model is loaded)."""
        return self.status.state in ("starting", "loading", "ready")

    def wait_ready(self, timeout: float | None = None) -> bool:
        self._ready.wait(timeout)
        return self.ready

    def on_status(self, fn: Callable[[WhisperStatus], None]) -> None:
        self.status.listeners.append(fn)

    def _set_status(self, **changes: Any) -> None:
        for k, v in changes.items():
            setattr(self.status, k, v)
        for fn in list(self.status.listeners):
            try:
                fn(self.status)
            except Exception as e:  # noqa: BLE001
                self.log(f"dictation whisper status listener failed: {e}")

    def _read(self) -> None:
        conn = self._conn
        while conn is not None:
            try:
                message = conn.recv()
            except (EOFError, OSError):
                break
            op = message.get("op")
            if op == "status":
                state = message.get("state", "")
                self._set_status(state=state, model=message.get("model", self.status.model),
                                 device=message.get("device", self.status.device),
                                 compute=message.get("compute", self.status.compute),
                                 error=message.get("error", ""))
                if state in ("ready", "failed"):
                    self.log(f"dictation whisper {state}: {message.get('model', '')} "
                             f"{message.get('device', '')} {message.get('error', '')}".strip())
                    self._ready.set()
                if state == "failed":
                    self._fail_pending(message.get("error") or "The Whisper speech model isn't available.")
            elif op == "log":
                self.log(f"dictation {message.get('text', '')}")
            elif op == "result":
                with self._lock:
                    future = self._pending.pop(message.get("id"), None)
                if future is not None and not future.done():
                    future.set_result(message)
        if self.status.state not in ("stopped", "failed"):
            self._set_status(state="failed", error="The Whisper worker exited.")
            self._ready.set()
        self._fail_pending("The Whisper worker exited.")

    def _fail_pending(self, reason: str) -> None:
        with self._lock:
            pending, self._pending = self._pending, {}
        for future in pending.values():
            if not future.done():
                future.set_exception(WhisperUnavailable(reason))

    # --- requests ---
    def submit(self, *, audio: np.ndarray | None = None, encoded: bytes | None = None,
               languages: list[str] | None = None, preview: bool = False) -> Future:
        if self.status.state in ("stopped", "failed"):
            self.start()
        future: Future = Future()
        id = next(self._ids)
        request: dict[str, Any] = {"op": "transcribe", "id": id, "languages": list(languages or []),
                                   "preview": preview}
        if encoded is not None:
            if len(encoded) > MAX_BYTES:
                raise WhisperUnavailable("The dictation is too long.")
            request["encoded"] = encoded
        else:
            request["audio"] = np.ascontiguousarray(audio if audio is not None else np.zeros(0), np.float32).tobytes()
        with self._lock:
            self._pending[id] = future
            conn = self._conn
        if conn is None:
            raise WhisperUnavailable("The Whisper worker isn't running.")
        with self._send_lock:
            conn.send(request)
        return future

    def transcribe(self, audio: np.ndarray, languages: list[str] | None = None, *, preview: bool = False,
                   timeout: float | None = None) -> Transcript:
        reply = self.submit(audio=audio, languages=languages, preview=preview).result(timeout)
        if reply.get("error"):
            raise RuntimeError(reply["error"])
        return Transcript(reply.get("text", ""), reply.get("language", ""), reply.get("confidence", 0.0))


class WhisperTranscriber:
    """`contracts.Transcriber` for voice notes from the bot / chat: same engine as dictation."""
    name = "whisper-local"

    def __init__(self, worker: WhisperWorker, default_languages: Callable[[], list[str]] | None = None):
        self.worker = worker
        self.default_languages = default_languages or (lambda: list(DEFAULT_LANGUAGES))

    async def transcribe(self, wav: bytes, languages: list[str] | None = None) -> Transcript:
        import asyncio

        # submit() may start the worker process and blocks on the pipe while a long voice note (megabytes) is
        # written to it: both happen off the event loop
        future = await asyncio.to_thread(self.worker.submit, encoded=wav,
                                         languages=languages or self.default_languages())
        reply = await asyncio.wrap_future(future)
        if reply.get("error"):
            raise RuntimeError(reply["error"])
        return Transcript(reply.get("text", ""), reply.get("language", ""), reply.get("confidence", 0.0))


def default_download_root(cache: Path) -> str:
    root = cache / "whisper"
    root.mkdir(parents=True, exist_ok=True)
    return str(root)
