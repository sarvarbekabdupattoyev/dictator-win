//! Audio logic without a device: a port of `dictation/audio_core.py` (levels, ring, clip recorder, WAV), 16 kHz mono
//! `f32`. The numbers must stay equal to the Python implementation's: `tests/native/audio_cases.json` is computed by
//! Python and replayed here (`tests/audio_cases.rs`), and the unit tests below are the Python tests with the same
//! expected values.
//!
//! Times are nanoseconds on the QPC clock (`crate::clock`), as `u64`; Python's `saturating(a, b)` is
//! `a.saturating_sub(b)`.

use std::collections::BTreeMap;

pub const SAMPLE_RATE: u64 = 16_000;
const MS: u64 = 1_000_000;
const SECOND: u64 = 1_000_000_000;

/// `round(ns * 16000 / 1e9)` as Python computes it (an exact integer product, one float division, ties to even).
pub fn samples_for(nanoseconds: u64) -> usize {
    let product = u128::from(nanoseconds) * u128::from(SAMPLE_RATE);
    #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
    {
        (product as f64 / 1e9).round_ties_even() as usize
    }
}

/// `round(samples * 1e9 / 16000)` as Python computes it (float product, float division, ties to even).
pub fn nanoseconds_for(samples: usize) -> u64 {
    #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
    {
        (samples as f64 * 1e9 / SAMPLE_RATE as f64).round_ties_even() as u64
    }
}

#[derive(Debug)]
pub struct Levels;

impl Levels {
    pub const WINDOW_SAMPLES: usize = 480; // 30 ms
    pub const BLOCK_SAMPLES: usize = 160; // 10 ms
    pub const VOICED_ABOVE_FLOOR: f64 = 8.0;
    pub const VOICED_MINIMUM_DBFS: f64 = -60.0;

    pub fn dbfs(value: f64) -> f64 {
        20.0 * value.max(1e-6).log10()
    }

    /// Population standard deviation (numpy's default `ddof=0`), two passes like numpy.
    fn std(x: &[f32]) -> f64 {
        if x.is_empty() {
            return 0.0;
        }
        let n = x.len() as f64;
        let mean = x.iter().map(|&v| f64::from(v)).sum::<f64>() / n;
        let variance = x
            .iter()
            .map(|&v| {
                let d = f64::from(v) - mean;
                d * d
            })
            .sum::<f64>()
            / n;
        variance.sqrt()
    }

    pub fn loudest_window_dbfs(samples: &[f32]) -> f64 {
        if samples.is_empty() {
            return Self::dbfs(0.0);
        }
        let mut loudest = 0.0_f64;
        #[allow(clippy::chunks_exact_to_as_chunks)] // the window size is a constant but the data is not a fixed array
        let mut windows = samples.chunks_exact(Self::WINDOW_SAMPLES);
        for window in windows.by_ref() {
            loudest = loudest.max(Self::std(window));
        }
        let rest = windows.remainder();
        if !rest.is_empty() {
            loudest = loudest.max(Self::std(rest));
        }
        Self::dbfs(loudest)
    }

    pub fn voiced_seconds(samples: &[f32]) -> f64 {
        let w = Self::WINDOW_SAMPLES;
        let n = samples.len() / w;
        if n == 0 {
            return 0.0;
        }
        let levels: Vec<f64> = samples
            .chunks_exact(w)
            .map(|window| 20.0 * Self::std(window).max(1e-6).log10())
            .collect();
        let mut sorted = levels.clone();
        sorted.sort_by(f64::total_cmp);
        let floor = sorted[n / 5];
        let threshold = (floor + Self::VOICED_ABOVE_FLOOR).max(Self::VOICED_MINIMUM_DBFS);
        let voiced = levels.iter().filter(|&&l| l >= threshold).count();
        voiced as f64 * w as f64 / SAMPLE_RATE as f64
    }

    /// `(rms, peak)` of every `size` samples (the last block may be shorter).
    pub fn blocks(samples: &[f32], size: usize) -> Vec<(f64, f64)> {
        samples.chunks(size.max(1)).map(rms_peak).collect()
    }
}

