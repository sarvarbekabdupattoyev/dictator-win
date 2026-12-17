//! Downmix and streaming resample to 16 kHz mono (the job of `StreamResampler` in `audio_core.py`).
//!
//! The Python side uses soxr's HQ stream (a polyphase sinc). Here it is rubato's synchronous `Fft` resampler (a
//! band-limited sinc by FFT, the same quality class): the ratio is fixed for a stream, so the FFT resampler is the
//! one rubato recommends. The filter delay is trimmed, so the output stays aligned with the input in time.

use rubato::audioadapter_buffers::direct::SequentialSliceOfVecs;
use rubato::{Fft, FixedSync, Resampler};

use super::core::SAMPLE_RATE;

/// Frames per resampler chunk at the device rate (about 10 ms at 48 kHz; rounded by rubato to its block size).
const CHUNK_FRAMES: usize = 480;
/// Only the first two channels are heard, as in `Microphone.open` (`channels=min(2, device.channels)`).
const MAX_CHANNELS: usize = 2;

#[derive(Debug)]
pub struct ResampleError(pub String);

impl std::fmt::Display for ResampleError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for ResampleError {}

/// Interleaved `f32` frames at the device rate in, 16 kHz mono out.
pub struct Pipeline {
    rate: u32,
    channels: usize,
    /// None when the device already runs at 16 kHz.
    fft: Option<Fft<f32>>,
    pending: Vec<f32>,
    input: Vec<Vec<f32>>,
    output: Vec<Vec<f32>>,
    /// Output frames still to drop: the resampler's delay.
    skip: usize,
}

impl std::fmt::Debug for Pipeline {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Pipeline")
            .field("rate", &self.rate)
            .field("channels", &self.channels)
            .field("resampling", &self.fft.is_some())
            .finish_non_exhaustive()
    }
}

impl Pipeline {
    pub fn new(rate: u32, channels: usize) -> Result<Self, ResampleError> {
        if rate == 0 || channels == 0 {
            return Err(ResampleError(format!(
                "unusable format: {rate} Hz, {channels} channels"
            )));
        }
        let target = usize::try_from(SAMPLE_RATE).unwrap_or(16_000);
        let (fft, skip, input, output) = if rate as usize == target {
            (None, 0, Vec::new(), Vec::new())
        } else {
            let fft = Fft::<f32>::new(rate as usize, target, CHUNK_FRAMES, 1, FixedSync::Input)
                .map_err(|e| ResampleError(format!("resampler for {rate} Hz: {e}")))?;
            let input = vec![vec![0.0; fft.input_frames_max()]];
            let output = vec![vec![0.0; fft.output_frames_max()]];
            let skip = fft.output_delay();
            (Some(fft), skip, input, output)
        };
        Ok(Self {
            rate,
            channels,
            fft,
            pending: Vec::new(),
            input,
            output,
            skip,
        })
    }

    /// Input frames held back (not yet resampled) plus the filter delay, as nanoseconds of device time: the time the
    /// newest output sample lags behind the newest input frame.
    pub fn lag_ns(&self) -> u64 {
        let delay_in = self
            .fft
            .as_ref()
            .map_or(0, |_| self.skip * self.rate as usize / SAMPLE_RATE as usize);
        ((self.pending.len() + delay_in) as u64).saturating_mul(1_000_000_000) / u64::from(self.rate)
    }

