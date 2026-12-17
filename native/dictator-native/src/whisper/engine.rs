//! The loaded model and one transcription: whisper.cpp through `whisper-rs`, used only on the `whisper` thread.
//!
//! The steps follow `dictation/whisper_engine.py`: speech only (Silero VAD with faster-whisper's `vad_filter`
//! options, when a VAD model is loaded), the language rule of [`super::lang`] (restricted detection computes the
//! language probabilities once with `whisper_lang_auto_detect`), then `whisper_full` with
//! `condition_on_previous_text=False` (`no_context`), no timestamp tokens, greedy on the CPU and for previews, beam 5
//! on the GPU (Python's `beam_size`: 5 on CUDA, 1 on the CPU).

use std::ffi::c_void;
use std::os::raw::c_int;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use whisper_rs::{
    FullParams, SamplingStrategy, WhisperContext, WhisperContextParameters, WhisperState, WhisperVadContext,
    WhisperVadContextParams, WhisperVadParams,
};

use super::gpu::Want;
use super::lang::{self, Choice};
use super::speech::SpeechMap;

pub const RATE: usize = 16_000;
/// The longest clip, like Python's `MAX_SECONDS` ("The dictation is too long.").
pub const MAX_SAMPLES: usize = 15 * 60 * RATE;
pub const TOO_LONG: &str = "The dictation is too long.";

/// Raised by `whisper.cancel` or by a final transcription that supersedes a running preview; whisper.cpp polls it
/// between encoder graph nodes and decoder steps. Only the `whisper` thread clears it (when a job starts).
pub static ABORT: AtomicBool = AtomicBool::new(false);

