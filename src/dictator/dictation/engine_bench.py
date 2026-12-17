"""What the `automatic` engine choice picks on this PC (T09): a stored benchmark of the native engine (whisper.cpp in
dictator-native.exe) against faster-whisper, and the rule that reads it.

The rule (docs/NATIVE_HELPER.md, "Whisper engine choice"): `automatic` prefers `native` only when a stored measurement
for this machine, this app version and the current `whisper_model` / `whisper_device` settings shows it

* measured on the whole committed clip set (`CLIPS`: Uzbek, Russian, English; 5, 15 and 60 s) by both engines,
* at least as accurate in every language: its word error rate is not worse than faster-whisper's by more than
  `ACCURACY_MARGIN` (2 percentage points), and
* faster: on the median clip, its warm time is shorter than faster-whisper's (the median of the per-clip ratios, so
  every length counts alike and one slow 60-second outlier does not decide).

The rule errs towards faster-whisper, the engine every user has today: where Whisper is poor in both engines (Uzbek),
a few points of noise are enough to keep it.

No measurement, an unreadable or older-format file, another machine, another app version or other settings: no
preference, and `automatic` stays with faster-whisper as before. A measurement is made by `scripts/bench_whisper.py
--store <state dir>` (same clips, both engines) and kept in `state/dictation-engine-benchmark.json`; the dictation
service reads it at start and whenever the settings change. Nothing here runs a model: the measuring is the script's.

The text distance is the word error rate after a light normalisation (case, punctuation, apostrophe variants,
Unicode forms) on the same reference texts for both engines, so systematic differences such as number formatting
count against both. Whisper mostly writes Uzbek in Cyrillic (often with Kazakh letters) while the references are
Latin, so for Uzbek the transcript is transliterated to the Latin alphabet before scoring (`uzbek_latin`).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import statistics
import sys
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ACCURACY_MARGIN = 2.0            # word error rate, percentage points
LANGUAGES = ("uz", "ru", "en")
LENGTHS = (5, 15, 60)
CLIPS = frozenset(f"{lang}-{n}s" for lang in LANGUAGES for n in LENGTHS)   # tests/dictation/fixtures/whisper-bench
RECORD_FILE = "dictation-engine-benchmark.json"
FORMAT = 1
MAX_RECORDS = 16                 # one per settings pair is plenty; a file that grows beyond it is cut
MAX_FILE_BYTES = 1 << 20

# Apostrophe-like characters Uzbek is written with (o', g', ʼ for the glottal stop) and quotes around words.
_APOSTROPHES = "'‘’ʻʼʹ`´′"
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")


# ---------------------------------------------------------------------------------------------------- text distance
# Uzbek Cyrillic -> Latin (the 1995 alphabet), plus the Kazakh/Tatar letters Whisper mixes in, folded to the nearest
# Uzbek sound. "е" is "ye" at the start of a word and after a vowel, "e" elsewhere.
_UZ_LATIN = {
    "а": "a", "б": "b", "в": "v", "г": "g", "ғ": "g'", "д": "d", "ё": "yo", "ж": "j", "з": "z", "и": "i",
    "й": "y", "к": "k", "қ": "q", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
    "у": "u", "ў": "o'", "ф": "f", "х": "x", "ҳ": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "'",
    "ь": "", "э": "e", "ю": "yu", "я": "ya", "ы": "i", "і": "i", "ү": "u", "ұ": "u", "ө": "o'", "ә": "a",
    "ң": "ng", "һ": "h",
}
_VOWELS = set("аеёиоуўэюяыіүұөә")


def uzbek_latin(text: str) -> str:
    out = []
    previous = ""
    for ch in (text or "").lower():
        if ch == "е":
            out.append("ye" if not previous.isalpha() or previous in _VOWELS else "e")
        else:
            out.append(_UZ_LATIN.get(ch, ch))
        previous = ch
    return "".join(out)


def normalize(text: str) -> list[str]:
    """Words for scoring: NFKC, lower case, every apostrophe variant as `'` (kept inside a word, dropped at its
    edges), everything that is not a letter or digit is a separator."""
    text = unicodedata.normalize("NFKC", text or "").casefold()
    text = text.translate({ord(c): "'" for c in _APOSTROPHES})
    return _WORD.findall(text)


def edit_distance(a: Sequence[Any], b: Sequence[Any]) -> int:
    """Levenshtein distance (substitutions, insertions, deletions all cost 1)."""
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


@dataclass(frozen=True)
class Score:
    word_errors: int = 0
    words: int = 0
    char_errors: int = 0
    chars: int = 0

    @property
    def wer(self) -> float:
        """Word error rate in percent (can exceed 100 when the hypothesis is much longer)."""
        return 100.0 * self.word_errors / self.words if self.words else 0.0

    @property
    def cer(self) -> float:
        return 100.0 * self.char_errors / self.chars if self.chars else 0.0

    def __add__(self, other: Score) -> Score:
        return Score(self.word_errors + other.word_errors, self.words + other.words,
                     self.char_errors + other.char_errors, self.chars + other.chars)


def score(reference: str, hypothesis: str, language: str = "") -> Score:
    if language == "uz":
        reference, hypothesis = uzbek_latin(reference), uzbek_latin(hypothesis)
    ref, hyp = normalize(reference), normalize(hypothesis)
    ref_chars, hyp_chars = " ".join(ref), " ".join(hyp)
    return Score(edit_distance(ref, hyp), len(ref), edit_distance(ref_chars, hyp_chars), len(ref_chars))


# ---------------------------------------------------------------------------------------------------- measurements
@dataclass
class ClipResult:
    clip: str                    # e.g. "uz-15s"
    language: str
    seconds: float               # warm: the median of the repeated transcriptions
    cold_seconds: float          # the first transcription after the model was loaded
    word_errors: int
    words: int
    char_errors: int
    chars: int
    text: str = ""

    @property
    def score(self) -> Score:
        return Score(self.word_errors, self.words, self.char_errors, self.chars)


@dataclass
class EngineRun:
    engine: str                  # "native" | "whisper" (faster-whisper)
    model: str                   # the model that ran, e.g. "large-v3-turbo"
    device: str                  # what it ran on, e.g. "gpu (NVIDIA ...)", "cuda", "cpu"
    load_seconds: float
    clips: list[ClipResult] = field(default_factory=list)

    @property
    def seconds(self) -> float:
        return sum(c.seconds for c in self.clips)

    def by_language(self) -> dict[str, Score]:
        out: dict[str, Score] = {}
        for c in self.clips:
            out[c.language] = out.get(c.language, Score()) + c.score
        return out

    @property
    def total(self) -> Score:
        return sum((c.score for c in self.clips), Score())


@dataclass
class Measurement:
    whisper_model: str           # the dictation settings this measurement is for
    whisper_device: str
    machine: str                 # machine_id()
    version: str                 # the app version (helper, whisper.cpp and faster-whisper ship with it)
    created: str                 # ISO 8601 UTC
    native: EngineRun
    whisper: EngineRun

    def key(self) -> tuple[str, str, str, str]:
        return self.whisper_model, self.whisper_device, self.machine, self.version

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_json(data: Any) -> Measurement | None:
        """Lenient: anything malformed is None (and then ignored), never an exception."""
        try:
            runs = [_run(data[name]) for name in ("native", "whisper")]
            texts = [data[k] for k in ("whisper_model", "whisper_device", "machine", "version", "created")]
            if any(r is None for r in runs) or not all(isinstance(t, str) and len(t) <= 256 for t in texts):
                return None
            return Measurement(*texts, native=runs[0], whisper=runs[1])
        except (KeyError, TypeError, ValueError):
            return None


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value < 0:
        raise ValueError("not a measurement")
    return float(value)


def _count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("not a count")
    return value


def _run(data: Any) -> EngineRun | None:
    if not isinstance(data, dict) or not isinstance(data.get("clips"), list) or not data["clips"]:
        return None
    clips = []
    for c in data["clips"][:64]:
        clips.append(ClipResult(str(c["clip"])[:32], str(c["language"])[:8], _number(c["seconds"]),
                                _number(c["cold_seconds"]), _count(c["word_errors"]), _count(c["words"]),
                                _count(c["char_errors"]), _count(c["chars"]), str(c.get("text", ""))[:20_000]))
    return EngineRun(str(data["engine"])[:16], str(data["model"])[:64], str(data["device"])[:128],
                     _number(data["load_seconds"]), clips)


def speed_ratio(m: Measurement) -> float:
    """The median over clips of faster-whisper's warm time divided by native's (> 1: native is faster)."""
    native = {c.clip: c.seconds for c in m.native.clips}
    ratios = [c.seconds / native[c.clip] for c in m.whisper.clips if native.get(c.clip, 0) > 0]
    return statistics.median(ratios) if ratios else 0.0


def prefers_native(m: Measurement, margin: float = ACCURACY_MARGIN) -> bool:
    """The rule: both engines measured on the whole clip set, native at least as accurate in every language (WER
    not worse by more than `margin` points) and faster on the median clip."""
    for run in (m.native, m.whisper):
        names = [c.clip for c in run.clips]
        if len(names) != len(CLIPS) or set(names) != CLIPS:
            return False
        if any(c.language != c.clip.split("-")[0] or c.words == 0 for c in run.clips):
            return False
    native, whisper = m.native.by_language(), m.whisper.by_language()
    accurate = all(native[lang].wer <= whisper[lang].wer + margin for lang in LANGUAGES)
    return accurate and speed_ratio(m) > 1.0


# ---------------------------------------------------------------------------------------------------- the stored file
def load(path: Path) -> list[Measurement]:
    """The stored measurements; [] for a missing, oversized or unreadable file."""
    try:
        path = Path(path)
        if path.stat().st_size > MAX_FILE_BYTES:
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("measurements"), list):
        return []
    found = (Measurement.from_json(item) for item in data["measurements"][:MAX_RECORDS])
    return [m for m in found if m is not None]


def store(path: Path, measurement: Measurement) -> None:
    """Adds `measurement`, replacing an older one with the same settings, machine and version (atomic write)."""
    kept = [m for m in load(path) if m.key() != measurement.key()]
    kept = [*kept, measurement][-MAX_RECORDS:]
    data = {"format": FORMAT, "measurements": [m.to_json() for m in kept]}
    payload = json.dumps(data, indent=2, ensure_ascii=False).encode()
    try:
        from dictator.core.jsonstore import atomic_write_bytes
    except ImportError:  # pragma: no cover - the core package is always there in the app
        Path(path).write_bytes(payload)
        return
    atomic_write_bytes(Path(path), payload)


def preference(measurements: Iterable[Measurement], *, whisper_model: str, whisper_device: str, machine: str,
               version: str) -> Measurement | None:
    """The measurement for these settings on this machine and version, if there is one."""
    wanted = (whisper_model, whisper_device, machine, version)
    matching = [m for m in measurements if m.key() == wanted]
    return matching[-1] if matching else None


def native_preferred(measurements: Iterable[Measurement], **key: str) -> bool:
    found = preference(measurements, **key)
    return found is not None and prefers_native(found)


# ---------------------------------------------------------------------------------------------------- this machine
def machine_id() -> str:
    """A short, stable id of this PC's processor and display adapters (a new GPU or CPU makes old measurements stale).
    Only hardware model names go in, hashed; nothing that identifies the person."""
    parts = [_cpu_name(), *sorted(_gpu_names())]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def _cpu_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    import platform
    return platform.processor() or platform.machine()


_DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"


def _gpu_names() -> list[str]:
    if sys.platform != "win32":
        return []
    import winreg
    names = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _DISPLAY_CLASS) as cls:
            for i in range(64):
                try:
                    sub = winreg.EnumKey(cls, i)
                except OSError:
                    break
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(cls, sub) as k:
                        names.append(str(winreg.QueryValueEx(k, "DriverDesc")[0]).strip())
                except OSError:
                    continue
    except OSError:
        return []
    return [n for n in names if n]
