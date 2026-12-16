"""Audio logic without devices (port of DictationLevels, DictationMeter, DictationAudioRing,
DictationClipRecorder, DictationClip from DictationAudio.swift). 16 kHz mono float32.
"""
from __future__ import annotations

import io
import math
import struct
import threading
from dataclasses import dataclass, field

import numpy as np

from .clock import MS, SECOND, saturating

SAMPLE_RATE = 16_000


def samples_for(nanoseconds: int) -> int:
    return round(nanoseconds * SAMPLE_RATE / 1e9)


def nanoseconds_for(samples: int) -> int:
    return round(samples * 1e9 / SAMPLE_RATE)


def _as_array(samples) -> np.ndarray:
    return np.asarray(samples, dtype=np.float32).reshape(-1)


class Levels:
    WINDOW_SAMPLES = 480          # 30 ms
    BLOCK_SAMPLES = 160           # 10 ms
    VOICED_ABOVE_FLOOR = 8.0
    VOICED_MINIMUM_DBFS = -60.0

    @staticmethod
    def dbfs(value: float) -> float:
        return 20 * math.log10(max(value, 1e-6))

    @staticmethod
    def loudest_window_dbfs(samples) -> float:
        x = _as_array(samples).astype(np.float64)
        if x.size == 0:
            return Levels.dbfs(0)
        loudest = 0.0
        w = Levels.WINDOW_SAMPLES
        full = (x.size // w) * w
        if full:
            loudest = float(x[:full].reshape(-1, w).std(axis=1).max())
        if full < x.size:
            loudest = max(loudest, float(x[full:].std()))
        return Levels.dbfs(loudest)

    @staticmethod
    def voiced_seconds(samples) -> float:
        x = _as_array(samples).astype(np.float64)
        w = Levels.WINDOW_SAMPLES
        n = x.size // w
        if n == 0:
            return 0.0
        stds = x[:n * w].reshape(n, w).std(axis=1)
        levels = 20 * np.log10(np.maximum(stds, 1e-6))
        floor = float(np.sort(levels)[n // 5])
        threshold = max(floor + Levels.VOICED_ABOVE_FLOOR, Levels.VOICED_MINIMUM_DBFS)
        voiced = int((levels >= threshold).sum())
        return voiced * w / SAMPLE_RATE

    @staticmethod
    def blocks(samples, size: int = BLOCK_SAMPLES) -> list[tuple[float, float]]:
        x = _as_array(samples)
        out = []
        for start in range(0, x.size, size):
            block = x[start:start + size]
            out.append((float(np.sqrt(np.mean(block * block))), float(np.max(np.abs(block)))))
        return out


@dataclass(frozen=True)
class MeterReading:
    rms: float
    peak: float
    at: int

    @property
    def rms_dbfs(self) -> float:
        return Levels.dbfs(self.rms)

    @property
    def peak_dbfs(self) -> float:
        return Levels.dbfs(self.peak)


class Meter:
    FRESHNESS = 250 * MS

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._reading: MeterReading | None = None

    def publish(self, reading: MeterReading) -> None:
        with self._lock:
            self._reading = reading

    def reading(self, now: int) -> MeterReading | None:
        with self._lock:
            r = self._reading
        if r is None or saturating(now, r.at) > self.FRESHNESS:
            return None
        return r

    def ingest(self, samples, ending_at: int) -> None:
        x = _as_array(samples)
        if x.size == 0:
            return
        block = x[-Levels.BLOCK_SAMPLES:]
        self.publish(MeterReading(float(np.sqrt(np.mean(block * block))), float(np.max(np.abs(block))), ending_at))


class AudioRing:
    DEFAULT_CAPACITY = 10 * SAMPLE_RATE
    MAXIMUM_GAP = 2 * SECOND

    def __init__(self, capacity: int = DEFAULT_CAPACITY):
        self.capacity = capacity
        self._storage = np.zeros(capacity, dtype=np.float32)
        self._head = 0
        self.count = 0
        self.end_time: int | None = None
        self.last_gap = 0

    @property
    def start_time(self) -> int | None:
        return None if self.end_time is None else saturating(self.end_time, nanoseconds_for(self.count))

    def reset(self) -> None:
        self._head = 0
        self.count = 0
        self.end_time = None

    def append(self, samples, start: int) -> bool:
        x = _as_array(samples)
        gapless = True
        self.last_gap = 0
        if self.end_time is not None:
            end = self.end_time
            if start > end:
                gap = start - end
                self.last_gap = gap
                if gap > self.MAXIMUM_GAP:
                    self.reset()
                    gapless = False
                else:
                    self._write(np.zeros(samples_for(gap), dtype=np.float32))
            else:
                overlap = min(samples_for(end - start), x.size)
                self._write(x[overlap:])
                self.end_time = max(end, start + nanoseconds_for(x.size))
                return True
        self._write(x)
        self.end_time = start + nanoseconds_for(x.size)
        return gapless

    def _write(self, x: np.ndarray) -> None:
        if x.size == 0:
            return
        if x.size > self.capacity:
            x = x[-self.capacity:]
        n = x.size
        cap = self.capacity
        tail = (self._head + self.count) % cap
        first = min(n, cap - tail)
        self._storage[tail:tail + first] = x[:first]
        if first < n:
            self._storage[:n - first] = x[first:]
        overflow = max(0, self.count + n - cap)
        self.count = min(cap, self.count + n)
        self._head = (self._head + overflow) % cap

    def samples(self, from_time: int) -> tuple[int, np.ndarray]:
        start = self.start_time
        if start is None:
            return from_time, np.zeros(0, dtype=np.float32)
        skip = min(samples_for(from_time - start), self.count) if from_time > start else 0
        idx = (self._head + np.arange(skip, self.count)) % self.capacity
        return start + nanoseconds_for(skip), self._storage[idx].copy()


@dataclass
class ClipStats:
    samples: int
    loudest_dbfs: float
    voiced_seconds: float | None = None

    @property
    def duration(self) -> int:
        return nanoseconds_for(self.samples)


@dataclass
class Clip:
    id: int
    start: int
    samples: np.ndarray
    tail_samples: int

    @property
    def released(self) -> np.ndarray:
        return self.samples[:max(self.samples.size - self.tail_samples, 0)]

    @property
    def stats(self) -> ClipStats:
        released = self.released
        loudest = -120.0 if released.size == 0 else Levels.loudest_window_dbfs(released)
        return ClipStats(self.samples.size, loudest, Levels.voiced_seconds(released))


def wav_bytes(samples, sample_rate: int = SAMPLE_RATE) -> bytes:
    """16-bit PCM mono WAV with a 44-byte header (DictationClip.wav)."""
    x = np.clip(_as_array(samples), -1, 1)
    pcm = np.round(x * 32767).astype("<i2").tobytes()
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE" + b"fmt " + struct.pack(
        "<IHHIIHH", 16, 1, 1, sample_rate, sample_rate * 2, 2, 16) + b"data" + struct.pack("<I", len(pcm))
    return header + pcm


def read_wav(data: bytes) -> tuple[np.ndarray, int]:
    """Decode a PCM WAV (16-bit int or 32-bit float, any channels) to mono float32 and its rate."""
    import wave
    with wave.open(io.BytesIO(data)) as w:
        rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width == 2:
        x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    elif width == 4:
        x = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648
    elif width == 1:
        x = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
    else:
        raise ValueError(f"unsupported WAV sample width {width}")
    if channels > 1:
        x = x.reshape(-1, channels).mean(axis=1)
    return x, rate


def resample(x: np.ndarray, rate: int, target: int = SAMPLE_RATE) -> np.ndarray:
    """Polyphase resampling to 16 kHz (soxr when installed, else a windowed-sinc FIR via numpy)."""
    x = _as_array(x)
    if rate == target or x.size == 0:
        return x
    try:
        import soxr
        return soxr.resample(x, rate, target).astype(np.float32)
    except ImportError:
        pass
    g = math.gcd(rate, target)
    up, down = target // g, rate // g
    cutoff = 0.5 / max(up, down)
    taps = 64 * max(up, down) + 1
    n = np.arange(taps) - (taps - 1) / 2
    h = (2 * cutoff * np.sinc(2 * cutoff * n) * np.kaiser(taps, 8.0) * up).astype(np.float32)
    if up == 1:
        y = np.convolve(x, h, mode="same")
        return y[::down].astype(np.float32)
    padded = np.zeros(x.size * up, dtype=np.float32)
    padded[::up] = x
    y = np.convolve(padded, h, mode="same")
    return y[::down].astype(np.float32)


class StreamResampler:
    """Block-wise resampler for the capture callback: soxr's streaming resampler (keeps filter state between
    blocks); without soxr, linear interpolation that carries the last sample across blocks."""

    def __init__(self, rate: int, target: int = SAMPLE_RATE):
        self.rate, self.target = rate, target
        self._soxr = None
        self._last: float | None = None
        self._phase = 0.0
        if rate != target:
            try:
                import soxr
                self._soxr = soxr.ResampleStream(rate, target, 1, dtype="float32", quality="HQ")
            except ImportError:
                self._soxr = None

    def process(self, x) -> np.ndarray:
        x = _as_array(x)
        if self.rate == self.target or x.size == 0:
            return x
        if self._soxr is not None:
            return np.asarray(self._soxr.resample_chunk(x), dtype=np.float32).reshape(-1)
        data = x if self._last is None else np.concatenate([[self._last], x]).astype(np.float32)
        step = self.rate / self.target
        positions = np.arange(self._phase, data.size - 1, step)
        out = np.interp(positions, np.arange(data.size), data).astype(np.float32)
        self._phase = (positions[-1] + step - (data.size - 1)) if positions.size else self._phase - (data.size - 1)
        self._last = float(data[-1])
        return out


@dataclass
class ClipEvent:
    kind: str                     # samples | finished | failed
    id: int
    samples: np.ndarray | None = None
    clip: Clip | None = None


@dataclass
class _Active:
    start: int
    samples: list[np.ndarray] = field(default_factory=list)
    count: int = 0
    through: int | None = None
    deadline: int | None = None
    released_at: int | None = None

    def array(self) -> np.ndarray:
        if not self.samples:
            return np.zeros(0, dtype=np.float32)
        if len(self.samples) > 1:
            self.samples = [np.concatenate(self.samples)]
        return self.samples[0]


class ClipRecorder:
    TAIL_GAP = 250 * MS

    def __init__(self, ring: AudioRing | None = None):
        self.ring = ring or AudioRing()
        self._active: dict[int, _Active] = {}

    @property
    def active_ids(self) -> list[int]:
        return sorted(self._active)

    def reset(self) -> None:
        self.ring.reset()

    def begin(self, id: int, from_time: int) -> np.ndarray:
        start, samples = self.ring.samples(from_time)
        self._active[id] = _Active(start=start, samples=[samples] if samples.size else [], count=samples.size)
        return samples

    def cancel(self, id: int) -> None:
        self._active.pop(id, None)

    def samples(self, id: int, last: int | None = None) -> np.ndarray:
        """The clip's samples so far (only the newest `last` of them when given: a live preview needs the end)."""
        a = self._active.get(id)
        x = a.array() if a else np.zeros(0, dtype=np.float32)
        return x if last is None else x[-last:]

    def finish(self, id: int, released_at: int, through: int, deadline: int) -> ClipEvent | None:
        a = self._active.get(id)
        if a is None:
            return None
        a.released_at, a.through, a.deadline = released_at, through, deadline
        return self._complete(id, now=self.ring.end_time or 0)

    def ingest(self, samples, start: int) -> list[ClipEvent]:
        x = _as_array(samples)
        end = self.ring.end_time
        gapless = self.ring.append(x, start)
        gap = self.ring.last_gap
        events: list[ClipEvent] = []
        for id in sorted(self._active):
            a = self._active.get(id)
            if a is None:
                continue
            if not gapless:
                event = self._complete(id, now=start, force=True) if a.through is not None else None
                if event:
                    events.append(event)
                else:
                    self._active.pop(id, None)
                    events.append(ClipEvent("failed", id))
                continue
            if a.through is not None and gap > self.TAIL_GAP:
                event = self._complete(id, now=start, force=True)
                if event:
                    events.append(event)
                    continue
            if a.count == 0 and end is None:
                a.start = start
            fresh = x
            if end is not None and start > end:
                fresh = np.concatenate([np.zeros(samples_for(start - end), dtype=np.float32), x])
            elif end is not None and start < end:
                fresh = x[min(samples_for(end - start), x.size):]
            if fresh.size:
                a.samples.append(fresh)
                a.count += fresh.size
                events.append(ClipEvent("samples", id, samples=fresh))
            event = self._complete(id, now=self.ring.end_time or start)
            if event:
                events.append(event)
        return events

    def expire(self, now: int) -> list[ClipEvent]:
        out = []
        for id in sorted(self._active):
            event = self._complete(id, now=now, expired=True)
            if event:
                out.append(event)
        return out

    def _complete(self, id: int, now: int, expired: bool = False, force: bool = False) -> ClipEvent | None:
        a = self._active.get(id)
        if a is None or a.through is None or a.deadline is None:
            return None
        recorded_through = a.start + nanoseconds_for(a.count)
        if not (force or recorded_through >= a.through or (expired and now >= a.deadline)):
            return None
        self._active.pop(id, None)
        data = a.array()
        keep = min(samples_for(saturating(a.through, a.start)), data.size)
        samples = data[:keep]
        released = min(samples_for(saturating(a.released_at if a.released_at is not None else a.through, a.start)),
                       samples.size)
        return ClipEvent("finished", id, clip=Clip(id, a.start, samples, samples.size - released))
