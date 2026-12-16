//! Reading the WAV files Python hands to `whisper.transcribe` (16 kHz, mono or stereo, 16-bit PCM or 32-bit float):
//! untrusted input, so every size is checked before anything is allocated.

/// Whisper's sample rate; Python resamples anything else before writing the file.
pub const RATE: u32 = 16_000;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum WavError {
    /// Not a WAV file we read (with the reason, for the error message).
    Unsupported(&'static str),
    /// More samples than the caller allows.
    TooLong,
}

fn u16_at(bytes: &[u8], at: usize) -> Option<u16> {
    bytes.get(at..at + 2).map(|b| u16::from_le_bytes([b[0], b[1]]))
}

fn u32_at(bytes: &[u8], at: usize) -> Option<u32> {
    bytes
        .get(at..at + 4)
        .map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]]))
}

/// Mono 16 kHz float samples from a RIFF/WAVE file; stereo is averaged. At most `max_samples` frames.
pub fn read(bytes: &[u8], max_samples: usize) -> Result<Vec<f32>, WavError> {
    use WavError::{TooLong, Unsupported};
    if bytes.len() < 12 || &bytes[0..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return Err(Unsupported("not a RIFF/WAVE file"));
    }
    let mut at = 12;
    let mut format: Option<(u16, u16, u32, u16)> = None; // (format tag, channels, rate, bits)
    while at + 8 <= bytes.len() {
        let id = &bytes[at..at + 4];
        let size = u32_at(bytes, at + 4).ok_or(Unsupported("truncated chunk"))? as usize;
        let body = at + 8;
        if id == b"fmt " {
            if size < 16 || body + 16 > bytes.len() {
                return Err(Unsupported("bad fmt chunk"));
            }
            let mut tag = u16_at(bytes, body).unwrap_or(0);
            let channels = u16_at(bytes, body + 2).unwrap_or(0);
            let rate = u32_at(bytes, body + 4).unwrap_or(0);
            let bits = u16_at(bytes, body + 14).unwrap_or(0);
            if tag == 0xFFFE && size >= 40 && body + 26 <= bytes.len() {
                tag = u16_at(bytes, body + 24).unwrap_or(0); // WAVE_FORMAT_EXTENSIBLE: the sub-format's tag
            }
            format = Some((tag, channels, rate, bits));
        } else if id == b"data" {
            let (tag, channels, rate, bits) = format.ok_or(Unsupported("data before fmt"))?;
            if rate != RATE {
                return Err(Unsupported("the sample rate is not 16 kHz"));
            }
            if !(1..=2).contains(&channels) {
                return Err(Unsupported("only mono or stereo"));
            }
            let width = match (tag, bits) {
                (1, 16) => 2,
                (3, 32) => 4,
                _ => return Err(Unsupported("only 16-bit PCM or 32-bit float")),
            };
            let frame = width * usize::from(channels);
            // A streaming writer may leave the size at 0 or u32::MAX: take what is there (so a truly empty data
            // chunk followed by other chunks would read those as samples; Python never writes one).
            let available = bytes.len() - body;
            let size = if size == 0 || size > available { available } else { size };
            let frames = size / frame;
            if frames > max_samples {
                return Err(TooLong);
            }
            let data = &bytes[body..body + frames * frame];
            let sample = |chunk: &[u8]| -> f32 {
                if width == 2 {
                    f32::from(i16::from_le_bytes([chunk[0], chunk[1]])) / 32768.0
                } else {
                    let v = f32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]);
                    if v.is_finite() { v.clamp(-1.0, 1.0) } else { 0.0 }
                }
            };
            let out = data
                .chunks_exact(frame)
                .map(|f| {
                    let mut sum = 0.0;
                    for c in f.chunks_exact(width) {
                        sum += sample(c);
                    }
                    sum / f32::from(channels)
                })
                .collect();
            return Ok(out);
        }
        // Chunks are padded to an even size.
        at = body.saturating_add(size).saturating_add(size & 1);
    }
    Err(Unsupported("no data chunk"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wav(tag: u16, channels: u16, rate: u32, bits: u16, data: &[u8]) -> Vec<u8> {
        let mut out = Vec::new();
        out.extend_from_slice(b"RIFF");
        out.extend_from_slice(&(36 + data.len() as u32).to_le_bytes());
        out.extend_from_slice(b"WAVE");
        out.extend_from_slice(b"LIST");
        out.extend_from_slice(&3_u32.to_le_bytes());
        out.extend_from_slice(b"abc\0"); // odd size + pad byte
        out.extend_from_slice(b"fmt ");
        out.extend_from_slice(&16_u32.to_le_bytes());
        out.extend_from_slice(&tag.to_le_bytes());
        out.extend_from_slice(&channels.to_le_bytes());
        out.extend_from_slice(&rate.to_le_bytes());
        let block = channels * bits / 8;
        out.extend_from_slice(&(rate * u32::from(block)).to_le_bytes());
        out.extend_from_slice(&block.to_le_bytes());
        out.extend_from_slice(&bits.to_le_bytes());
        out.extend_from_slice(b"data");
        out.extend_from_slice(&(data.len() as u32).to_le_bytes());
        out.extend_from_slice(data);
        out
    }

    #[test]
    fn pcm16_mono_and_stereo() {
        let mono: Vec<u8> = [16384_i16, -32768, 0].iter().flat_map(|v| v.to_le_bytes()).collect();
        assert_eq!(read(&wav(1, 1, 16_000, 16, &mono), 10).unwrap(), vec![0.5, -1.0, 0.0]);
        let stereo: Vec<u8> = [16384_i16, 0, -16384, -16384]
            .iter()
            .flat_map(|v| v.to_le_bytes())
            .collect();
        assert_eq!(read(&wav(1, 2, 16_000, 16, &stereo), 10).unwrap(), vec![0.25, -0.5]);
    }

    #[test]
    fn float32_is_read_and_clamped() {
        let data: Vec<u8> = [0.25_f32, 2.0, f32::NAN].iter().flat_map(|v| v.to_le_bytes()).collect();
        assert_eq!(read(&wav(3, 1, 16_000, 32, &data), 10).unwrap(), vec![0.25, 1.0, 0.0]);
    }

    #[test]
    fn refuses_what_it_does_not_read() {
        let data = [0_u8; 8];
        assert_eq!(read(b"RIFF", 10), Err(WavError::Unsupported("not a RIFF/WAVE file")));
        assert!(matches!(
            read(&wav(1, 1, 44_100, 16, &data), 10),
            Err(WavError::Unsupported(_))
        ));
        assert!(matches!(
            read(&wav(1, 3, 16_000, 16, &data), 10),
            Err(WavError::Unsupported(_))
        ));
        assert!(matches!(
            read(&wav(1, 1, 16_000, 24, &data), 10),
            Err(WavError::Unsupported(_))
        ));
        assert!(matches!(
            read(&wav(85, 1, 16_000, 16, &data), 10),
            Err(WavError::Unsupported(_))
        ));
        assert_eq!(read(&wav(1, 1, 16_000, 16, &data), 3), Err(WavError::TooLong));
        let mut no_data = wav(1, 1, 16_000, 16, &data);
        no_data.truncate(no_data.len() - 16);
        assert!(read(&no_data, 10).is_err());
    }

    #[test]
    fn a_data_size_past_the_end_reads_what_is_there() {
        let data: Vec<u8> = [100_i16, 200, 300].iter().flat_map(|v| v.to_le_bytes()).collect();
        let mut file = wav(1, 1, 16_000, 16, &data);
        let size_at = file.len() - data.len() - 4;
        file[size_at..size_at + 4].copy_from_slice(&u32::MAX.to_le_bytes());
        file.pop(); // half a sample at the end is ignored
        assert_eq!(read(&file, 10).unwrap().len(), 2);
    }
}
