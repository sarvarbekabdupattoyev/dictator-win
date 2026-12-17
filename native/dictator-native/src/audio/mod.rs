//! The `audio` namespace: microphone capture in the helper, a port of `dictation/audio.py` + `audio_core.py`
//! (study 05 §3.3, §5.2).
//!
//! One `audio` thread reads WASAPI ([`capture`]), resamples to 16 kHz mono ([`resample`]) and feeds the [`Engine`]
//! (ring, clip recorder, level throttle). Audio never goes through the pipe: clips stay in the helper and are
//! referenced by id; `audio.clip_save` writes one as a WAV file at a path Python chose (the way T06 and external
//! engines get audio).
//!
//! Methods: `audio.devices`, `audio.start`, `audio.stop`, `audio.status`, `audio.reset`, `audio.clip_begin`,
//! `audio.clip_finish`, `audio.clip_expire`, `audio.clip_cancel`, `audio.clip_release`, `audio.clip_save`.
//! Events: `audio.level` (about 20 Hz), `audio.clip` (a clip finished or failed), `audio.device_lost`.

pub mod capture;
pub mod core;
pub mod engine;
pub mod resample;

use std::collections::{BTreeMap, VecDeque};
use std::io::Write;
use std::sync::{Arc, Mutex, MutexGuard, OnceLock, PoisonError};

use serde::Deserialize;
use serde_json::{Value, json};

use self::capture::{Capture, CaptureError, DeviceInfo};
use self::core::{Clip, ClipEvent, ClipStats, Levels, wav_bytes};
use self::engine::{Engine, Level};
use crate::clock;
use crate::dispatch::Registry;
use crate::outbox::Outbox;
use crate::protocol::{ErrorCode, MethodError, NoParams, parse_params};

/// Finished clips the helper keeps for `clip_save` (the oldest are dropped beyond either limit).
const MAX_CLIPS: usize = 8;
const MAX_CLIP_BYTES: usize = 256 * 1024 * 1024;
/// The longest WAV `clip_save` writes: 15 minutes (the dictation limit) plus slack.
const MAX_SAVE_SAMPLES: usize = 16 * 60 * 16_000;

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}

#[derive(Default)]
struct Clips {
    map: BTreeMap<u64, Arc<Clip>>,
    order: VecDeque<u64>,
    bytes: usize,
}

impl Clips {
    fn insert(&mut self, clip: Clip) {
        self.remove(clip.id);
        self.bytes += clip.samples.len() * 4;
        self.order.push_back(clip.id);
        self.map.insert(clip.id, Arc::new(clip));
        while self.map.len() > MAX_CLIPS || self.bytes > MAX_CLIP_BYTES {
            let Some(oldest) = self.order.front().copied() else {
                break;
            };
            if self.map.len() == 1 {
                break; // never drop the clip just stored
            }
            self.remove(oldest);
        }
    }

    fn remove(&mut self, id: u64) {
        if let Some(clip) = self.map.remove(&id) {
            self.bytes -= clip.samples.len() * 4;
        }
        self.order.retain(|&i| i != id);
    }
}

struct State {
    engine: Mutex<Engine>,
    clips: Mutex<Clips>,
    capture: Mutex<Option<Capture>>,
    /// The open device, readable without waiting for a start or stop in progress.
    current: Mutex<Option<DeviceInfo>>,
}

fn state() -> &'static State {
    static STATE: OnceLock<State> = OnceLock::new();
    STATE.get_or_init(|| State {
        engine: Mutex::new(Engine::new()),
        clips: Mutex::new(Clips::default()),
        capture: Mutex::new(None),
        current: Mutex::new(None),
    })
}

// ---- JSON -------------------------------------------------------------------------------------------------------

fn device_json(d: &DeviceInfo) -> Value {
    json!({
        "id": d.id,
        "name": d.name,
        "channels": d.channels,
        "rate": d.rate,
        "default": d.default,
        "bluetooth": d.bluetooth(),
    })
}

fn level_json(l: &Level) -> Value {
    json!({
        "rms": l.rms,
        "peak": l.peak,
        "rms_dbfs": Levels::dbfs(l.rms),
        "peak_dbfs": Levels::dbfs(l.peak),
        "start": l.start,
        "at": l.at,
    })
}

