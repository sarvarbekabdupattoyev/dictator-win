"""The microphone numbers of the Rust helper equal the Python implementation's (T05).

`audio_cases.json` lists synthetic signals and clip scenarios. This test runs them through `dictation/audio_core.py`
and checks the stored `expect` section (the file the Rust test replays); `UPDATE_AUDIO_CASES=1` rewrites it. So the
Python code is the reference, the file is its fingerprint, and `cargo test` proves the Rust port matches the file.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pytest

from dictator.dictation.audio_core import ClipEvent, ClipRecorder, Levels, wav_bytes

CASES = Path(__file__).with_name("audio_cases.json")
MS = 1_000_000


def noise(seconds: float, level: float, seed: int) -> np.ndarray:
    state = seed
    out = np.empty(int(seconds * 16_000), dtype=np.float32)
    mask = (1 << 64) - 1
    for i in range(out.size):
        state = (state * 6364136223846793005 + 1442695040888963407) & mask
        out[i] = ((state >> 40) / float(1 << 24) - 0.5) * 2 * level
    return out


def signal(parts: list) -> np.ndarray:
    out = []
    for part in parts:
        kind = part[0]
        if kind == "tone":
            n = np.arange(part[2])
            out.append((part[1] * np.sin(2 * np.pi * 220.0 * n / 16_000.0)).astype(np.float32))
        elif kind == "zeros":
            out.append(np.zeros(part[1], dtype=np.float32))
        elif kind == "full":
            out.append(np.full(part[1], part[2], dtype=np.float32))
        elif kind == "noise":
            out.append(noise(part[1], part[2], part[3]))
        else:
            raise ValueError(kind)
    return np.concatenate(out) if out else np.zeros(0, dtype=np.float32)


def level_result(parts: list) -> dict:
    x = signal(parts)
    blocks = Levels.blocks(x)
    last = x[-160:]
    return {
        "samples": int(x.size),
        "loudest_dbfs": Levels.loudest_window_dbfs(x),
        "voiced_seconds": Levels.voiced_seconds(x),
        "blocks": len(blocks),
        "first_block": list(blocks[0]),
        "last_block": list(blocks[-1]),
        "meter": [float(np.sqrt(np.mean(last * last))), float(np.max(np.abs(last)))],
        "wav_sha256": hashlib.sha256(wav_bytes(x)).hexdigest(),
    }


def event_result(event: ClipEvent) -> list | None:
    if event.kind == "samples":
        return ["samples", event.id, int(event.samples.size)]
    if event.kind == "failed":
        return ["failed", event.id]
    clip = event.clip
    stats = clip.stats
    return ["finished", event.id, int(clip.start), int(clip.samples.size), int(clip.tail_samples),
            stats.loudest_dbfs, stats.voiced_seconds]


def clip_result(ops: list) -> list:
    recorder = ClipRecorder()
    results: list = []
    for op in ops:
        kind = op[0]
        if kind == "ingest":
            results.append([event_result(e) for e in recorder.ingest(signal(op[1]), op[2] * MS)])
        elif kind == "begin":
            results.append(int(recorder.begin(op[1], op[2] * MS).size))
        elif kind == "finish":
            event = recorder.finish(op[1], op[2] * MS, op[3] * MS, op[4] * MS)
            results.append(event_result(event) if event else None)
        elif kind == "expire":
            results.append([event_result(e) for e in recorder.expire(op[1] * MS)])
        else:
            raise ValueError(kind)
    results.append({"active": recorder.active_ids, "ring": int(recorder.ring.count)})
    return results


def compute(cases: dict) -> dict:
    return {
        "levels": {c["name"]: level_result(c["signal"]) for c in cases["levels"]},
        "clips": {c["name"]: clip_result(c["ops"]) for c in cases["clips"]},
    }


def test_the_stored_expectations_are_what_the_python_implementation_computes():
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    computed = compute(cases)
    if os.environ.get("UPDATE_AUDIO_CASES") == "1":
        cases["expect"] = computed
        CASES.write_text(json.dumps(cases, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    stored = json.loads(CASES.read_text(encoding="utf-8"))["expect"]
    assert stored.keys() == computed.keys(), "run with UPDATE_AUDIO_CASES=1 to write the expectations"
    for group in ("levels", "clips"):
        assert stored[group].keys() == computed[group].keys()
        for name, value in computed[group].items():
            assert _close(stored[group][name], value), f"{group}/{name} drifted from audio_core.py"


def _close(a, b) -> bool:
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_close(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, float) or isinstance(b, float):
        return a == pytest.approx(b, abs=1e-9, rel=1e-9)
    return a == b
