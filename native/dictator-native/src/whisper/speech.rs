//! Speech-only audio, as faster-whisper's `vad_filter=True` does it: the VAD's speech segments are cut out and
//! joined, Whisper hears only those (no hallucinated words in long silences, language detection on speech), and the
//! segment times are mapped back onto the original clip.
//!
//! whisper.cpp's Silero (the GGML port) is slower to rise at a speech onset than the ONNX model faster-whisper runs:
//! on a clip whose first word starts at once its probability passes 0.5 about 0.6-0.9 s later than faster-whisper's
//! (T09: 1.09 s against 0.51 s on the FLEURS clip `en-5s`), so the 400 ms pad alone cut "It had been" off the start.
//! Each speech chunk therefore starts [`ONSET_LEAD`] earlier; its end keeps the pad.

/// Speech chunks of a clip, in samples of the original audio, sorted and not overlapping.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct SpeechMap {
    chunks: Vec<(usize, usize)>,
}

/// Samples per centisecond at 16 kHz (whisper.cpp's VAD reports centiseconds).
const PER_CS: f32 = 160.0;

/// How much earlier than the VAD says each speech chunk starts (800 ms at 16 kHz; see the module notes).
/// `whisper.load` `onset_lead_ms` overrides it (0 to [`MAX_ONSET_LEAD_MS`]), for measuring.
pub const ONSET_LEAD_MS: u32 = 800;
pub const ONSET_LEAD: usize = ONSET_LEAD_MS as usize * 16;
pub const MAX_ONSET_LEAD_MS: u32 = 2000;

impl SpeechMap {
    /// From VAD segments in centiseconds (start, end), each started `lead` samples earlier; clamped to `len`, merged
    /// where the padding made them touch.
    pub fn from_centiseconds(segments: &[(f32, f32)], len: usize, lead: usize) -> Self {
        let mut spans: Vec<(usize, usize)> = segments
            .iter()
            .filter(|(a, b)| a.is_finite() && b.is_finite())
            .map(|&(a, b)| (to_samples(a, len).saturating_sub(lead), to_samples(b, len)))
            .filter(|(a, b)| a < b)
            .collect();
        spans.sort_unstable();
        let mut chunks: Vec<(usize, usize)> = Vec::with_capacity(spans.len());
        for (a, b) in spans {
            match chunks.last_mut() {
                Some(last) if a <= last.1 => last.1 = last.1.max(b),
                _ => chunks.push((a, b)),
            }
        }
        Self { chunks }
    }

    /// The whole clip as one chunk (no VAD).
    pub fn whole(len: usize) -> Self {
        Self {
            chunks: if len > 0 { vec![(0, len)] } else { Vec::new() },
        }
    }

    pub fn is_empty(&self) -> bool {
        self.chunks.is_empty()
    }

    /// Samples of speech.
    pub fn len(&self) -> usize {
        self.chunks.iter().map(|(a, b)| b - a).sum()
    }

    /// The speech joined together.
    pub fn speech(&self, samples: &[f32]) -> Vec<f32> {
        let mut out = Vec::with_capacity(self.len());
        for &(a, b) in &self.chunks {
            out.extend_from_slice(&samples[a.min(samples.len())..b.min(samples.len())]);
        }
        out
    }

    /// A position in the joined speech (samples) back on the original clip.
    pub fn original(&self, joined: usize) -> usize {
        let mut skipped = 0;
        for &(a, b) in &self.chunks {
            let len = b - a;
            if joined < skipped + len {
                return a + (joined - skipped);
            }
            skipped += len;
        }
        // At or past the end: the end of the last chunk.
        self.chunks.last().map_or(joined, |&(_, b)| b + (joined - skipped))
    }
}

fn to_samples(cs: f32, len: usize) -> usize {
    #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
    let s = (cs.max(0.0) * PER_CS).round() as usize;
    s.min(len)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn segments_are_clamped_sorted_and_merged() {
        // 3-4 s, 0.5-1.0 s, 0.9-1.2 s (overlaps through padding), a backwards one, one past the end, a NaN.
        let map = SpeechMap::from_centiseconds(
            &[
                (300.0, 400.0),
                (50.0, 100.0),
                (90.0, 120.0),
                (200.0, 150.0),
                (450.0, 900.0),
                (f32::NAN, 1.0),
            ],
            72_000,
            0,
        );
        assert_eq!(map.chunks, vec![(8_000, 19_200), (48_000, 64_000)]);
        assert_eq!(map.len(), 11_200 + 16_000);
    }

    #[test]
    fn chunks_start_earlier_by_the_lead_and_merge() {
        // 0.5-1.0 s and 2.0-3.0 s with an 800 ms lead: 0-1.0 s (clamped at 0) and 1.2-3.0 s.
        let map = SpeechMap::from_centiseconds(&[(50.0, 100.0), (200.0, 300.0)], 64_000, ONSET_LEAD);
        assert_eq!(map.chunks, vec![(0, 16_000), (19_200, 48_000)]);
        // 0.5-1.0 s and 1.5-2.0 s: the lead makes them touch.
        let map = SpeechMap::from_centiseconds(&[(50.0, 100.0), (150.0, 200.0)], 64_000, ONSET_LEAD);
        assert_eq!(map.chunks, vec![(0, 32_000)]);
    }

    #[test]
    fn speech_is_joined_and_times_map_back() {
        let samples: Vec<f32> = (0..100).map(|i| i as f32).collect();
        let map = SpeechMap {
            chunks: vec![(10, 20), (50, 60)],
        };
        let joined = map.speech(&samples);
        assert_eq!(joined.len(), 20);
        assert_eq!(joined[0], 10.0);
        assert_eq!(joined[10], 50.0);
        assert_eq!(map.original(0), 10);
        assert_eq!(map.original(9), 19);
        assert_eq!(map.original(10), 50);
        assert_eq!(map.original(19), 59);
        assert_eq!(map.original(20), 60);
        assert_eq!(map.original(25), 65);
    }

    #[test]
    fn whole_and_empty() {
        let whole = SpeechMap::whole(5);
        assert_eq!(whole.speech(&[1.0, 2.0, 3.0, 4.0, 5.0]).len(), 5);
        assert_eq!(whole.original(3), 3);
        assert!(SpeechMap::whole(0).is_empty());
        assert!(SpeechMap::from_centiseconds(&[], 100, ONSET_LEAD).is_empty());
        assert_eq!(SpeechMap::default().original(7), 7);
    }
}
