//! The part of the microphone that has no device in it: stamps each 16 kHz block like `Microphone._callback`
//! (jitter below 20 ms keeps the stream contiguous), feeds the clip recorder, and decides when a level event is due.
//! Pure, so a synthetic signal can run through it in a test.

use super::core::{ClipEvent, ClipRecorder, SAMPLE_RATE, meter_block};

const MS: u64 = 1_000_000;
/// `audio.level` rate: one event per 50 ms of audio (~20 Hz).
pub const LEVEL_INTERVAL: u64 = 50 * MS;
/// A block that starts within this of the previous block's end is made contiguous (Python `abs(gap) < 20 * MS`).
const JITTER: i64 = 20 * 1_000_000;
/// A gap worth a log line, at most one per [`GAP_LOG_INTERVAL`] (Python `LOGGED_GAP`, `GAP_LOG_INTERVAL`).
const LOGGED_GAP: i64 = 50 * 1_000_000;
const GAP_LOG_INTERVAL: u64 = 2_000_000_000;

/// A `Meter` reading for the HUD.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Level {
    pub rms: f64,
    pub peak: f64,
    /// Start of the block this was read from (the first level after an open is "first audio" for Python).
    pub start: u64,
    pub at: u64,
}

#[derive(Debug, Default)]
pub struct Processed {
    pub clips: Vec<ClipEvent>,
    pub level: Option<Level>,
    /// A gap long enough to log, in milliseconds.
    pub logged_gap_ms: Option<u64>,
}

#[derive(Debug, Default)]
pub struct Engine {
    pub recorder: ClipRecorder,
    last_end: Option<u64>,
    last_level_at: Option<u64>,
    last_gap_log: Option<u64>,
    pub blocks: u64,
    pub zero_blocks: u64,
}

impl Engine {
    pub fn new() -> Self {
        Self::default()
    }

    /// A stream was opened: forget the previous stream's timing and counters (the ring stays; Python resets it
    /// through `audio.reset` when a dictation opens the microphone).
    pub fn opened(&mut self) {
        self.last_end = None;
        self.last_level_at = None;
        self.last_gap_log = None;
        self.blocks = 0;
        self.zero_blocks = 0;
    }

    /// One block of 16 kHz mono audio whose newest sample is at `end`. `silent`: the device delivered only zeros.
    pub fn block(&mut self, samples: &[f32], end: u64, silent: bool) -> Processed {
        self.blocks += 1;
        if silent {
            self.zero_blocks += 1;
        }
        let mut out = Processed::default();
        if samples.is_empty() {
            return out;
        }
        #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
        let duration = (samples.len() as f64 * 1e9 / SAMPLE_RATE as f64) as u64;
        let mut start = end.saturating_sub(duration);
        if let Some(last_end) = self.last_end {
            #[allow(clippy::cast_possible_wrap)]
            let gap = start as i64 - last_end as i64;
            if gap > LOGGED_GAP
                && self
                    .last_gap_log
                    .is_none_or(|l| end.saturating_sub(l) > GAP_LOG_INTERVAL)
            {
                self.last_gap_log = Some(end);
                out.logged_gap_ms = Some(u64::try_from(gap).unwrap_or(0) / MS);
            }
            if gap.abs() < JITTER {
                start = last_end;
            }
        }
        let at = start + duration;
        self.last_end = Some(at);
        if self
            .last_level_at
            .is_none_or(|last| at.saturating_sub(last) >= LEVEL_INTERVAL)
            && let Some((rms, peak)) = meter_block(samples)
        {
            self.last_level_at = Some(at);
            out.level = Some(Level { rms, peak, start, at });
        }
        out.clips = self.recorder.ingest(samples, start);
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn block(n: usize, v: f32) -> Vec<f32> {
        vec![v; n]
    }

    #[test]
    fn contiguous_blocks_snap_to_each_other_and_levels_come_every_50_ms() {
        let mut engine = Engine::new();
        engine.opened();
        let mut levels = 0;
        let base = 10_000_000_000_u64;
        for i in 0..100_u64 {
            // 10 ms blocks with 3 ms of jitter on every other one
            let jitter = if i % 2 == 0 { 0 } else { 3 * MS };
            let out = engine.block(&block(160, 0.25), base + (i + 1) * 10 * MS + jitter, false);
            levels += usize::from(out.level.is_some());
        }
        assert_eq!(levels, 20, "1 s of audio is 20 level events");
        assert_eq!(
            engine.recorder.ring().count(),
            16_000,
            "the jitter did not add or remove samples"
        );
        assert_eq!(engine.blocks, 100);
    }

    #[test]
    fn the_first_block_after_an_open_reports_a_level_with_its_start() {
        let mut engine = Engine::new();
        engine.opened();
        let out = engine.block(&block(160, 0.5), 5_000_000_000, false);
        let level = out.level.unwrap();
        assert_eq!(level.start, 5_000_000_000 - 10 * MS);
        assert_eq!(level.at, 5_000_000_000);
        assert!((level.rms - 0.5).abs() < 1e-6 && (level.peak - 0.5).abs() < 1e-6);
    }

    #[test]
    fn silent_blocks_are_counted_and_a_long_gap_is_logged_once() {
        let mut engine = Engine::new();
        engine.opened();
        for i in 0..10_u64 {
            engine.block(&block(160, 0.0), 1_000_000_000 + i * 10 * MS, true);
        }
        assert_eq!((engine.blocks, engine.zero_blocks), (10, 10));
        let out = engine.block(&block(160, 0.1), 1_000_000_000 + 9 * 10 * MS + 400 * MS, false);
        assert_eq!(out.logged_gap_ms, Some(390));
        let again = engine.block(&block(160, 0.1), 1_000_000_000 + 9 * 10 * MS + 900 * MS, false);
        assert_eq!(again.logged_gap_ms, None, "rate limited");
    }

    #[test]
    fn clips_see_the_snapped_times() {
        let mut engine = Engine::new();
        engine.opened();
        let base = 3_000_000_000_u64;
        engine.block(&block(1600, 0.1), base + 100 * MS, false);
        assert_eq!(engine.recorder.begin(1, base), 1600);
        let events = engine.block(&block(160, 0.1), base + 110 * MS + 2 * MS, false);
        assert!(matches!(events.clips.as_slice(), [ClipEvent::Samples { .. }]));
        assert_eq!(engine.recorder.samples(1).len(), 1760);
    }
}
