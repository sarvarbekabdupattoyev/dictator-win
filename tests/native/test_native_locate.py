"""dictator.native.locate: the helper executable is found in fixed places only, never on PATH."""
from __future__ import annotations

from pathlib import Path

from dictator.native.locate import EXE_NAME, find_exe


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ")
    return path


def test_env_override_wins_and_must_be_absolute(tmp_path):
    exe = _touch(tmp_path / "dev" / EXE_NAME)
    found = find_exe({"DICTATOR_NATIVE_EXE": str(exe)}, prefix=str(tmp_path / "x"), source_root=tmp_path / "none")
    assert found.path == exe and found.how == "env"
    rel = find_exe({"DICTATOR_NATIVE_EXE": "dictator-native.exe"}, prefix=str(tmp_path), source_root=tmp_path)
    assert rel.path is None and "absolute" in rel.problem
    missing = find_exe({"DICTATOR_NATIVE_EXE": str(tmp_path / "nope.exe")}, prefix=str(tmp_path),
                       source_root=tmp_path)
    assert missing.path is None and missing.problem


def test_installed_app_bin_next_to_runtime(tmp_path):
    app = tmp_path / "Dictator"
    exe = _touch(app / "bin" / EXE_NAME)
    found = find_exe({}, prefix=str(app / "runtime"), source_root=tmp_path / "none")
    assert found.path == exe and found.how == "installed"
    # a bin folder beside some other environment is not the installed layout
    other = find_exe({}, prefix=str(app / "venv"), source_root=tmp_path / "none")
    assert other.path is None


def test_source_checkout_build(tmp_path):
    root = tmp_path / "repo"
    _touch(root / "native" / "Cargo.toml")
    assert find_exe({}, prefix=str(tmp_path / ".venv"), source_root=root).path is None   # not built yet
    exe = _touch(root / "native" / "target" / "release" / EXE_NAME)
    found = find_exe({}, prefix=str(tmp_path / ".venv"), source_root=root)
    assert found.path == exe and found.how == "source"


def test_path_is_never_searched(tmp_path, monkeypatch):
    _touch(tmp_path / "onpath" / EXE_NAME)
    monkeypatch.setenv("PATH", str(tmp_path / "onpath"))
    found = find_exe({"PATH": str(tmp_path / "onpath")}, prefix=str(tmp_path / ".venv"), source_root=tmp_path / "x")
    assert found.path is None and EXE_NAME in found.problem
