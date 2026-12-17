"""Whisper engines side by side: the native helper (whisper.cpp in dictator-native.exe) and faster-whisper, on the
same clips (Uzbek, Russian, English; 5, 15 and 60 s), on the CPU and on the GPU, cold start and warm
(docs/NATIVE_HELPER.md, "Whisper engine choice"; T09).

  # The clips (made once and committed): FLEURS dev audio and transcripts, see
  # tests/dictation/fixtures/whisper-bench/README.md. <dir> holds en_us/, ru_ru/, uz_uz/, each dev.tsv + the WAVs.
  uv run python scripts/bench_whisper.py clips --fleurs <dir>

  # The benchmark -> docs/benchmarks/whisper-<date>.md; with --store, also the measurement `automatic` reads
  # (<state dir>/dictation-engine-benchmark.json, dictation/engine_bench.py).
  uv run python scripts/bench_whisper.py run --ggml <GGML models dir> --ct2 <faster-whisper models dir>
      [--exe-cpu native/target/release/dictator-native.exe] [--exe-gpu <a gpu-vulkan build>]
      [--settings auto/cpu auto/auto] [--repeat 3] [--store <DICTATOR_HOME>/state]

Each settings pair (`whisper_model`/`whisper_device`, as in the dictation settings) is run the way the app runs it:
the native engine with the model and device NativeWhisper would pick (`auto` = large-v3-turbo on the helper's GPU,
small on the CPU), faster-whisper through the app's own WhisperWorker (large-v3-turbo float16 on CUDA, small int8 on
the CPU; beam 5 on the GPU, 1 on the CPU, for both engines). Every clip is transcribed with the dictation's default
candidate languages (uz, ru, en: restricted detection), so a wrong language counts too. Reported per clip: the first
run after the model was loaded and the median of the warm repeats; the load itself is the cold start. The text
distance is engine_bench.score (word and character error rate against the FLEURS transcript).

Never point --store at the real Dictator home while it runs; the models are read from the folders given (no
download): GGML files as dictation/ggml_models.py pins them, faster-whisper models in the Hugging Face cache layout.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import statistics
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
CLIPS = ROOT / "tests" / "dictation" / "fixtures" / "whisper-bench"
REPORTS = ROOT / "docs" / "benchmarks"
LANGS = {"uz": "uz_uz", "ru": "ru_ru", "en": "en_us"}
LENGTHS = (5, 15, 60)
RATE = 16_000
CANDIDATES = ["uz", "ru", "en"]


# ================================================================================================== the clips
def _load_audio(path: Path) -> np.ndarray:
    """Any audio file -> 16 kHz mono float32 (the app's own decoder)."""
    from dictator.dictation.whisper_engine import decode
    return decode(path.read_bytes())


def _encode_opus(samples: np.ndarray, path: Path, bitrate: int = 24_000) -> None:
    import av
    with av.open(str(path), "w", format="ogg") as out:
        stream = out.add_stream("libopus", rate=RATE, layout="mono")
        stream.bit_rate = bitrate
        frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1).astype(np.float32), format="flt", layout="mono")
        frame.sample_rate = RATE
        for packet in stream.encode(frame):
            out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)


@dataclass
class Utterance:
    sentence: str        # FLEURS sentence id (several speakers may read the same one)
    file: str
    text: str
    samples: np.ndarray

    @property
    def seconds(self) -> float:
        return self.samples.size / RATE


def _utterances(folder: Path) -> list[Utterance]:
    with (folder / "dev.tsv").open(encoding="utf-8", newline="") as f:
        rows = {r[1]: r for r in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE) if len(r) > 2}
    found = []
    for wav in sorted(folder.glob("*.wav")):
        row = rows.get(wav.name)
        if row is not None:
            found.append(Utterance(row[0], wav.name, row[2].strip(), _load_audio(wav)))
    return sorted(found, key=lambda u: (int(u.sentence), u.file))


