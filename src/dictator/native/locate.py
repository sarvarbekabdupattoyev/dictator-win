"""Where dictator-native.exe is: never looked up on PATH (a planted exe there would get Dictator's input).

1. `DICTATOR_NATIVE_EXE` (dev only): an absolute path to the file; when set it is the only candidate.
2. `{app}\\bin\\dictator-native.exe`: the installed app (`{app}\\runtime` is the Python environment it runs in).
3. `native\\target\\release\\dictator-native.exe` in a source checkout (the repo this package was loaded from).
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

EXE_NAME = "dictator-native.exe"
ENV_VAR = "DICTATOR_NATIVE_EXE"
_SOURCE_ROOT = Path(__file__).resolve().parents[3]     # src/dictator/native/locate.py -> the checkout's root


@dataclass(frozen=True)
class Located:
    path: Path | None
    how: str            # env | installed | source | "" (not found)
    problem: str = ""   # why nothing was found, for the status line


def find_exe(env: Mapping[str, str] | None = None, prefix: str | None = None,
             source_root: Path | None = None) -> Located:
    env = os.environ if env is None else env
    override = env.get(ENV_VAR, "").strip()
    if override:
        path = Path(override)
        if not path.is_absolute():
            return Located(None, "", f"{ENV_VAR} must be an absolute path")
        if not path.is_file():
            return Located(None, "", f"{ENV_VAR} names no file")
        return Located(path, "env")
    runtime = Path(prefix or sys.prefix)
    if runtime.name.lower() == "runtime":
        installed = runtime.parent / "bin" / EXE_NAME
        if installed.is_file():
            return Located(installed, "installed")
    root = source_root or _SOURCE_ROOT
    built = root / "native" / "target" / "release" / EXE_NAME
    if (root / "native" / "Cargo.toml").is_file() and built.is_file():
        return Located(built, "source")
    return Located(None, "", f"{EXE_NAME} was not found")
