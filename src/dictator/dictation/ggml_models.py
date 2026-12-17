"""GGML Whisper models for the native engine (whisper.cpp in dictator-native.exe; docs/NATIVE_HELPER.md, T06).

Files come from the official whisper.cpp model repository on Hugging Face (`ggerganov/whisper.cpp`) and the Silero
voice-activity model from `ggml-org/whisper-vad`, each pinned by SHA-256 (taken from the repositories' LFS metadata
and checked against a full download). They live next to faster-whisper's models: `<cache>/whisper/ggml/<file>`.
A file is only ever renamed into place after its hash matched, so a present file of the pinned size is trusted.
"""
from __future__ import annotations

import hashlib
import os
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

HF = "https://huggingface.co"


@dataclass(frozen=True)
class GgmlModel:
    name: str
    file: str
    repo: str
    sha256: str
    size: int

    @property
    def url(self) -> str:
        return f"{HF}/{self.repo}/resolve/main/{self.file}"


MODELS: dict[str, GgmlModel] = {m.name: m for m in (
    GgmlModel("tiny", "ggml-tiny.bin", "ggerganov/whisper.cpp",
              "be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21", 77_691_713),
    GgmlModel("small", "ggml-small.bin", "ggerganov/whisper.cpp",
              "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b", 487_601_967),
    GgmlModel("large-v3-turbo", "ggml-large-v3-turbo.bin", "ggerganov/whisper.cpp",
              "1fc70f774d38eb169993ac391eea357ef47c88757ef72ee5943879b7e8e2bc69", 1_624_555_275),
    GgmlModel("large-v3-turbo-q5_0", "ggml-large-v3-turbo-q5_0.bin", "ggerganov/whisper.cpp",
              "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2", 574_041_195),
)}
VAD = GgmlModel("silero-v5.1.2", "ggml-silero-v5.1.2.bin", "ggml-org/whisper-vad",
                "29940d98d42b91fbd05ce489f3ecf7c72f0a42f027e4875919a28fb4c04ea2cf", 885_098)


def native_model_name(setting: str, gpu: bool = False) -> str | None:
    """The GGML model for the dictation setting `whisper_model`, or None when the native engine has no such model
    (faster-whisper then runs it). `auto` follows WhisperConfig.resolved(): small on the CPU, large-v3-turbo on a GPU."""
    if setting == "auto":
        return "large-v3-turbo" if gpu else "small"
    return setting if setting in MODELS else None


def models_root(cache: Path) -> Path:
    return Path(cache) / "whisper" / "ggml"


def path_of(model: GgmlModel, root: Path) -> Path:
    return Path(root) / model.file


def present(model: GgmlModel, root: Path) -> bool:
    path = path_of(model, root)
    try:
        return path.is_file() and path.stat().st_size == model.size
    except OSError:
        return False


def fetch(model: GgmlModel, root: Path, report: Callable[[float], None] | None = None,
          chunks: Callable[[str], object] | None = None) -> Path:
    """Downloads `model` into `root` (once): streamed to a `.part` file, refused unless the SHA-256 is the pinned one,
    then renamed into place. `chunks(url)` yields the body in pieces (tests); default: an httpx stream."""
    path = path_of(model, root)
    if present(model, root):
        return path
    Path(root).mkdir(parents=True, exist_ok=True)
    # A name of its own: Setup's fetch and the app may download the same file at once.
    part = path.with_name(f"{path.name}.{os.getpid()}-{secrets.token_hex(4)}.part")
    digest = hashlib.sha256()
    got = 0
    try:
        with part.open("wb") as f:
            for chunk in (chunks or _http_chunks)(model.url):
                f.write(chunk)
                digest.update(chunk)
                got += len(chunk)
                if got > model.size:
                    raise RuntimeError(f"{model.file}: more data than the pinned size")
                if report is not None:
                    report(got / model.size)
        if digest.hexdigest() != model.sha256 or got != model.size:
            raise RuntimeError(f"{model.file}: SHA-256 mismatch (got {digest.hexdigest()})")
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)
    return path


def _http_chunks(url: str):
    import httpx

    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(30, read=120)) as r:
        r.raise_for_status()
        yield from r.iter_bytes(1 << 20)