def _pick(pool: list[Utterance], used: set[str], target: float, low: float, high: float) -> Utterance:
    fitting = [u for u in pool if u.sentence not in used and low <= u.seconds <= high]
    if not fitting:
        raise SystemExit(f"no utterance of {low}-{high} s left")
    best = min(fitting, key=lambda u: (abs(u.seconds - target), int(u.sentence)))
    used.add(best.sentence)
    return best


def make_clips(fleurs: Path, out: Path) -> None:
    """Three clips per language from FLEURS dev: one utterance near 5 s, one near 15 s, and utterances of other
    sentences joined with 0.4 s of silence to about 60 s. Opus (24 kbit/s, 16 kHz mono) + clips.json."""
    out.mkdir(parents=True, exist_ok=True)
    gap = np.zeros(int(0.4 * RATE), np.float32)
    manifest = []
    for lang, code in LANGS.items():
        pool = _utterances(fleurs / code)
        used: set[str] = set()
        picks = {5: [_pick(pool, used, 5.0, 4.0, 6.5)], 15: [_pick(pool, used, 15.0, 12.0, 18.0)]}
        joined: list[Utterance] = []
        total = 0.0
        for u in pool:
            if total >= 57.0:
                break
            if u.sentence in used or total + u.seconds + 0.4 > 63.0:
                continue
            used.add(u.sentence)
            joined.append(u)
            total += u.seconds + 0.4
        picks[60] = joined
        for length, parts in picks.items():
            pieces = []
            for u in parts:
                pieces += [u.samples, gap]
            samples = np.concatenate(pieces[:-1]) if len(parts) > 1 else parts[0].samples
            name = f"{lang}-{length}s.ogg"
            _encode_opus(samples, out / name)
            manifest.append({
                "clip": f"{lang}-{length}s", "file": name, "language": lang,
                "seconds": round(samples.size / RATE, 2),
                "reference": " ".join(u.text for u in parts),
                "sources": [f"FLEURS dev {code} {u.file} (sentence {u.sentence})" for u in parts],
                "sha256": hashlib.sha256((out / name).read_bytes()).hexdigest(),
            })
            print(f"{name}: {samples.size / RATE:.1f} s from {len(parts)} utterance(s)")
    (out / "clips.json").write_text(json.dumps({"clips": manifest}, indent=2, ensure_ascii=False) + "\n",
                                    encoding="utf-8")


@dataclass
class Clip:
    clip: str
    language: str
    reference: str
    samples: np.ndarray


