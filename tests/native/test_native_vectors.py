"""Replays the shared protocol vectors (protocol_cases.jsonl, format in README.md) against the fake helper the
supervisor tests use, and against the real dictator-native.exe when it is built (`cargo build --release` in
native/). The fake passing them is what makes the supervisor tests worth something: it speaks the same protocol."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VECTORS = ROOT / "tests" / "native" / "protocol_cases.jsonl"
FAKE = Path(__file__).with_name("fake_helper.py")
REAL = ROOT / "native" / "target" / "release" / "dictator-native.exe"
EXIT_WITHIN = 1.0
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _load() -> tuple[dict, list[dict]]:
    records = [json.loads(line) for line in VECTORS.read_text(encoding="utf-8").splitlines() if line.strip()]
    hello = next(r["hello"] for r in records if "hello" in r)
    return hello, [r for r in records if "name" in r]


HELLO, CASES = _load()


def bytes_of(item: dict) -> bytes:
    if "json" in item:
        return json.dumps(item["json"], separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"
    if "text" in item:
        return item["text"].encode("utf-8") + b"\n"
    if "hex" in item:
        return bytes.fromhex(item["hex"])
    pad = item["pad"]
    prefix, suffix, fill = (pad[k].encode("utf-8") for k in ("prefix", "suffix", "fill"))
    return prefix + fill * (pad["length"] - len(prefix) - len(suffix)) + suffix + b"\n"


def matches(expected, actual, path: str = "$") -> str:
    """'' when `actual` matches `expected` (README rules), else where it first differs."""
    fail = f"at {path}: expected {expected!r}, got {actual!r}"
    if expected == "$any":
        return ""
    if expected == "$string":
        return "" if isinstance(actual, str) else fail
    if expected == "$int":
        return "" if isinstance(actual, int) and not isinstance(actual, bool) and actual >= 0 else fail
    if expected == "$array":
        return "" if isinstance(actual, list) else fail
    if expected == "$object":
        return "" if isinstance(actual, dict) else fail
    if isinstance(expected, dict):
        if not isinstance(actual, dict) or set(expected) != set(actual):
            return fail
        return next((m for k in expected if (m := matches(expected[k], actual[k], f"{path}.{k}"))), "")
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(expected) != len(actual):
            return fail
        return next((m for i, (e, a) in enumerate(zip(expected, actual, strict=True))
                     if (m := matches(e, a, f"{path}[{i}]"))), "")
    if type(expected) is not type(actual) or expected != actual:
        return fail
    return ""


def run_case(argv: list[str], case: dict) -> None:
    env = {**os.environ, "DICTATOR_NATIVE_LOG": "warn"}
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=NO_WINDOW, env=env)
    lines: queue.Queue = queue.Queue()

    def read_out() -> None:
        for raw in proc.stdout:
            lines.put(raw)
        lines.put(None)

    threading.Thread(target=read_out, daemon=True).start()
    threading.Thread(target=proc.stderr.read, daemon=True).start()
    try:
        first = lines.get(timeout=15)
        assert first is not None, "no hello"
        assert not (m := matches(HELLO, json.loads(first))), f"hello: {m}"
        for item in case["send"]:
            try:
                proc.stdin.write(bytes_of(item))
                proc.stdin.flush()
            except OSError:
                break                       # gone already (after sys.shutdown)
        ends_self = case.get("ends", "eof") == "self"
        if not ends_self:
            try:
                proc.stdin.close()
            except OSError:
                pass
        start = time.monotonic()
        try:
            code = proc.wait(EXIT_WITHIN)
        except subprocess.TimeoutExpired:
            pytest.fail(f"still running {EXIT_WITHIN} s after the input ended")
        assert code == 0, f"exit code {code} after {time.monotonic() - start:.2f} s"
        out = []
        while (raw := lines.get(timeout=5)) is not None:
            out.append(json.loads(raw))
        assert len(out) == len(case["expect"]), f"expected {case['expect']}, got {out}"
        for i, (e, a) in enumerate(zip(case["expect"], out, strict=True)):
            assert not (m := matches(e, a, f"line {i + 1}")), m
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for f in (proc.stdin, proc.stdout, proc.stderr):
            try:
                f.close()
            except OSError:
                pass


def test_matcher_rules():
    assert matches({"a": "$int", "b": ["$string"]}, {"a": 3, "b": ["x"]}) == ""
    assert matches({"a": 1}, {"a": 1, "b": 2})
    assert matches("$int", -1) and matches("$int", True) and matches(1, True) and matches([1], [1, 2])


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_fake_helper_speaks_the_shared_vectors(case):
    run_case([sys.executable, str(FAKE)], case)


@pytest.mark.skipif(not REAL.is_file(), reason="dictator-native.exe is not built (cargo build --release in native/)")
@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_real_helper_speaks_the_shared_vectors(case):
    run_case([str(REAL)], case)
