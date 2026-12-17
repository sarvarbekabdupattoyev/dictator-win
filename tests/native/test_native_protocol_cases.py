"""The shared protocol vectors (tests/native/protocol_cases.jsonl) are well-formed, and the native helper's version
follows the app's. `cargo test` replays the same vectors against dictator-native.exe (format: tests/native/README.md)."""
from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VECTORS = ROOT / "tests" / "native" / "protocol_cases.jsonl"
SEND_KINDS = {"json", "text", "hex", "pad"}


def _records() -> list[dict]:
    lines = VECTORS.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _cases() -> list[dict]:
    return [r for r in _records() if "name" in r]


def test_there_is_one_hello_shape_and_case_names_are_unique():
    records = _records()
    hellos = [r["hello"] for r in records if "hello" in r]
    assert len(hellos) == 1
    assert hellos[0]["event"] == "hello" and hellos[0]["data"]["protocol"] == 1
    names = [c["name"] for c in _cases()]
    assert len(names) == len(set(names)) and len(names) >= 10
    assert all("hello" in r or "name" in r for r in records)


@pytest.mark.parametrize("case", _cases(), ids=lambda c: c["name"])
def test_each_case_is_well_formed(case):
    assert set(case) <= {"name", "send", "expect", "ends"}
    assert isinstance(case["send"], list) and isinstance(case["expect"], list)
    assert case.get("ends", "eof") in {"eof", "self"}
    for item in case["send"]:
        assert len(item) == 1 and set(item) <= SEND_KINDS, item
        if "hex" in item:
            bytes.fromhex(item["hex"])
        if "pad" in item:
            pad = item["pad"]
            assert len(pad["fill"].encode()) == 1
            assert pad["length"] >= len(pad["prefix"].encode()) + len(pad["suffix"].encode())
    for message in case["expect"]:
        assert ("id" in message and "ok" in message) or "event" in message, message


def test_the_helper_version_is_the_app_version():
    """A version bump changes pyproject.toml, native/Cargo.toml and native/Cargo.lock together (`cargo update -p
    dictator-native` from native/ refreshes the lock); CI builds with --locked and fails on a stale lock."""
    app = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    native = tomllib.loads((ROOT / "native" / "Cargo.toml").read_text(encoding="utf-8"))
    assert native["workspace"]["package"]["version"] == app
    lock = tomllib.loads((ROOT / "native" / "Cargo.lock").read_text(encoding="utf-8"))
    locked = [p["version"] for p in lock["package"] if p["name"] == "dictator-native"]
    assert locked == [app]