/// RMS and peak of a block (empty: 0, 0).
pub fn rms_peak(block: &[f32]) -> (f64, f64) {
    if block.is_empty() {
        return (0.0, 0.0);
    }
    let sum: f64 = block.iter().map(|&v| f64::from(v) * f64::from(v)).sum();
    let peak = block.iter().fold(0.0_f64, |p, &v| p.max(f64::from(v).abs()));
    ((sum / block.len() as f64).sqrt(), peak)
}

/// The last 10 ms of `samples` as a `Meter.ingest` reading: `(rms, peak)`.
pub fn meter_block(samples: &[f32]) -> Option<(f64, f64)> {
    if samples.is_empty() {
        return None;
    }
    let start = samples.len().saturating_sub(Levels::BLOCK_SAMPLES);
    Some(rms_peak(&samples[start..]))
}

// ---- ring -------------------------------------------------------------------------------------------------------

/// The last ten seconds of audio, with the time of its end (`AudioRing`).
#[derive(Debug)]
pub struct AudioRing {
    capacity: usize,
    storage: Vec<f32>,
    head: usize,
    count: usize,
    end_time: Option<u64>,
    last_gap: u64,
}

impl AudioRing {
    pub const DEFAULT_CAPACITY: usize = 10 * SAMPLE_RATE as usize;
    pub const MAXIMUM_GAP: u64 = 2 * SECOND;

    pub fn new(capacity: usize) -> Self {
        Self {
            capacity,
            storage: vec![0.0; capacity],
            head: 0,
            count: 0,
            end_time: None,
            last_gap: 0,
        }
    }

    pub fn count(&self) -> usize {
        self.count
    }

    pub fn end_time(&self) -> Option<u64> {
        self.end_time
    }

    pub fn last_gap(&self) -> u64 {
        self.last_gap
    }

    pub fn start_time(&self) -> Option<u64> {
        self.end_time.map(|end| end.saturating_sub(nanoseconds_for(self.count)))
    }

    pub fn reset(&mut self) {
        self.head = 0;
        self.count = 0;
        self.end_time = None;
    }

    /// Appends `samples` that start at `start`; false when the gap before them was too long (the ring was reset).
    pub fn append(&mut self, samples: &[f32], start: u64) -> bool {
        let mut gapless = true;
        self.last_gap = 0;
        if let Some(end) = self.end_time {
            if start > end {
                let gap = start - end;
                self.last_gap = gap;
                if gap > Self::MAXIMUM_GAP {
                    self.reset();
                    gapless = false;
                } else {
                    self.write_silence(samples_for(gap));
                }
            } else {
                let overlap = samples_for(end - start).min(samples.len());
                self.write(&samples[overlap..]);
                self.end_time = Some(end.max(start + nanoseconds_for(samples.len())));
                return true;
            }
        }
        self.write(samples);
        self.end_time = Some(start + nanoseconds_for(samples.len()));
        gapless
    }

    fn write_silence(&mut self, count: usize) {
        // At most 2 s (MAXIMUM_GAP); in pieces so no big temporary is needed.
        let zeros = [0.0_f32; 1024];
        let mut left = count.min(self.capacity);
        while left > 0 {
            let n = left.min(zeros.len());
            self.write(&zeros[..n]);
            left -= n;
        }
    }

    fn write(&mut self, x: &[f32]) {
        if x.is_empty() || self.capacity == 0 {
            return;
        }
        let x = if x.len() > self.capacity {
            &x[x.len() - self.capacity..]
        } else {
            x
        };
        let n = x.len();
        let cap = self.capacity;
        let tail = (self.head + self.count) % cap;
        let first = n.min(cap - tail);
        self.storage[tail..tail + first].copy_from_slice(&x[..first]);
        if first < n {
            self.storage[..n - first].copy_from_slice(&x[first..]);
        }
        let overflow = (self.count + n).saturating_sub(cap);
        self.count = cap.min(self.count + n);
        self.head = (self.head + overflow) % cap;
    }