unsafe extern "C" fn abort_requested(_user_data: *mut c_void) -> bool {
    ABORT.load(Ordering::Relaxed)
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LoadOptions {
    pub model_path: PathBuf,
    pub threads: usize,
    pub vad_model_path: Option<PathBuf>,
    /// The `device` asked for; the `whisper` thread resolves it against the GPUs this build sees (`gpu::resolve`).
    pub want: Want,
    /// None: whisper.cpp's flash attention on the GPU, off on the CPU (see [`flash_attention`]).
    pub flash_attn: Option<bool>,
    /// Samples each VAD speech chunk starts earlier (`speech::ONSET_LEAD` unless asked otherwise).
    pub onset_lead: usize,
}

/// Flash attention unless asked otherwise: off on the CPU, where it halves the speed of this build (small, 10 s clip,
/// 8 threads: 3.3 s with it, 1.7 s without; handoff T06); on for the GPU, where it is whisper.cpp's default and
/// faster (large-v3-turbo on Vulkan: see docs/benchmarks/).
pub fn flash_attention(gpu: bool, asked: Option<bool>) -> bool {
    asked.unwrap_or(gpu)
}

#[derive(Clone, Debug, PartialEq)]
pub struct Segment {
    pub start_ms: u64,
    pub end_ms: u64,
    pub text: String,
    pub no_speech: f32,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Timings {
    pub audio_ms: u64,
    pub speech_ms: u64,
    pub vad_ms: u64,
    pub detect_ms: u64,
    pub decode_ms: u64,
    pub total_ms: u64,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Transcript {
    pub text: String,
    pub language: String,
    pub confidence: f32,
    pub segments: Vec<Segment>,
    /// The candidates' probabilities when restricted detection ran.
    pub candidates: Vec<(String, f32)>,
    pub beam: usize,
    pub timings: Timings,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum EngineError {
    TooLong,
    Aborted,
    /// No model is loaded (`unavailable`).
    NoModel,
    /// The request's audio cannot be had: no such clip, an unreadable or unsupported WAV (`bad_request`).
    BadAudio(String),
    /// whisper.cpp failed (`internal`).
    Failed(String),
}

pub struct Model {
    ctx: WhisperContext,
    state: WhisperState,
    vad: Option<WhisperVadContext>,
    pub options: LoadOptions,
    /// The model runs on the GPU (whisper.cpp's first GPU device), not the CPU.
    pub gpu: bool,
    pub flash_attn: bool,
    pub multilingual: bool,
    pub load_ms: u64,
}

impl std::fmt::Debug for Model {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Model")
            .field("options", &self.options)
            .field("gpu", &self.gpu)
            .field("multilingual", &self.multilingual)
            .finish_non_exhaustive()
    }
}

fn ms(samples: usize) -> u64 {
    (samples as u64 * 1000) / RATE as u64
}

fn elapsed_ms(since: Instant) -> u64 {
    u64::try_from(since.elapsed().as_millis()).unwrap_or(u64::MAX)
}

impl Model {
    /// Loads the GGML model (and the VAD model) on GPU device `gpu` (whisper.cpp's `gpu_device`), or on the CPU when
    /// None, then decodes half a second of silence so the first dictation does not pay for the compute buffers (or
    /// the GPU's shader pipelines).
    pub fn load(options: LoadOptions, gpu: Option<usize>) -> Result<Self, String> {
        let started = Instant::now();
        whisper_rs::install_logging_hooks();
        let flash_attn = flash_attention(gpu.is_some(), options.flash_attn);
        let mut params = WhisperContextParameters::default();
        params
            .use_gpu(gpu.is_some())
            .gpu_device(c_int::try_from(gpu.unwrap_or(0)).unwrap_or(0))
            .flash_attn(flash_attn);
        let ctx = WhisperContext::new_with_params(&options.model_path, params)
            .map_err(|e| format!("cannot load the Whisper model ({e:?})"))?;
        let state = ctx
            .create_state()
            .map_err(|e| format!("cannot create the Whisper state ({e:?})"))?;
        let vad = match &options.vad_model_path {
            None => None,
            Some(path) => {
                let path = path.to_str().ok_or("the VAD model path is not valid Unicode")?;
                let mut vad_params = WhisperVadContextParams::new();
                vad_params.set_n_threads(c_threads(options.threads.min(4)));
                vad_params.set_use_gpu(false); // a tiny model: the GPU would only add transfers
                Some(
                    WhisperVadContext::new(path, vad_params)
                        .map_err(|e| format!("cannot load the VAD model ({e:?})"))?,
                )
            }
        };
        let multilingual = ctx.is_multilingual();
        let mut model = Self {
            ctx,
            state,
            vad,
            options,
            gpu: gpu.is_some(),
            flash_attn,
            multilingual,
            load_ms: 0,
        };
        let silence = vec![0.0; RATE / 2];
        model.decode(&silence, Some("en"), 1).map_err(warm_up_failed)?;
        if model.gpu {
            // The GPU compiles a pipeline for every new shape on first use (seconds): run the shapes a dictation
            // uses — language detection and the beam search — now, not in the first dictation.
            let threads = model.options.threads;
            if model.multilingual {
                model.state.pcm_to_mel(&silence, threads).map_err(warm_up_failed)?;
                model.state.lang_detect(0, threads).map_err(warm_up_failed)?;
            }
            model
                .decode(&silence, Some("en"), beam_for(true))
                .map_err(warm_up_failed)?;
        }
        model.load_ms = elapsed_ms(started);
        Ok(model)
    }

    pub fn has_vad(&self) -> bool {
        self.vad.is_some()
    }

    /// Transcribes 16 kHz mono `samples`. `candidates` are language codes (see [`super::lang`]).
    pub fn transcribe(
        &mut self,
        samples: &[f32],
        candidates: &[String],
        preview: bool,
    ) -> Result<Transcript, EngineError> {
        let started = Instant::now();
        if samples.len() > MAX_SAMPLES {
            return Err(EngineError::TooLong);
        }
        let mut timings = Timings {
            audio_ms: ms(samples.len()),
            ..Timings::default()
        };
        let choice = lang::choice(candidates, |code| whisper_rs::get_lang_id(code).is_some());
        let forced = match &choice {
            Choice::Forced(code) => code.clone(),
            _ => String::new(),
        };
        let empty = |timings: Timings| Transcript {
            language: forced.clone(),
            timings,
            ..Transcript::default()
        };
        if samples.is_empty() {
            return Ok(empty(timings));
        }

        // Speech only (faster-whisper's VadOptions: threshold 0.5, min speech 0 ms, min silence 2 s, pad 400 ms).
        let vad_started = Instant::now();
        let map = match &mut self.vad {
            None => SpeechMap::whole(samples.len()),
            Some(vad) => {
                let mut params = WhisperVadParams::new();
                params.set_threshold(0.5);
                params.set_min_speech_duration(0);
                params.set_min_silence_duration(2000);
                params.set_speech_pad(400);
                let segments = vad
                    .segments_from_samples(params, samples)
                    .map_err(|e| EngineError::Failed(format!("voice activity detection failed ({e:?})")))?;
                let spans: Vec<(f32, f32)> = segments.map(|s| (s.start, s.end)).collect();
                SpeechMap::from_centiseconds(&spans, samples.len(), self.options.onset_lead)
            }
        };
        timings.vad_ms = elapsed_ms(vad_started);
        timings.speech_ms = ms(map.len());
        if map.is_empty() {
            timings.total_ms = elapsed_ms(started);
            return Ok(empty(timings));
        }
        let joined;
        let speech: &[f32] = if self.vad.is_some() {
            joined = map.speech(samples);
            &joined
        } else {
            samples
        };

        // Language: forced, restricted detection, or Whisper's own.
        let detect_started = Instant::now();
        let mut probabilities = Vec::new();
        let language = match choice {
            Choice::Free => None,
            Choice::Forced(code) => Some(code),
            Choice::Among(list) => {
                let threads = self.options.threads;
                self.state
                    .pcm_to_mel(speech, threads)
                    .map_err(|e| EngineError::Failed(format!("cannot compute the spectrogram ({e:?})")))?;
                let (_, probs) = self
                    .state
                    .lang_detect(0, threads)
                    .map_err(|e| EngineError::Failed(format!("language detection failed ({e:?})")))?;
                let probability = |code: &str| {
                    whisper_rs::get_lang_id(code)
                        .and_then(|id| usize::try_from(id).ok())
                        .and_then(|id| probs.get(id).copied())
                };
                probabilities = list
                    .iter()
                    .map(|c| (c.clone(), probability(c).unwrap_or(0.0)))
                    .collect();
                Some(lang::best(&list, probability).to_owned())
            }
        };
        timings.detect_ms = elapsed_ms(detect_started);

        let beam = if preview { 1 } else { self.beam_for_device() };
        let decode_started = Instant::now();
        self.decode(speech, language.as_deref(), beam)?;
        timings.decode_ms = elapsed_ms(decode_started);

        let mut transcript = self.collect(&map, speech.len())?;
        transcript.language = match language {
            Some(code) => code,
            None => whisper_rs::get_lang_str(self.state.full_lang_id_from_state())
                .unwrap_or_default()
                .to_owned(),
        };
        transcript.candidates = probabilities;
        transcript.beam = beam;
        timings.total_ms = elapsed_ms(started);
        transcript.timings = timings;
        Ok(transcript)
    }

    /// Like Python's `beam_size`: 5 on the GPU, greedy (1) on the CPU.
    fn beam_for_device(&self) -> usize {
        beam_for(self.gpu)
    }

    fn decode(&mut self, speech: &[f32], language: Option<&str>, beam: usize) -> Result<(), EngineError> {
        let strategy = if beam <= 1 {
            SamplingStrategy::Greedy { best_of: 5 }
        } else {
            SamplingStrategy::BeamSearch {
                beam_size: c_int::try_from(beam).unwrap_or(5),
                patience: -1.0,
            }
        };
        let mut params = FullParams::new(strategy);
        params.set_n_threads(c_threads(self.options.threads));
        params.set_translate(false);
        params.set_no_context(true); // condition_on_previous_text=False
        params.set_no_timestamps(true); // without_timestamps=True
        params.set_print_special(false);
        params.set_print_progress(false);
        params.set_print_realtime(false);
        params.set_print_timestamps(false);
        // None (a null pointer) is whisper.cpp's "detect"; whisper-rs never frees the string of a Some.
        params.set_language(language);
        // SAFETY: `abort_requested` only reads a static atomic and ignores its (null) user data.
        unsafe {
            params.set_abort_callback(Some(abort_requested));
        }
        let outcome = self.state.full(params, speech);
        if ABORT.load(Ordering::Relaxed) {
            return Err(EngineError::Aborted);
        }
        outcome.map_err(|e| EngineError::Failed(format!("Whisper could not transcribe ({e:?})")))
    }

    /// Text, segments (times on the original clip) and confidence = exp(mean of the segments' mean token
    /// log-probability), like Python's `exp(mean(avg_logprob))`.
    fn collect(&self, map: &SpeechMap, speech_len: usize) -> Result<Transcript, EngineError> {
        let eot = self.ctx.token_eot();
        let mut text = String::new();
        let mut segments = Vec::new();
        let mut logprobs = Vec::new();
        for segment in self.state.as_iter() {
            let piece = segment
                .to_str_lossy()
                .map_err(|e| EngineError::Failed(format!("cannot read a segment ({e:?})")))?
                .into_owned();
            let (mut sum, mut count) = (0.0_f64, 0_u32);
            for i in 0..segment.n_tokens() {
                if let Some(token) = segment.get_token(i)
                    && token.token_id() < eot
                {
                    sum += f64::from(token.token_probability().max(1e-10)).ln();
                    count += 1;
                }
            }
            if count > 0 {
                logprobs.push(sum / f64::from(count));
            }
            let at = |cs: i64| {
                let joined = usize::try_from(cs.max(0))
                    .unwrap_or(0)
                    .saturating_mul(RATE / 100)
                    .min(speech_len);
                ms(map.original(joined))
            };
            text.push_str(&piece);
            segments.push(Segment {
                start_ms: at(segment.start_timestamp()),
                end_ms: at(segment.end_timestamp()),
                text: piece,
                no_speech: segment.no_speech_probability(),
            });
        }
        #[allow(clippy::cast_possible_truncation, clippy::cast_precision_loss)]
        let confidence = if logprobs.is_empty() {
            0.0
        } else {
            (logprobs.iter().sum::<f64>() / logprobs.len() as f64).exp() as f32
        };
        Ok(Transcript {
            text: text.trim().to_owned(),
            confidence,
            segments,
            ..Transcript::default()
        })
    }
}

fn warm_up_failed(e: impl std::fmt::Debug) -> String {
    format!("the Whisper model failed its warm-up ({e:?})")
}

pub fn beam_for(gpu: bool) -> usize {
    if gpu { 5 } else { 1 }
}

fn c_threads(threads: usize) -> c_int {
    c_int::try_from(threads.max(1)).unwrap_or(1)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn beam_and_flash_attention_follow_the_device() {
        assert_eq!(beam_for(false), 1);
        assert_eq!(beam_for(true), 5);
        assert!(!flash_attention(false, None));
        assert!(flash_attention(true, None));
        assert!(flash_attention(false, Some(true)));
        assert!(!flash_attention(true, Some(false)));
    }
}