    /// Mixes `interleaved` (frames x channels) down to mono and appends the 16 kHz result to `out`.
    pub fn push(&mut self, interleaved: &[f32], out: &mut Vec<f32>) -> Result<(), ResampleError> {
        let used = self.channels.min(MAX_CHANNELS);
        let mono = interleaved.chunks_exact(self.channels).map(|frame| {
            if used == 1 {
                frame[0]
            } else {
                // Python: indata.mean(axis=1) in float32.
                (frame[0] + frame[1]) / 2.0
            }
        });
        let Some(fft) = self.fft.as_mut() else {
            out.extend(mono);
            return Ok(());
        };
        self.pending.extend(mono);
        loop {
            let need = fft.input_frames_next();
            if self.pending.len() < need {
                return Ok(());
            }
            self.input[0][..need].copy_from_slice(&self.pending[..need]);
            let input = SequentialSliceOfVecs::new(&self.input, 1, need)
                .map_err(|e| ResampleError(format!("resampler input: {e}")))?;
            let frames = self.output[0].len();
            let mut output = SequentialSliceOfVecs::new_mut(&mut self.output, 1, frames)
                .map_err(|e| ResampleError(format!("resampler output: {e}")))?;
            let (consumed, produced) = fft
                .process_into_buffer(&input, &mut output, None)
                .map_err(|e| ResampleError(format!("resampling: {e}")))?;
            self.pending.drain(..consumed);
            let produced = &self.output[0][..produced];
            let drop = self.skip.min(produced.len());
            self.skip -= drop;
            out.extend_from_slice(&produced[drop..]);
            if consumed == 0 {
                return Ok(());
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sine(rate: f64, freq: f64, amplitude: f64, from: usize, count: usize) -> Vec<f32> {
        (from..from + count)
            .map(|n| (amplitude * (2.0 * std::f64::consts::PI * freq * n as f64 / rate).sin()) as f32)
            .collect()
    }

    /// The Python test `test_stereo_48_khz_becomes_16_khz_mono_streaming`, with the same expected numbers.
    #[test]
    fn stereo_48_khz_becomes_16_khz_mono_streaming() {
        let mut pipeline = Pipeline::new(48_000, 2).unwrap();
        let mut output = Vec::new();
        for chunk in 0..20 {
            let left = sine(48_000.0, 440.0, 0.8, chunk * 4800, 4800);
            let right = sine(48_000.0, 440.0, 0.4, chunk * 4800, 4800);
            let interleaved: Vec<f32> = left.iter().zip(&right).flat_map(|(l, r)| [*l, *r]).collect();
            pipeline.push(&interleaved, &mut output).unwrap();
        }
        let missing = 32_000_i64 - i64::try_from(output.len()).unwrap();
        assert!((0..=400).contains(&missing), "{missing} samples short");
        let steady = &output[800..800 + 14_400];
        let crossings = steady.windows(2).filter(|w| (w[0] < 0.0) != (w[1] < 0.0)).count();
        assert!((crossings as f64 / 0.9 - 880.0).abs() <= 12.0, "{crossings} crossings");
        let peak = steady.iter().fold(0.0_f32, |p, v| p.max(v.abs()));
        assert!((f64::from(peak) - 0.6).abs() <= 0.03, "peak {peak}");
    }

    #[test]
    fn a_16_khz_device_passes_through_and_44_1_khz_resamples() {
        let mut same = Pipeline::new(16_000, 1).unwrap();
        let mut out = Vec::new();
        same.push(&[0.1, 0.2, 0.3], &mut out).unwrap();
        assert_eq!(out, vec![0.1, 0.2, 0.3]);

        let mut cd = Pipeline::new(44_100, 1).unwrap();
        let mut out = Vec::new();
        for chunk in 0..20 {
            cd.push(&sine(44_100.0, 1000.0, 0.5, chunk * 4410, 4410), &mut out)
                .unwrap();
        }
        let expected = 88_200.0 / 44_100.0 * 16_000.0; // 20 chunks = 2 s
        assert!((expected - out.len() as f64).abs() < 600.0, "{} samples", out.len());
        let peak = out[1000..].iter().fold(0.0_f32, |p, v| p.max(v.abs()));
        assert!((f64::from(peak) - 0.5).abs() < 0.03);
    }

    #[test]
    fn a_bad_format_is_an_error_not_a_panic() {
        assert!(Pipeline::new(0, 2).is_err());
        assert!(Pipeline::new(48_000, 0).is_err());
    }
}