    /// From `from_time` on (or from the oldest sample, when that is later): its start time and the samples.
    pub fn samples(&self, from_time: u64) -> (u64, Vec<f32>) {
        let Some(start) = self.start_time() else {
            return (from_time, Vec::new());
        };
        let skip = if from_time > start {
            samples_for(from_time - start).min(self.count)
        } else {
            0
        };
        let mut out = Vec::with_capacity(self.count - skip);
        for i in skip..self.count {
            out.push(self.storage[(self.head + i) % self.capacity]);
        }
        (start.saturating_add(nanoseconds_for(skip)), out)
    }
}

impl Default for AudioRing {
    fn default() -> Self {
        Self::new(Self::DEFAULT_CAPACITY)
    }
}

// ---- clips ------------------------------------------------------------------------------------------------------

#[derive(Clone, Debug, PartialEq)]
pub struct Clip {
    pub id: u64,
    pub start: u64,
    pub samples: Vec<f32>,
    pub tail_samples: usize,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ClipStats {
    pub samples: usize,
    pub loudest_dbfs: f64,
    pub voiced_seconds: f64,
}

impl Clip {
    /// The samples up to the release (without the tail).
    pub fn released(&self) -> &[f32] {
        &self.samples[..self.samples.len().saturating_sub(self.tail_samples)]
    }