fn finished_json(clip: &Clip, stats: &ClipStats) -> Value {
    json!({
        "kind": "finished",
        "id": clip.id,
        "start": clip.start,
        "samples": stats.samples,
        "tail_samples": clip.tail_samples,
        "duration_ns": core::nanoseconds_for(stats.samples),
        "loudest_dbfs": stats.loudest_dbfs,
        "voiced_seconds": stats.voiced_seconds,
    })
}

/// Stores finished clips (statistics computed here, off the engine lock) and returns the `audio.clip` payloads.
/// `Samples` events are not forwarded: the audio stays in the helper.
fn publish(events: Vec<ClipEvent>) -> Vec<Value> {
    let mut out = Vec::new();
    for event in events {
        match event {
            ClipEvent::Samples { .. } => {}
            ClipEvent::Failed { id } => out.push(json!({"kind": "failed", "id": id})),
            ClipEvent::Finished { clip, .. } => {
                let stats = clip.stats();
                let payload = finished_json(&clip, &stats);
                lock(&state().clips).insert(clip);
                out.push(payload);
            }
        }
    }
    out
}

fn block_handler(outbox: Outbox) -> impl FnMut(capture::Block<'_>) + Send + 'static {
    move |block| {
        let processed = lock(&state().engine).block(block.samples, block.end, block.silent);
        if let Some(gap) = processed.logged_gap_ms {
            log::warn!("microphone gap of {gap} ms");
        }
        if let Some(level) = &processed.level {
            outbox.event("audio.level", &level_json(level));
        }
        for payload in publish(processed.clips) {
            outbox.event("audio.clip", &payload);
        }
    }
}

// ---- params -----------------------------------------------------------------------------------------------------

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct StartParams {
    #[serde(default)]
    device: Option<String>,
    #[serde(default = "yes")]
    avoid_bluetooth: bool,
}

fn yes() -> bool {
    true
}

fn clip_id(id: u64) -> Result<u64, MethodError> {
    if id == 0 {
        return Err(MethodError::bad_request("a clip id is a positive integer"));
    }
    Ok(id)
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct IdParams {
    id: u64,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct BeginParams {
    id: u64,
    from_time: u64,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct FinishParams {
    id: u64,
    released_at: u64,
    through: u64,
    deadline: u64,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct ExpireParams {
    now: u64,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct SaveParams {
    id: u64,
    /// Absolute path of a `.wav` that does not exist yet (Python picks a random name in its tmp folder).
    path: String,
    /// Only the newest N samples (a live preview needs the last seconds, not the whole clip).
    #[serde(default)]
    last_samples: Option<usize>,
}

fn capture_error(e: CaptureError) -> MethodError {
    match e {
        CaptureError::Unavailable(m) => MethodError::new(ErrorCode::Unavailable, m),
        CaptureError::Denied(m) => MethodError::new(ErrorCode::Denied, m),
    }
}

/// Runs `work` on its own short-lived thread and answers with its outcome (the reader thread must not wait for COM,
/// devices or disks).
fn offload<F>(name: &str, responder: crate::dispatch::Responder, work: F)
where
    F: FnOnce() -> Result<Value, MethodError> + Send + 'static,
{
    // A failed spawn drops the closure and the responder with it: the responder answers `internal`.
    let spawned = std::thread::Builder::new()
        .name(name.into())
        .spawn(move || responder.reply(work()));
    if let Err(e) = spawned {
        log::error!("cannot start the `{name}` thread: {e}");
    }
}

// ---- methods ----------------------------------------------------------------------------------------------------

fn start(outbox: Outbox, params: &StartParams) -> Result<Value, MethodError> {
    let st = state();
    let mut slot = lock(&st.capture);
    if let Some(open) = slot.as_ref() {
        if open.running() {
            return Ok(json!({"device": device_json(&open.device), "reason": open.reason, "already_open": true}));
        }
        *slot = None; // lost earlier: reopen
    }
    lock(&st.engine).opened();
    let lost_outbox = outbox.clone();
    let opened = capture::start(
        params.device.clone(),
        params.avoid_bluetooth,
        block_handler(outbox),
        move |message| {
            *lock(&state().current) = None;
            log::warn!("microphone lost: {message}");
            lost_outbox.event("audio.device_lost", &json!({"message": message}));
        },
    )
    .map_err(capture_error)?;
    let reply = json!({
        "device": device_json(&opened.device),
        "reason": opened.reason,
        "at": clock::now_ns(),
        "already_open": false,
    });
    log::info!(
        "microphone opened: {} Hz, {} channel(s) ({})",
        opened.device.rate,
        opened.device.channels,
        opened.reason
    );
    *lock(&st.current) = Some(opened.device.clone());
    *slot = Some(opened);
    Ok(reply)
}

fn stop() -> Value {
    let st = state();
    let taken = lock(&st.capture).take();
    if let Some(mut capture) = taken {
        capture.stop();
    }
    *lock(&st.current) = None;
    json!({})
}

fn status() -> Value {
    let st = state();
    let engine = lock(&st.engine);
    let clips = lock(&st.clips);
    json!({
        "running": lock(&st.current).is_some(),
        "device": lock(&st.current).as_ref().map(device_json),
        "blocks": engine.blocks,
        "zero_blocks": engine.zero_blocks,
        "ring_samples": engine.recorder.ring().count(),
        "active_clips": engine.recorder.active_ids(),
        "kept_clips": clips.map.keys().copied().collect::<Vec<_>>(),
    })
}

/// Writes clip `id` (kept, or still being recorded) as a 16-bit WAV at `params.path`.
fn save(params: &SaveParams) -> Result<Value, MethodError> {
    let Some(path) = crate::paths::local_path(&params.path, Some("wav")) else {
        return Err(MethodError::bad_request("`path` must be a local absolute .wav path"));
    };
    let too_long = || MethodError::bad_request("the clip is too long");
    let st = state();
    let kept = lock(&st.clips).map.get(&params.id).cloned();
    let samples: Vec<f32> = if let Some(clip) = kept {
        let wanted = take_last(&clip.samples, params.last_samples);
        if wanted.len() > MAX_SAVE_SAMPLES {
            return Err(too_long());
        }
        wanted.to_vec()
    } else {
        let engine = lock(&st.engine);
        let active = engine.recorder.samples(params.id);
        if active.is_empty() && engine.recorder.start_of(params.id).is_none() {
            return Err(MethodError::bad_request("no such clip"));
        }
        let wanted = take_last(active, params.last_samples);
        if wanted.len() > MAX_SAVE_SAMPLES {
            return Err(too_long());
        }
        wanted.to_vec()
    };
    let bytes = wav_bytes(&samples, 16_000);
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&path)
        .map_err(|e| {
            MethodError::new(
                ErrorCode::Unavailable,
                format!("cannot create the WAV file: {}", e.kind()),
            )
        })?;
    let written = file.write_all(&bytes).and_then(|()| file.flush());
    if let Err(e) = written {
        drop(file);
        let _ = std::fs::remove_file(&path);
        return Err(MethodError::new(
            ErrorCode::Unavailable,
            format!("cannot write the WAV file: {}", e.kind()),
        ));
    }
    Ok(json!({"samples": samples.len(), "bytes": bytes.len()}))
}

/// A clip's audio for another namespace (the `whisper` thread): a kept clip is shared, not copied; one still being
/// recorded is copied out under the engine lock.
#[derive(Debug)]
pub enum ClipAudio {
    Kept(Arc<Clip>, usize),
    Recording(Vec<f32>),
}

impl ClipAudio {
    pub fn samples(&self) -> &[f32] {
        match self {
            ClipAudio::Kept(clip, from) => &clip.samples[*from..],
            ClipAudio::Recording(samples) => samples,
        }
    }
}

/// Clip `id` (kept, or still being recorded), only its newest `last` samples when given; `None` when there is no
/// such clip.
pub fn clip_audio(id: u64, last: Option<usize>) -> Option<ClipAudio> {
    let st = state();
    if let Some(clip) = lock(&st.clips).map.get(&id).cloned() {
        let from = clip.samples.len() - take_last(&clip.samples, last).len();
        return Some(ClipAudio::Kept(clip, from));
    }
    let engine = lock(&st.engine);
    engine.recorder.start_of(id)?;
    Some(ClipAudio::Recording(
        take_last(engine.recorder.samples(id), last).to_vec(),
    ))
}

fn take_last(samples: &[f32], last: Option<usize>) -> &[f32] {
    match last {
        Some(n) => &samples[samples.len().saturating_sub(n)..],
        None => samples,
    }
}

pub fn register(registry: &mut Registry) {
    registry.feature("audio");
    registry.deferred("audio.devices", |_, params, responder| {
        if let Err(e) = parse_params::<NoParams>(params) {
            return responder.err(e);
        }
        offload("audio-devices", responder, || {
            capture::com().map_err(capture_error)?;
            let devices = capture::list_devices().map_err(capture_error)?;
            Ok(json!({"devices": devices.iter().map(device_json).collect::<Vec<_>>()}))
        });
    });
    registry.deferred("audio.start", |ctx, params, responder| {
        match parse_params::<StartParams>(params) {
            Ok(p) => {
                let outbox = ctx.outbox().clone();
                offload("audio-start", responder, move || start(outbox, &p));
            }
            Err(e) => responder.err(e),
        }
    });
    registry.deferred("audio.stop", |_, params, responder| {
        match parse_params::<NoParams>(params) {
            Ok(NoParams {}) => offload("audio-stop", responder, || Ok(stop())),
            Err(e) => responder.err(e),
        }
    });
    registry.method("audio.status", |_, params| {
        parse_params::<NoParams>(params)?;
        Ok(status())
    });
    registry.method("audio.reset", |_, params| {
        parse_params::<NoParams>(params)?;
        lock(&state().engine).recorder.reset();
        Ok(json!({}))
    });
    registry.method("audio.clip_begin", |_, params| {
        let p: BeginParams = parse_params(params)?;
        let id = clip_id(p.id)?;
        let st = state();
        lock(&st.clips).remove(id);
        let mut engine = lock(&st.engine);
        let samples = engine.recorder.begin(id, p.from_time);
        let start = engine.recorder.start_of(id).unwrap_or(p.from_time);
        Ok(json!({"start": start, "samples": samples}))
    });
    registry.deferred("audio.clip_finish", |_, params, responder| {
        let p: FinishParams = match parse_params(params) {
            Ok(p) => p,
            Err(e) => return responder.err(e),
        };
        if let Err(e) = clip_id(p.id) {
            return responder.err(e);
        }
        let event = lock(&state().engine)
            .recorder
            .finish(p.id, p.released_at, p.through, p.deadline);
        // Statistics over a long clip take a moment: not on the reader thread.
        offload("audio-finish", responder, move || {
            let mut payloads = publish(event.into_iter().collect());
            Ok(json!({"event": payloads.pop()}))
        });
    });
    registry.deferred("audio.clip_expire", |_, params, responder| {
        let p: ExpireParams = match parse_params(params) {
            Ok(p) => p,
            Err(e) => return responder.err(e),
        };
        let events = lock(&state().engine).recorder.expire(p.now);
        offload("audio-expire", responder, move || {
            Ok(json!({"events": publish(events)}))
        });
    });
    registry.method("audio.clip_cancel", |_, params| {
        let p: IdParams = parse_params(params)?;
        lock(&state().engine).recorder.cancel(clip_id(p.id)?);
        Ok(json!({}))
    });
    registry.method("audio.clip_release", |_, params| {
        let p: IdParams = parse_params(params)?;
        lock(&state().clips).remove(clip_id(p.id)?);
        Ok(json!({}))
    });
    registry.deferred("audio.clip_save", |_, params, responder| {
        match parse_params::<SaveParams>(params) {
            Ok(p) => offload("audio-save", responder, move || save(&p)),
            Err(e) => responder.err(e),
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn kept_clips_are_bounded_and_the_newest_always_stays() {
        let mut clips = Clips::default();
        for id in 1..=12_u64 {
            clips.insert(Clip {
                id,
                start: 0,
                samples: vec![0.0; 100],
                tail_samples: 0,
            });
        }
        assert_eq!(clips.map.len(), MAX_CLIPS);
        assert!(clips.map.contains_key(&12) && !clips.map.contains_key(&1));
        assert_eq!(clips.bytes, MAX_CLIPS * 400);
        let mut one = Clips::default();
        one.insert(Clip {
            id: 1,
            start: 0,
            samples: vec![0.0; MAX_CLIP_BYTES / 4 + 10],
            tail_samples: 0,
        });
        assert!(one.map.contains_key(&1));
        one.remove(1);
        assert_eq!(one.bytes, 0);
    }

    #[test]
    fn take_last_keeps_the_newest_samples() {
        let x = [1.0, 2.0, 3.0, 4.0];
        assert_eq!(take_last(&x, None), &x);
        assert_eq!(take_last(&x, Some(2)), &[3.0, 4.0]);
        assert_eq!(take_last(&x, Some(10)), &x);
    }

    #[test]
    fn a_clip_id_of_zero_is_refused() {
        assert!(clip_id(0).is_err());
        assert_eq!(clip_id(5).unwrap(), 5);
    }
}
