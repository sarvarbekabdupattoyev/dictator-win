//! The `whisper` namespace: whisper.cpp (through `whisper-rs`) on one `whisper` thread, the model loaded once and
//! kept warm (docs/NATIVE_HELPER.md, "Whisper (T06)"; study 05 §2.4, §5.4).
//!
//! Methods: `whisper.load` (model_path, threads, device cpu|auto|gpu, vad_model_path, flash_attn, onset_lead_ms;
//! answers when the
//! model is ready), `whisper.status`, `whisper.devices` (the GPU backends built in and the GPU devices they see),
//! `whisper.transcribe` (clip id or WAV path, languages, preview; answers a transcript), `whisper.cancel` (one
//! transcription by its request id, or all). Event: `whisper.status` (loading, ready, failed).
//!
//! Jobs run one at a time in arrival order, with one exception so previews never delay a dictation's result: a
//! preview still waiting is dropped (`busy`, "superseded") when any newer transcription arrives, and a final
//! transcription aborts a preview that is running. Audio stays in the helper: a clip is read from the `audio`
//! namespace by id, a WAV file only from a path Python wrote.

pub mod engine;
pub mod gpu;
pub mod lang;
pub mod speech;
pub mod wav;

use std::collections::VecDeque;
use std::panic::AssertUnwindSafe;
use std::path::{Path, PathBuf};
use std::sync::atomic::Ordering;
use std::sync::{Condvar, Mutex, MutexGuard, OnceLock, PoisonError};

use serde::Deserialize;
use serde_json::{Value, json};

use self::engine::{ABORT, EngineError, LoadOptions, Model, Transcript};
use crate::dispatch::{Registry, Responder};
use crate::outbox::Outbox;
use crate::protocol::{ErrorCode, MethodError, NoParams, parse_params};

/// Jobs waiting, loads included (beyond it: `busy`). Python waits for each result, so a handful is plenty.
const MAX_QUEUED: usize = 8;
/// A WAV file bigger than 15 minutes of 16 kHz stereo float (plus headers) is refused before it is read.
const MAX_WAV_BYTES: u64 = (engine::MAX_SAMPLES as u64) * 8 + 1024 * 1024;
const MAX_PATH_BYTES: usize = 32 * 1024;
const MAX_THREADS: usize = 64;

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}

/// The instruction sets the build is compiled for (`GGML_NATIVE=OFF`: SSE4.2, AVX, AVX2, BMI2, FMA, F16C, see
/// `native/.cargo/config.toml`). Without them whisper.cpp would stop on an illegal instruction.
pub fn cpu_supported() -> bool {
    #[cfg(target_arch = "x86_64")]
    {
        std::arch::is_x86_feature_detected!("sse4.2")
            && std::arch::is_x86_feature_detected!("avx")
            && std::arch::is_x86_feature_detected!("avx2")
            && std::arch::is_x86_feature_detected!("bmi2")
            && std::arch::is_x86_feature_detected!("fma")
            && std::arch::is_x86_feature_detected!("f16c")
    }
    #[cfg(not(target_arch = "x86_64"))]
    {
        true
    }
}

static SYSTEM_INFO: OnceLock<String> = OnceLock::new();

/// whisper.cpp's build and CPU summary ("AVX2 = 1 | FMA = 1 ..."), computed once on the `whisper` thread: it walks
/// ggml's backend registry, which in a GPU build starts the GPU driver (never on the reader thread). "" until then.
fn system_info() -> &'static str {
    SYSTEM_INFO.get().map_or("", String::as_str)
}

fn init_system_info() {
    SYSTEM_INFO.get_or_init(|| {
        whisper_rs::print_system_info()
            .trim()
            .chars()
            .filter(|c| !c.is_control())
            .take(512)
            .collect()
    });
}

/// Python's default: min(8, cores).
fn default_threads() -> usize {
    std::thread::available_parallelism().map_or(4, |n| n.get().min(8))
}