    pub fn stats(&self) -> ClipStats {
        let released = self.released();
        let loudest = if released.is_empty() {
            -120.0
        } else {
            Levels::loudest_window_dbfs(released)
        };
        ClipStats {
            samples: self.samples.len(),
            loudest_dbfs: loudest,
            voiced_seconds: Levels::voiced_seconds(released),
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum ClipEvent {
    /// New samples of a running clip (gaps already filled with silence).
    Samples {
        id: u64,
        samples: Vec<f32>,
    },
    Finished {
        id: u64,
        clip: Clip,
    },
    Failed {
        id: u64,
    },
}

#[derive(Debug, Default)]
struct Active {
    start: u64,
    samples: Vec<f32>,
    through: Option<u64>,
    deadline: Option<u64>,
    released_at: Option<u64>,
}

/// Clips being recorded out of the ring and the live stream (`ClipRecorder`).
#[derive(Debug, Default)]
pub struct ClipRecorder {
    ring: AudioRing,
    active: BTreeMap<u64, Active>,
}

impl ClipRecorder {
    pub const TAIL_GAP: u64 = 250 * MS;

    pub fn new() -> Self {
        Self::default()
    }

    pub fn ring(&self) -> &AudioRing {
        &self.ring
    }

    pub fn active_ids(&self) -> Vec<u64> {
        self.active.keys().copied().collect()
    }

    pub fn reset(&mut self) {
        self.ring.reset();
    }

    /// Starts clip `id` with what the ring holds from `from_time`; returns that many samples.
    pub fn begin(&mut self, id: u64, from_time: u64) -> usize {
        let (start, samples) = self.ring.samples(from_time);
        let n = samples.len();
        self.active.insert(
            id,
            Active {
                start,
                samples,
                ..Active::default()
            },
        );
        n
    }

    pub fn cancel(&mut self, id: u64) {
        self.active.remove(&id);
    }

    /// The samples recorded so far (empty for an unknown id).
    pub fn samples(&self, id: u64) -> &[f32] {
        self.active.get(&id).map_or(&[], |a| &a.samples)
    }

    pub fn start_of(&self, id: u64) -> Option<u64> {
        self.active.get(&id).map(|a| a.start)
    }

    pub fn finish(&mut self, id: u64, released_at: u64, through: u64, deadline: u64) -> Option<ClipEvent> {
        let a = self.active.get_mut(&id)?;
        a.released_at = Some(released_at);
        a.through = Some(through);
        a.deadline = Some(deadline);
        let now = self.ring.end_time.unwrap_or(0);
        self.complete(id, now, false, false)
    }

    pub fn ingest(&mut self, samples: &[f32], start: u64) -> Vec<ClipEvent> {
        let end = self.ring.end_time;
        let gapless = self.ring.append(samples, start);
        let gap = self.ring.last_gap;
        let mut events = Vec::new();
        for id in self.active_ids() {
            let Some(a) = self.active.get(&id) else { continue };
            if !gapless {
                let finished = if a.through.is_some() {
                    self.complete(id, start, false, true)
                } else {
                    None
                };
                if let Some(event) = finished {
                    events.push(event);
                } else {
                    self.active.remove(&id);
                    events.push(ClipEvent::Failed { id });
                }
                continue;
            }
            if a.through.is_some()
                && gap > Self::TAIL_GAP
                && let Some(event) = self.complete(id, start, false, true)
            {
                events.push(event);
                continue;
            }
            let Some(a) = self.active.get_mut(&id) else { continue };
            if a.samples.is_empty() && end.is_none() {
                a.start = start;
            }
            let mut fresh: Vec<f32> = Vec::new();
            match end {
                Some(end) if start > end => {
                    fresh.resize(samples_for(start - end), 0.0);
                    fresh.extend_from_slice(samples);
                }
                Some(end) if start < end => {
                    fresh.extend_from_slice(&samples[samples_for(end - start).min(samples.len())..]);
                }
                _ => fresh.extend_from_slice(samples),
            }
            if !fresh.is_empty() {
                a.samples.extend_from_slice(&fresh);
                events.push(ClipEvent::Samples { id, samples: fresh });
            }
            let now = self.ring.end_time.unwrap_or(start);
            if let Some(event) = self.complete(id, now, false, false) {
                events.push(event);
            }
        }
        events
    }

    /// Completes every clip whose deadline has passed at `now`.
    pub fn expire(&mut self, now: u64) -> Vec<ClipEvent> {
        self.active_ids()
            .into_iter()
            .filter_map(|id| self.complete(id, now, true, false))
            .collect()
    }

    fn complete(&mut self, id: u64, now: u64, expired: bool, force: bool) -> Option<ClipEvent> {
        let a = self.active.get(&id)?;
        let (through, deadline) = (a.through?, a.deadline?);
        // saturating: `start` can come from Python's `from_time` as it is (an empty ring)
        let recorded_through = a.start.saturating_add(nanoseconds_for(a.samples.len()));
        if !(force || recorded_through >= through || (expired && now >= deadline)) {
            return None;
        }
        let a = self.active.remove(&id)?;
        let keep = samples_for(through.saturating_sub(a.start)).min(a.samples.len());
        let mut samples = a.samples;
        samples.truncate(keep);
        let released = samples_for(a.released_at.unwrap_or(through).saturating_sub(a.start)).min(samples.len());
        let tail_samples = samples.len() - released;
        Some(ClipEvent::Finished {
            id,
            clip: Clip {
                id,
                start: a.start,
                samples,
                tail_samples,
            },
        })
    }
}

// ---- WAV --------------------------------------------------------------------------------------------------------

/// 16-bit PCM mono WAV with a 44-byte header (`wav_bytes`): `round(clip(x, -1, 1) * 32767)`, ties to even.
pub fn wav_bytes(samples: &[f32], sample_rate: u32) -> Vec<u8> {
    let data_len = u32::try_from(samples.len() * 2).unwrap_or(u32::MAX - 36);
    let mut out = Vec::with_capacity(44 + samples.len() * 2);
    out.extend_from_slice(b"RIFF");
    out.extend_from_slice(&(36 + data_len).to_le_bytes());
    out.extend_from_slice(b"WAVEfmt ");
    out.extend_from_slice(&16u32.to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes()); // PCM
    out.extend_from_slice(&1u16.to_le_bytes()); // mono
    out.extend_from_slice(&sample_rate.to_le_bytes());
    out.extend_from_slice(&(sample_rate * 2).to_le_bytes());
    out.extend_from_slice(&2u16.to_le_bytes());
    out.extend_from_slice(&16u16.to_le_bytes());
    out.extend_from_slice(b"data");
    out.extend_from_slice(&data_len.to_le_bytes());
    for &x in samples {
        #[allow(clippy::cast_possible_truncation)]
        let pcm = (x.clamp(-1.0, 1.0) * 32767.0).round_ties_even() as i16;
        out.extend_from_slice(&pcm.to_le_bytes());
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tone(amplitude: f64, count: usize) -> Vec<f32> {
        (0..count)
            .map(|n| (amplitude * (2.0 * std::f64::consts::PI * 220.0 * n as f64 / 16_000.0).sin()) as f32)
            .collect()
    }
    fn zeros(n: usize) -> Vec<f32> {
        vec![0.0; n]
    }
    fn full(n: usize, v: f32) -> Vec<f32> {
        vec![v; n]
    }
    fn cat(parts: &[&[f32]]) -> Vec<f32> {
        parts.concat()
    }
    fn near(a: f64, b: f64, tolerance: f64) {
        assert!((a - b).abs() <= tolerance, "{a} is not within {tolerance} of {b}");
    }

    const GATE: f64 = -50.0; // SessionTiming.silence_threshold

    #[test]
    fn the_silence_gate_matches_the_python_vectors() {
        assert!(Levels::loudest_window_dbfs(&zeros(16_000)) < GATE);
        assert!(Levels::loudest_window_dbfs(&[]) < GATE);
        assert!(Levels::loudest_window_dbfs(&tone(0.0007, 16_000)) < GATE);
        assert!(Levels::loudest_window_dbfs(&full(16_000, 0.2)) < GATE);
        let quiet = cat(&[&zeros(8000), &tone(0.01, 1600), &zeros(6400)]);
        assert!(Levels::loudest_window_dbfs(&quiet) >= GATE);
        near(Levels::loudest_window_dbfs(&quiet), -43.0, 0.5);
        assert!(Levels::loudest_window_dbfs(&tone(0.1, 16_000)) >= GATE);
    }

    #[test]
    fn the_gate_ignores_the_tail() {
        let clip = Clip {
            id: 1,
            start: 0,
            samples: cat(&[&zeros(8000), &tone(0.5, 3200)]),
            tail_samples: 3200,
        };
        assert!(clip.stats().loudest_dbfs < -50.0);
        assert_eq!(clip.stats().samples, 11_200);
    }

    #[test]
    fn blocks_are_ten_milliseconds_and_the_meter_reads_the_last_block() {
        let blocks = Levels::blocks(&cat(&[&full(1600, 0.5), &zeros(80)]), Levels::BLOCK_SAMPLES);
        assert_eq!(blocks.len(), 11);
        near(blocks[0].0, 0.5, 1e-6);
        assert_eq!(blocks[10].1, 0.0);
        let (rms, peak) = meter_block(&tone(0.5, 1600)).unwrap();
        near(Levels::dbfs(peak), -6.02, 0.1);
        assert!(rms > 0.3 && rms < 0.4);
        assert!(meter_block(&[]).is_none());
    }

    #[test]
    fn the_ring_keeps_ten_seconds_and_the_pre_roll_starts_at_most_450_ms_early() {
        let mut ring = AudioRing::default();
        let base = 100 * SECOND;
        for index in 0..1200_u64 {
            ring.append(&full(160, index as f32), base + index * 10 * MS);
        }
        assert_eq!(ring.count(), AudioRing::DEFAULT_CAPACITY);
        assert_eq!(ring.start_time(), Some(base + 2 * SECOND));
        let press = base + 11 * SECOND;
        let (start, samples) = ring.samples(press - 450 * MS);
        assert_eq!(start, press - 450 * MS);
        assert_eq!(samples.len(), 16_000 + 450 * 16);
        assert_eq!(samples[0], 1055.0);
        let mut young = AudioRing::default();
        young.append(&tone(0.1, 1600), base);
        let (early_start, early) = young.samples((base + 50 * MS).saturating_sub(450 * MS));
        assert_eq!((early_start, early.len()), (base, 1600));
    }

    fn finished(event: &ClipEvent) -> &Clip {
        match event {
            ClipEvent::Finished { clip, .. } => clip,
            other => panic!("not a finished clip: {other:?}"),
        }
    }

    #[test]
    fn gaps_up_to_two_seconds_are_filled_with_silence_and_longer_ones_fail() {
        let mut recorder = ClipRecorder::new();
        let base = SECOND;
        recorder.ingest(&full(1600, 0.5), base);
        assert_eq!(recorder.begin(7, base), 1600);
        let filled = recorder.ingest(&full(160, 0.5), base + 350 * MS);
        assert_eq!(filled.len(), 1);
        let ClipEvent::Samples { samples, .. } = &filled[0] else {
            panic!()
        };
        assert_eq!(*samples, cat(&[&zeros(4000), &full(160, 0.5)]));
        let dropout = recorder.ingest(&full(160, 0.5), base + 360 * MS + 1900 * MS);
        let ClipEvent::Samples { samples, .. } = &dropout[0] else {
            panic!()
        };
        assert_eq!(samples.len(), 30_400 + 160);
        assert_eq!(recorder.active_ids(), vec![7]);
        let failed = recorder.ingest(&full(160, 0.5), base + 2270 * MS + 2001 * MS);
        assert_eq!(failed, vec![ClipEvent::Failed { id: 7 }]);
        assert!(recorder.active_ids().is_empty());
        assert_eq!(recorder.ring().count(), 160);
    }

    #[test]
    fn repeated_dropouts_while_recording_keep_the_clip_and_its_length() {
        let mut recorder = ClipRecorder::new();
        let base = 3 * SECOND;
        recorder.ingest(&full(1600, 0.2), base);
        recorder.begin(1, base);
        let mut at = base + 100 * MS;
        for _ in 0..5 {
            at += 600 * MS;
            let events = recorder.ingest(&full(1600, 0.2), at);
            assert!(!events.iter().any(|e| matches!(e, ClipEvent::Failed { .. })));
            at += 100 * MS;
        }
        assert_eq!(recorder.samples(1).len(), 1600 + 5 * (600 * 16 + 1600));
        let release = at;
        assert!(
            recorder
                .finish(1, release, release + 200 * MS, release + 300 * MS)
                .is_none()
        );
        let events = recorder.ingest(&full(3200, 0.2), release);
        let clip = finished(events.last().unwrap());
        assert_eq!(clip.samples.len() as u64, (release + 200 * MS - base) / MS * 16);
        assert_eq!(clip.tail_samples, 200 * 16);
    }

    #[test]
    fn a_clip_runs_through_the_tail_and_knows_how_much_of_it_is_tail() {
        let mut recorder = ClipRecorder::new();
        let base = SECOND;
        recorder.ingest(&full(16_000, 0.1), base);
        let press = base + 900 * MS;
        assert_eq!(recorder.begin(1, press - 450 * MS), 550 * 16);
        let release = base + SECOND + 500 * MS;
        recorder.ingest(&full(8000, 0.1), base + SECOND);
        assert!(
            recorder
                .finish(1, release, release + 200 * MS, release + 300 * MS)
                .is_none()
        );
        let events = recorder.ingest(&full(4800, 0.2), release);
        let clip = finished(events.last().unwrap());
        assert_eq!(clip.start, press - 450 * MS);
        assert_eq!(clip.samples.len(), 1250 * 16);
        assert_eq!(clip.tail_samples, 200 * 16);
        assert!(recorder.active_ids().is_empty());
    }

    #[test]
    fn a_cold_clip_starts_at_the_first_buffer() {
        let mut recorder = ClipRecorder::new();
        let first = 5 * SECOND;
        assert_eq!(recorder.begin(1, first - 450 * MS), 0);
        recorder.ingest(&full(160, 0.3), first);
        let event = recorder
            .finish(1, first + 5 * MS, first + 10 * MS, first + 110 * MS)
            .unwrap();
        let clip = finished(&event);
        assert_eq!(clip.start, first);
        assert_eq!(clip.samples.len(), 160);
        assert_eq!(clip.tail_samples, 80);
    }

    #[test]
    fn a_tail_that_never_arrives_expires_at_the_deadline() {
        let mut recorder = ClipRecorder::new();
        recorder.ingest(&full(1600, 0.1), SECOND);
        recorder.begin(2, SECOND);
        let release = SECOND + 100 * MS;
        assert!(
            recorder
                .finish(2, release, release + 200 * MS, release + 300 * MS)
                .is_none()
        );
        assert!(recorder.expire(release + 299 * MS).is_empty());
        let events = recorder.expire(release + 300 * MS);
        let clip = finished(&events[0]);
        assert_eq!((clip.samples.len(), clip.tail_samples), (1600, 0));
    }

    #[test]
    fn a_wav_header_is_44_bytes_of_16_khz_mono_pcm16() {
        let data = wav_bytes(&[0.0, 1.0, -1.0, 0.5], 16_000);
        assert_eq!(data.len(), 44 + 8);
        assert_eq!(&data[..4], b"RIFF");
        assert_eq!(u32::from_le_bytes(data[4..8].try_into().unwrap()), 44);
        assert_eq!(&data[8..16], b"WAVEfmt ");
        assert_eq!(u32::from_le_bytes(data[16..20].try_into().unwrap()), 16);
        assert_eq!(u16::from_le_bytes(data[20..22].try_into().unwrap()), 1);
        assert_eq!(u16::from_le_bytes(data[22..24].try_into().unwrap()), 1);
        assert_eq!(u32::from_le_bytes(data[24..28].try_into().unwrap()), 16_000);
        assert_eq!(u32::from_le_bytes(data[28..32].try_into().unwrap()), 32_000);
        assert_eq!(u16::from_le_bytes(data[32..34].try_into().unwrap()), 2);
        assert_eq!(u16::from_le_bytes(data[34..36].try_into().unwrap()), 16);
        assert_eq!(&data[36..40], b"data");
        assert_eq!(u32::from_le_bytes(data[40..44].try_into().unwrap()), 8);
        assert_eq!(i16::from_le_bytes(data[46..48].try_into().unwrap()), 32767);
        assert_eq!(i16::from_le_bytes(data[48..50].try_into().unwrap()), -32767);
    }

    fn noise(seconds: f64, level: f64, seed: u64) -> Vec<f32> {
        let mut state = seed;
        (0..(seconds * 16_000.0) as usize)
            .map(|_| {
                state = state
                    .wrapping_mul(6_364_136_223_846_793_005)
                    .wrapping_add(1_442_695_040_888_963_407);
                (((state >> 40) as f64 / f64::from(1u32 << 24) - 0.5) * 2.0 * level) as f32
            })
            .collect()
    }

    #[test]
    fn silence_and_room_noise_have_no_voiced_time() {
        near(Levels::voiced_seconds(&noise(4.0, 0.001, 1)), 0.0, 0.1);
        near(Levels::voiced_seconds(&noise(4.0, 0.01, 2)), 0.0, 0.1);
    }

    #[test]
    fn speech_loud_enough_over_the_floor_counts_and_a_click_does_not() {
        let clip = cat(&[&noise(1.0, 0.003, 3), &tone(0.05, 24_000), &noise(1.0, 0.003, 4)]);
        near(Levels::voiced_seconds(&clip), 1.5, 0.1);
        let click = cat(&[&noise(1.5, 0.002, 5), &tone(0.2, 1600), &noise(1.5, 0.002, 6)]);
        assert!(Levels::voiced_seconds(&click) < 0.5);
    }

    #[test]
    fn samples_and_nanoseconds_round_like_python() {
        assert_eq!(samples_for(450 * MS), 7200);
        assert_eq!(nanoseconds_for(160), 10 * MS);
        // 31250 ns is exactly half a sample: Python's round() goes to the even 0, then 62500 ns -> 1, 93750 -> 2.
        assert_eq!(
            (samples_for(31_250), samples_for(93_750), samples_for(156_250)),
            (0, 2, 2)
        );
        assert_eq!(nanoseconds_for(1), 62_500);
    }
}