def read_clips(folder: Path = CLIPS) -> list[Clip]:
    manifest = json.loads((folder / "clips.json").read_text(encoding="utf-8"))["clips"]
    clips = []
    for item in manifest:
        data = (folder / item["file"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise SystemExit(f"{item['file']}: SHA-256 differs from clips.json")
        clips.append(Clip(item["clip"], item["language"], item["reference"], _load_audio(folder / item["file"])))
    return clips


# ================================================================================================== the engines
def _float_wav(samples: np.ndarray) -> bytes:
    data = np.ascontiguousarray(samples, dtype="<f4").tobytes()
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE"
            + b"fmt " + struct.pack("<IHHIIHH", 16, 3, 1, RATE, RATE * 4, 4, 32)
            + b"data" + struct.pack("<I", len(data)) + data)


class Helper:
    """dictator-native.exe spoken to directly (one JSON line per request, like dictator.native does)."""

    def __init__(self, exe: Path):
        self.process = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        hello = json.loads(self.process.stdout.readline())
        if hello.get("event") != "hello":
            raise RuntimeError(f"no hello from {exe}")
        self.version = hello["data"]["version"]
        self._next = 0

    def call(self, method: str, params: dict | None = None) -> dict:
        self._next += 1
        self.process.stdin.write(json.dumps({"id": self._next, "method": method, "params": params or {}}) + "\n")
        self.process.stdin.flush()
        while True:
            line = self.process.stdout.readline()
            if not line:
                raise RuntimeError("the helper exited")
            message = json.loads(line)
            if message.get("id") == self._next:
                if not message["ok"]:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message["result"]

    def close(self) -> None:
        try:
            self.process.stdin.close()
            self.process.wait(10)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()


def _timed(fn, *args):
    started = time.perf_counter()
    result = fn(*args)
    return time.perf_counter() - started, result


def _measure(transcribe, clips: list[Clip], repeat: int):
    from dictator.dictation import engine_bench as eb
    results = []
    for clip in clips:
        first, text = _timed(transcribe, clip.samples)
        warm = [_timed(transcribe, clip.samples)[0] for _ in range(repeat)]
        s = eb.score(clip.reference, text, clip.language)
        results.append(eb.ClipResult(clip.clip, clip.language, round(statistics.median(warm), 3), round(first, 3),
                                     s.word_errors, s.words, s.char_errors, s.chars, text))
        print(f"    {clip.clip}: first {first:.2f} s, warm {statistics.median(warm):.2f} s, WER {s.wer:.1f}")
    return results


def run_native(exe: Path, ggml: Path, model_setting: str, device_setting: str, clips: list[Clip], repeat: int,
               info: dict):
    from dictator.dictation import engine_bench as eb
    from dictator.dictation import ggml_models
    started = time.perf_counter()
    helper = Helper(exe)
    try:
        wanted = {"cpu": "cpu", "cuda": "gpu"}.get(device_setting, "auto")
        gpus = helper.call("whisper.devices")["devices"] if wanted != "cpu" else []
        gpu = bool(gpus) and wanted != "cpu"
        if wanted == "gpu" and not gpus:
            raise RuntimeError("the helper has no GPU")
        name = ggml_models.native_model_name(model_setting, gpu=gpu)
        model = ggml_models.MODELS[name]
        params = {"model_path": str(ggml_models.path_of(model, ggml)), "threads": 0,
                  "vad_model_path": str(ggml_models.path_of(ggml_models.VAD, ggml)), "device": "gpu" if gpu else "cpu"}
        status = helper.call("whisper.load", params)["status"]
        load = time.perf_counter() - started
        info.setdefault("whisper.cpp", status["whisper_cpp"])
        info.setdefault("helper", helper.version)
        device = f"gpu ({status['gpu']})" if status["device"] == "gpu" else f"cpu ({status['threads']} threads)"
        print(f"  native {name} on the {device}: loaded in {load:.2f} s (flash attention {status['flash_attn']})")
        tmp = Path(tempfile.mkdtemp(prefix="bench-whisper-"))
        counter = iter(range(1 << 30))

        def transcribe(samples: np.ndarray) -> str:
            path = tmp / f"clip-{next(counter)}.wav"       # written and deleted per call, as NativeWhisper does
            path.write_bytes(_float_wav(samples))
            try:
                return helper.call("whisper.transcribe", {"wav": str(path), "languages": CANDIDATES})["text"]
            finally:
                path.unlink(missing_ok=True)
        results = _measure(transcribe, clips, repeat)
        tmp.rmdir()
        return eb.EngineRun("native", name, device, round(load, 3), results)
    finally:
        helper.close()


def run_faster_whisper(ct2: Path, model_setting: str, device_setting: str, clips: list[Clip], repeat: int,
                       info: dict):
    import ctranslate2
    import faster_whisper

    from dictator.dictation import engine_bench as eb
    from dictator.dictation.whisper_engine import WhisperConfig, WhisperWorker
    info.setdefault("faster-whisper", f"{faster_whisper.__version__} (CTranslate2 {ctranslate2.__version__})")
    config = WhisperConfig(model=model_setting, device=device_setting, download_root=str(ct2), local_files_only=True)
    worker = WhisperWorker(config, log=lambda m: print(f"    [faster-whisper] {m}"))
    started = time.perf_counter()
    worker.start()
    try:
        if not worker.wait_ready(600):
            raise RuntimeError(f"faster-whisper did not load: {worker.status.error}")
        load = time.perf_counter() - started
        st = worker.status
        device = f"{st.device} ({st.compute})"
        print(f"  faster-whisper {st.model} on {device}: loaded in {load:.2f} s")
        results = _measure(lambda samples: worker.transcribe(samples, CANDIDATES, timeout=600).text, clips, repeat)
        return eb.EngineRun("whisper", st.model, device, round(load, 3), results)
    finally:
        worker.stop()


# ================================================================================================== the report
def _table(rows: list[list[str]], header: list[str]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines)


def report(measurements, clips: list[Clip], info: dict, repeat: int, gaps: list[str]) -> str:
    from dictator.dictation import engine_bench as eb
    today = dt.date.today().isoformat()
    out = [f"# Whisper engines on one PC — {today}", "",
           "Native = whisper.cpp in `dictator-native.exe` (T06/T09); faster-whisper = the app's `WhisperWorker`. Made "
           "with `scripts/bench_whisper.py run` on the committed clips (`tests/dictation/fixtures/whisper-bench`, "
           "FLEURS dev, CC BY 4.0). Every clip is transcribed with the dictation's default candidates (uz, ru, en: "
           "restricted language detection). Times are wall-clock through each engine's real interface (the "
           "helper's JSON pipe with a temporary float WAV, the worker process's pipe); *first* = the first run of "
           f"the clip after the model was loaded, *warm* = the median of {repeat} more. WER/CER: "
           "`dictation/engine_bench.score` against the FLEURS transcript (case, punctuation and apostrophe variants "
           "folded; Whisper writes Uzbek mostly in Cyrillic, with Kazakh letters, so Uzbek transcripts are "
           "transliterated to Latin before scoring).", "", "## Machine and versions", ""]
    out += [f"- {k}: {v}" for k, v in info.items()]
    out += ["", "## Clips", "", _table([[c.clip, f"{c.samples.size / RATE:.1f} s", str(len(eb.normalize(c.reference)))]
                                       for c in clips], ["clip", "length", "words"]), ""]
    for m in measurements:
        verdict = "native" if eb.prefers_native(m) else "faster-whisper"
        out += [f"## Settings `whisper_model={m.whisper_model}`, `whisper_device={m.whisper_device}`", ""]
        runs = (m.native, m.whisper)
        out += [_table([[r.engine if r.engine == "native" else "faster-whisper", r.model, r.device,
                         f"{r.load_seconds:.2f} s"] for r in runs], ["engine", "model", "ran on", "load (cold start)"]),
                ""]
        rows = []
        for n, w in zip(m.native.clips, m.whisper.clips, strict=True):
            rows.append([n.clip, f"{n.cold_seconds:.2f} / {n.seconds:.2f}", f"{w.cold_seconds:.2f} / {w.seconds:.2f}",
                         f"{n.score.wer:.1f} / {n.score.cer:.1f}", f"{w.score.wer:.1f} / {w.score.cer:.1f}"])
        out += [_table(rows, ["clip", "native s (first / warm)", "faster-whisper s (first / warm)",
                              "native WER / CER %", "faster-whisper WER / CER %"]), ""]
        langs = sorted(m.native.by_language())
        nl, wl = m.native.by_language(), m.whisper.by_language()
        out += [_table([[lang, f"{nl[lang].wer:.1f}", f"{wl[lang].wer:.1f}", f"{nl[lang].wer - wl[lang].wer:+.1f}"]
                        for lang in langs] + [["all", f"{m.native.total.wer:.1f}", f"{m.whisper.total.wer:.1f}",
                                               f"{m.native.total.wer - m.whisper.total.wer:+.1f}"]],
                       ["language", "native WER %", "faster-whisper WER %", "difference (points)"]), ""]
        out += [f"Warm total: native {m.native.seconds:.2f} s, faster-whisper {m.whisper.seconds:.2f} s; median "
                f"clip: native {eb.speed_ratio(m):.2f}x as fast as faster-whisper. **Rule → `automatic` picks "
                f"{verdict}** (native needs WER not worse by more than {eb.ACCURACY_MARGIN:g} points in every language "
                "and to be faster on the median clip).", ""]
    if gaps:
        out += ["## Not measured", ""] + [f"- {g}" for g in gaps] + [""]
    out += ["## Transcripts", ""]
    for m in measurements:
        for r in (m.native, m.whisper):
            out += [f"<details><summary>{m.whisper_model}/{m.whisper_device} — "
                    f"{'native' if r.engine == 'native' else 'faster-whisper'} {r.model}</summary>", ""]
            out += [f"- **{c.clip}**: {c.text}" for c in r.clips] + ["", "</details>", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("clips", help="make the clips from FLEURS dev")
    c.add_argument("--fleurs", type=Path, required=True)
    c.add_argument("--out", type=Path, default=CLIPS)
    r = sub.add_parser("run", help="run the benchmark")
    r.add_argument("--ggml", type=Path, required=True, help="folder with the pinned GGML files")
    r.add_argument("--ct2", type=Path, required=True, help="faster-whisper models (Hugging Face cache layout)")
    r.add_argument("--exe-cpu", type=Path, default=ROOT / "native/target/release/dictator-native.exe")
    r.add_argument("--exe-gpu", type=Path, help="a GPU build of the helper (cargo feature gpu-vulkan / gpu-cuda)")
    r.add_argument("--settings", nargs="+", default=["auto/cpu", "auto/auto"],
                   help="whisper_model/whisper_device pairs, as in the dictation settings")
    r.add_argument("--repeat", type=int, default=3)
    r.add_argument("--clips", type=Path, default=CLIPS)
    r.add_argument("--only", nargs="*", help="clip names (e.g. uz-5s); default: all")
    r.add_argument("--report", type=Path, help=f"default: {REPORTS.relative_to(ROOT)}/whisper-<date>.md")
    r.add_argument("--store", type=Path, help="a state folder: add the measurements `automatic` reads")
    args = parser.parse_args(argv)

    if args.command == "clips":
        make_clips(args.fleurs, args.out)
        return 0
    if args.store and args.only:
        parser.error("--store needs the whole clip set (a subset would replace a real measurement and never count)")

    from dictator import __version__
    from dictator.dictation import engine_bench as eb
    clips = [c for c in read_clips(args.clips) if not args.only or c.clip in args.only]
    # Only what the engines ran on (the GPU is in each run's table): no list of the PC's display adapters, no ids.
    info = {"CPU": eb._cpu_name(), "app": __version__}
    measurements, gaps = [], []
    for pair in args.settings:
        model_setting, device_setting = pair.split("/")
        exe = args.exe_gpu if device_setting != "cpu" and args.exe_gpu else args.exe_cpu
        print(f"== {pair} (helper {exe})")
        try:
            native = run_native(exe, args.ggml, model_setting, device_setting, clips, args.repeat, info)
            whisper = run_faster_whisper(args.ct2, model_setting, device_setting, clips, args.repeat, info)
        except (RuntimeError, OSError, KeyError) as e:
            gaps.append(f"{pair}: {e}")
            print(f"  skipped: {e}")
            continue
        m = eb.Measurement(model_setting, device_setting, eb.machine_id(), __version__,
                           dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), native, whisper)
        measurements.append(m)
        print(f"  -> automatic picks {'native' if eb.prefers_native(m) else 'faster-whisper'}")
        if args.store:
            eb.store(args.store / eb.RECORD_FILE, m)
    path = args.report or REPORTS / f"whisper-{dt.date.today().isoformat()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report(measurements, clips, info, args.repeat, gaps), encoding="utf-8", newline="\n")
    print(f"report: {path}")
    return 0 if measurements else 1


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    sys.exit(main())