// ---- params -----------------------------------------------------------------------------------------------------

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct LoadParams {
    model_path: String,
    #[serde(default)]
    threads: Option<usize>,
    #[serde(default)]
    device: Option<String>,
    #[serde(default)]
    vad_model_path: Option<String>,
    /// Benchmarks only: None = the device's default (`engine::flash_attention`).
    #[serde(default)]
    flash_attn: Option<bool>,
    /// How much earlier each VAD speech chunk starts (`speech::ONSET_LEAD_MS` when absent; 0 to 2000).
    #[serde(default)]
    onset_lead_ms: Option<u32>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct TranscribeParams {
    #[serde(default)]
    clip: Option<u64>,
    #[serde(default)]
    wav: Option<String>,
    /// With `clip`: only its newest samples (a live preview needs the last seconds).
    #[serde(default)]
    last_samples: Option<usize>,
    #[serde(default)]
    languages: Vec<String>,
    #[serde(default)]
    preview: bool,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct CancelParams {
    /// The request id of a `whisper.transcribe`; none = every transcription.
    #[serde(default)]
    id: Option<u64>,
}

#[derive(Debug)]
enum Source {
    Clip { id: u64, last: Option<usize> },
    Wav(PathBuf),
}

#[derive(Debug)]
struct Request {
    source: Source,
    languages: Vec<String>,
    preview: bool,
}

/// An absolute local path with the given extension (case-insensitive), of a sane length. UNC and device paths
/// (`\\server\share`, `\\.\pipe\x.wav`, `\\?\...`) are refused: no network access, no blocking pipes.
fn checked_path(path: &str, extension: &str, what: &str) -> Result<PathBuf, MethodError> {
    let p = Path::new(path);
    if path.len() > MAX_PATH_BYTES
        || path.starts_with("\\\\")
        || path.starts_with("//")
        || !p.is_absolute()
        || !p.extension().is_some_and(|e| e.eq_ignore_ascii_case(extension))
    {
        return Err(MethodError::bad_request(format!(
            "`{what}` must be an absolute .{extension} path"
        )));
    }
    Ok(p.to_path_buf())
}

fn load_options(p: LoadParams) -> Result<LoadOptions, MethodError> {
    // No device = the CPU (what every T06 client meant); `auto` = the GPU when this build sees one.
    let want = gpu::Want::parse(p.device.as_deref().unwrap_or("cpu"))
        .ok_or_else(|| MethodError::bad_request("`device` is cpu, auto or gpu (cuda, vulkan)"))?;
    let threads = match p.threads {
        None | Some(0) => default_threads(),
        Some(n) if n <= MAX_THREADS => n,
        Some(_) => return Err(MethodError::bad_request("`threads` is 0 (automatic) to 64")),
    };
    let vad_model_path = match p.vad_model_path {
        Some(path) => Some(checked_path(&path, "bin", "vad_model_path")?),
        None => None,
    };
    Ok(LoadOptions {
        model_path: checked_path(&p.model_path, "bin", "model_path")?,
        threads,
        vad_model_path,
        want,
        flash_attn: p.flash_attn,
        onset_lead: match p.onset_lead_ms {
            None => speech::ONSET_LEAD,
            Some(ms) if ms <= speech::MAX_ONSET_LEAD_MS => ms as usize * 16,
            Some(_) => return Err(MethodError::bad_request("`onset_lead_ms` is 0 to 2000")),
        },
    })
}

fn request(p: TranscribeParams) -> Result<Request, MethodError> {
    if p.languages.len() > lang::MAX_CANDIDATES || p.languages.iter().any(|l| l.len() > 16) {
        return Err(MethodError::bad_request("at most 16 language codes"));
    }
    if p.last_samples.is_some_and(|n| n == 0 || n > engine::MAX_SAMPLES) {
        return Err(MethodError::bad_request("`last_samples` is 1 to 15 minutes of samples"));
    }
    let source = match (p.clip, p.wav) {
        (Some(id), None) if id > 0 => Source::Clip {
            id,
            last: p.last_samples,
        },
        (None, Some(path)) if p.last_samples.is_none() => Source::Wav(checked_path(&path, "wav", "wav")?),
        _ => {
            return Err(MethodError::bad_request(
                "give either `clip` (a positive id, optionally `last_samples`) or `wav`",
            ));
        }
    };
    Ok(Request {
        source,
        languages: p.languages,
        preview: p.preview,
    })
}

// ---- the worker -------------------------------------------------------------------------------------------------

enum Job {
    Load {
        options: LoadOptions,
        responder: Responder,
    },
    /// `whisper.devices`: enumerating GPUs talks to the driver, so it runs here, never on the reader thread.
    Devices {
        responder: Responder,
    },
    Transcribe {
        id: u64,
        request: Request,
        responder: Responder,
    },
}

struct Running {
    id: u64,
    preview: bool,
    /// Why the running transcription was aborted, once it was.
    aborted: Option<&'static str>,
}

#[derive(Clone, Debug, Default)]
struct Info {
    state: &'static str,
    model: String,
    /// "cpu" or "gpu" once a model is loaded (or loading), "" before.
    device: &'static str,
    /// The GPU's description when `device` is "gpu".
    gpu: String,
    flash_attn: bool,
    threads: usize,
    vad: bool,
    multilingual: bool,
    load_ms: u64,
    error: String,
}

struct Inner {
    queue: VecDeque<Job>,
    running: Option<Running>,
    info: Info,
    outbox: Option<Outbox>,
    started: bool,
}

struct Worker {
    inner: Mutex<Inner>,
    wake: Condvar,
}

fn worker() -> &'static Worker {
    static WORKER: OnceLock<Worker> = OnceLock::new();
    WORKER.get_or_init(|| Worker {
        inner: Mutex::new(Inner {
            queue: VecDeque::new(),
            running: None,
            info: Info {
                state: "empty",
                ..Info::default()
            },
            outbox: None,
            started: false,
        }),
        wake: Condvar::new(),
    })
}

fn status_json(inner: &Inner) -> Value {
    let info = &inner.info;
    json!({
        "state": info.state,
        "model": info.model,
        "device": info.device,
        "gpu": info.gpu,
        "flash_attn": info.flash_attn,
        "gpus": gpu::summary(),
        "threads": info.threads,
        "vad": info.vad,
        "multilingual": info.multilingual,
        "load_ms": info.load_ms,
        "error": info.error,
        "busy": inner.running.is_some(),
        "queued": inner.queue.len(),
        "cpu_supported": cpu_supported(),
        "whisper_cpp": whisper_rs::WHISPER_CPP_VERSION,
        "system_info": system_info(),
    })
}

fn set_info(info: Info) {
    let (payload, outbox) = {
        let mut inner = lock(&worker().inner);
        inner.info = info;
        (status_json(&inner), inner.outbox.clone())
    };
    if let Some(outbox) = outbox {
        outbox.event("whisper.status", &payload);
    }
}

/// Queues `job`, starting the thread on first use. Superseded previews are answered outside the lock.
fn enqueue(outbox: &Outbox, job: Job) {
    let w = worker();
    let mut dropped = Vec::new();
    let mut refused = None;
    let mut unserved = Vec::new();
    {
        let mut inner = lock(&w.inner);
        if inner.outbox.is_none() {
            inner.outbox = Some(outbox.clone());
        }
        if let Job::Transcribe { request, .. } = &job {
            let final_one = !request.preview;
            let mut kept = VecDeque::with_capacity(inner.queue.len() + 1);
            for queued in inner.queue.drain(..) {
                match queued {
                    Job::Transcribe { request, responder, .. } if request.preview => dropped.push(responder),
                    other => kept.push_back(other),
                }
            }
            inner.queue = kept;
            if final_one && let Some(running) = inner.running.as_mut().filter(|r| r.preview && r.aborted.is_none()) {
                running.aborted = Some("superseded by a newer transcription");
                ABORT.store(true, Ordering::Relaxed);
            }
        }
        // Loads count too: nothing may pile up without bound.
        if inner.queue.len() >= MAX_QUEUED {
            refused = Some(job);
        } else {
            inner.queue.push_back(job);
        }
        if !inner.started {
            let spawned = std::thread::Builder::new().name("whisper".into()).spawn(run);
            match spawned {
                Ok(_) => inner.started = true,
                Err(e) => {
                    log::error!("cannot start the `whisper` thread: {e}");
                    unserved.extend(inner.queue.drain(..));
                }
            }
        }
        w.wake.notify_one();
    }
    for responder in dropped {
        responder.err(MethodError::new(ErrorCode::Busy, "superseded by a newer transcription"));
    }
    if let Some(Job::Transcribe { responder, .. } | Job::Load { responder, .. } | Job::Devices { responder }) = refused
    {
        responder.err(MethodError::new(ErrorCode::Busy, "too many Whisper jobs are waiting"));
    }
    for job in unserved {
        let (Job::Transcribe { responder, .. } | Job::Load { responder, .. } | Job::Devices { responder }) = job;
        responder.err(MethodError::internal("the Whisper thread could not start"));
    }
}

fn run() {
    let w = worker();
    let mut model: Option<Model> = None;
    if gpu::runtime_present() {
        let _ = std::panic::catch_unwind(init_system_info);
    }
    loop {
        let job = {
            let mut inner = lock(&w.inner);
            while inner.queue.is_empty() {
                inner = w.wake.wait(inner).unwrap_or_else(PoisonError::into_inner);
            }
            let job = inner.queue.pop_front().expect("the queue is not empty");
            if let Job::Transcribe { id, request, .. } = &job {
                inner.running = Some(Running {
                    id: *id,
                    preview: request.preview,
                    aborted: None,
                });
            }
            ABORT.store(false, Ordering::Relaxed);
            job
        };
        match job {
            Job::Load { options, responder } => load(&mut model, options, responder),
            Job::Devices { responder } => {
                let runtime = gpu::runtime_present();
                let devices = if runtime { gpu::devices() } else { &[] };
                responder.ok(json!({
                    "backends": gpu::BACKENDS,
                    "runtime": runtime,
                    "devices": devices.iter().map(gpu::Device::to_json).collect::<Vec<_>>(),
                }));
            }
            Job::Transcribe { request, responder, .. } => {
                let outcome = std::panic::catch_unwind(AssertUnwindSafe(|| transcribe(model.as_mut(), &request)));
                let aborted = lock(&w.inner).running.take().and_then(|r| r.aborted);
                let outcome = match outcome {
                    Ok(Err(EngineError::Aborted)) | Ok(Ok(_)) if aborted.is_some() => {
                        Err(MethodError::new(ErrorCode::Busy, aborted.unwrap_or("cancelled")))
                    }
                    Ok(Ok(t)) => Ok(transcript_json(&t)),
                    Ok(Err(e)) => Err(engine_error(e)),
                    Err(_) => Err(MethodError::internal("the transcription failed")),
                };
                responder.reply(outcome);
            }
        }
    }
}

fn load(model: &mut Option<Model>, options: LoadOptions, responder: Responder) {
    if model.as_ref().is_some_and(|m| m.options == options) {
        let payload = status_json(&lock(&worker().inner));
        return responder.ok(json!({"already_loaded": true, "status": payload}));
    }
    if !cpu_supported() {
        return responder.err(MethodError::new(
            ErrorCode::Unavailable,
            "this CPU lacks the instructions the Whisper build needs (AVX2, FMA, F16C)",
        ));
    }
    if !gpu::runtime_present() {
        return responder.err(MethodError::new(ErrorCode::Unavailable, gpu::NO_RUNTIME));
    }
    let devices = gpu::devices();
    let on_gpu = match gpu::resolve(options.want, devices.len()) {
        Ok(on_gpu) => on_gpu,
        Err(message) => return responder.err(MethodError::new(ErrorCode::Unavailable, message)),
    };
    let device = if on_gpu { "gpu" } else { "cpu" };
    let gpu_index = on_gpu.then(|| gpu::preferred(devices));
    let gpu_name = gpu_index.map(|i| devices[i].description.clone()).unwrap_or_default();
    let name = model_name(&options.model_path);
    *model = None; // free the old model before loading the next one
    set_info(Info {
        state: "loading",
        model: name.clone(),
        device,
        gpu: gpu_name.clone(),
        threads: options.threads,
        vad: options.vad_model_path.is_some(),
        ..Info::default()
    });
    log::info!(
        "loading the Whisper model {name} on the {device} ({} threads)",
        options.threads
    );
    let loaded = std::panic::catch_unwind(AssertUnwindSafe(|| Model::load(options.clone(), gpu_index)))
        .unwrap_or_else(|_| Err("loading the model panicked".to_owned()));
    match loaded {
        Ok(m) => {
            log::info!("Whisper model {name} ready on the {device} in {} ms", m.load_ms);
            set_info(Info {
                state: "ready",
                model: name,
                device,
                gpu: gpu_name,
                flash_attn: m.flash_attn,
                threads: m.options.threads,
                vad: m.has_vad(),
                multilingual: m.multilingual,
                load_ms: m.load_ms,
                error: String::new(),
            });
            *model = Some(m);
            let payload = status_json(&lock(&worker().inner));
            responder.ok(json!({"already_loaded": false, "status": payload}));
        }
        Err(message) => {
            log::warn!("Whisper model {name} failed to load");
            set_info(Info {
                state: "failed",
                model: name,
                device,
                gpu: gpu_name,
                threads: options.threads,
                error: message.clone(),
                ..Info::default()
            });
            responder.err(MethodError::new(ErrorCode::Unavailable, message));
        }
    }
}

fn model_name(path: &Path) -> String {
    let stem = path
        .file_stem()
        .map(|s| s.to_string_lossy().into_owned())
        .unwrap_or_default();
    let name = stem.strip_prefix("ggml-").unwrap_or(&stem);
    name.chars().filter(|c| !c.is_control()).take(64).collect()
}

/// Reads the audio and transcribes it (the `whisper` thread).
fn transcribe(model: Option<&mut Model>, request: &Request) -> Result<Transcript, EngineError> {
    let Some(model) = model else {
        return Err(EngineError::NoModel);
    };
    match &request.source {
        Source::Clip { id, last } => {
            let audio =
                crate::audio::clip_audio(*id, *last).ok_or_else(|| EngineError::BadAudio(NO_CLIP.to_owned()))?;
            model.transcribe(audio.samples(), &request.languages, request.preview)
        }
        Source::Wav(path) => {
            let samples = read_wav(path)?;
            model.transcribe(&samples, &request.languages, request.preview)
        }
    }
}

const NO_MODEL: &str = "no Whisper model is loaded";
const NO_CLIP: &str = "no such clip";

/// Opens the file once and reads at most [`MAX_WAV_BYTES`] + 1 bytes of it (a regular file only: no pipes, no
/// devices), so a file that grows after a size check cannot make it read more.
fn read_wav(path: &Path) -> Result<Vec<f32>, EngineError> {
    use std::io::Read;
    let unreadable = |e: std::io::Error| EngineError::BadAudio(format!("cannot read the WAV file: {}", e.kind()));
    let file = std::fs::File::open(path).map_err(unreadable)?;
    if !file.metadata().map_err(unreadable)?.is_file() {
        return Err(EngineError::BadAudio("the WAV path is not a file".to_owned()));
    }
    let mut bytes = Vec::new();
    file.take(MAX_WAV_BYTES + 1)
        .read_to_end(&mut bytes)
        .map_err(unreadable)?;
    if bytes.len() as u64 > MAX_WAV_BYTES {
        return Err(EngineError::TooLong);
    }
    wav::read(&bytes, engine::MAX_SAMPLES).map_err(|e| match e {
        wav::WavError::TooLong => EngineError::TooLong,
        wav::WavError::Unsupported(why) => EngineError::BadAudio(format!("unsupported WAV file: {why}")),
    })
}

fn engine_error(e: EngineError) -> MethodError {
    match e {
        EngineError::TooLong => MethodError::bad_request(engine::TOO_LONG),
        EngineError::Aborted => MethodError::new(ErrorCode::Busy, "cancelled"),
        EngineError::NoModel => MethodError::new(ErrorCode::Unavailable, NO_MODEL),
        EngineError::BadAudio(m) => MethodError::bad_request(m),
        EngineError::Failed(m) => MethodError::internal(m),
    }
}

fn transcript_json(t: &Transcript) -> Value {
    let candidates: serde_json::Map<String, Value> =
        t.candidates.iter().map(|(code, p)| (code.clone(), json!(p))).collect();
    json!({
        "text": t.text,
        "language": t.language,
        "confidence": t.confidence,
        "segments": t.segments.iter().map(|s| json!({
            "start_ms": s.start_ms,
            "end_ms": s.end_ms,
            "text": s.text,
            "no_speech": s.no_speech,
        })).collect::<Vec<_>>(),
        "candidates": candidates,
        "beam": t.beam,
        "timings": {
            "audio_ms": t.timings.audio_ms,
            "speech_ms": t.timings.speech_ms,
            "vad_ms": t.timings.vad_ms,
            "detect_ms": t.timings.detect_ms,
            "decode_ms": t.timings.decode_ms,
            "total_ms": t.timings.total_ms,
        },
    })
}

/// Cancels the transcription with request id `id` (or every one): waiting ones are answered `busy` "cancelled"
/// here, a running one is aborted and answers the same. Returns how many were cancelled.
fn cancel(id: Option<u64>) -> usize {
    let w = worker();
    let mut removed = Vec::new();
    let mut count = 0;
    {
        let mut inner = lock(&w.inner);
        let matches = |job_id: u64| id.is_none_or(|wanted| wanted == job_id);
        let mut kept = VecDeque::with_capacity(inner.queue.len());
        for job in inner.queue.drain(..) {
            match job {
                Job::Transcribe {
                    id: job_id, responder, ..
                } if matches(job_id) => removed.push(responder),
                other => kept.push_back(other),
            }
        }
        inner.queue = kept;
        if let Some(running) = inner.running.as_mut().filter(|r| matches(r.id) && r.aborted.is_none()) {
            running.aborted = Some("cancelled");
            ABORT.store(true, Ordering::Relaxed);
            count += 1;
        }
    }
    count += removed.len();
    for responder in removed {
        responder.err(MethodError::new(ErrorCode::Busy, "cancelled"));
    }
    count
}

pub fn register(registry: &mut Registry) {
    // A GPU build without its GPU runtime (no Vulkan loader: no GPU driver) cannot touch ggml at all.
    if cpu_supported() && gpu::runtime_present() {
        registry.feature("whisper");
    }
    registry.deferred("whisper.load", |ctx, params, responder| {
        match parse_params::<LoadParams>(params).and_then(load_options) {
            Ok(options) => enqueue(ctx.outbox(), Job::Load { options, responder }),
            Err(e) => responder.err(e),
        }
    });
    registry.deferred("whisper.transcribe", |ctx, params, responder| {
        match parse_params::<TranscribeParams>(params).and_then(request) {
            Ok(request) => {
                let id = responder.id();
                enqueue(ctx.outbox(), Job::Transcribe { id, request, responder });
            }
            Err(e) => responder.err(e),
        }
    });
    registry.deferred("whisper.devices", |ctx, params, responder| {
        match parse_params::<NoParams>(params) {
            Ok(_) => enqueue(ctx.outbox(), Job::Devices { responder }),
            Err(e) => responder.err(e),
        }
    });
    registry.method("whisper.cancel", |_, params| {
        let p: CancelParams = parse_params(params)?;
        Ok(json!({"cancelled": cancel(p.id)}))
    });
    registry.method("whisper.status", |_, params| {
        parse_params::<NoParams>(params)?;
        Ok(status_json(&lock(&worker().inner)))
    });
}
