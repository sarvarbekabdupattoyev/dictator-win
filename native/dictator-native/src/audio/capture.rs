//! WASAPI shared-mode capture (crate `wasapi`): device choice and one capture thread per open microphone.
//!
//! The thread owns every COM object (they are created and dropped on it). It reads the device's own mix format as
//! `f32` (shared mode, event driven), downmixes and resamples to 16 kHz mono ([`super::resample::Pipeline`]) and
//! hands each block to a callback with the time of its end on the `perf_counter_ns` clock. A failing read, or no
//! packet for [`SILENCE_LIMIT`], means the device is gone: the callback `on_lost` runs once and the thread ends.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc;
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use wasapi::{DeviceEnumerator, Direction, SampleType, StreamMode, WasapiError, WaveFormat, initialize_mta};

use super::resample::Pipeline;
use crate::clock;

/// Names Python's `BLUETOOTH_HINTS` treats as a Bluetooth headset (their hands-free profile degrades playback).
const BLUETOOTH_HINTS: [&str; 7] = [
    "hands-free",
    "handsfree",
    "bluetooth",
    "bthhfenum",
    "bthenum",
    "airpods",
    "headset",
];
/// How long the capture thread waits for a packet event before it checks the stop flag.
const WAIT_MS: u32 = 100;
/// A device that sends no packet for this long is treated as gone (a working endpoint delivers every ~10 ms).
const SILENCE_LIMIT: Duration = Duration::from_secs(3);
const OPEN_TIMEOUT: Duration = Duration::from_secs(8);
/// `E_ACCESSDENIED`: Windows' microphone privacy switch can refuse a stream this way.
const E_ACCESSDENIED: i32 = 0x8007_0005_u32 as i32;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DeviceInfo {
    pub id: String,
    pub name: String,
    pub channels: u16,
    pub rate: u32,
    pub default: bool,
}

impl DeviceInfo {
    pub fn bluetooth(&self) -> bool {
        let lowered = self.name.to_lowercase();
        BLUETOOTH_HINTS.iter().any(|hint| lowered.contains(hint))
    }
}

#[derive(Debug)]
pub enum CaptureError {
    /// No such device, a format that cannot be opened, COM trouble.
    Unavailable(String),
    /// Windows refused (privacy switch).
    Denied(String),
}

impl CaptureError {
    fn from_wasapi(context: &str, e: &WasapiError) -> Self {
        let message = format!("{context}: {e}");
        match e {
            WasapiError::Windows(w) if w.code().0 == E_ACCESSDENIED => Self::Denied(message),
            _ => Self::Unavailable(message),
        }
    }
}

impl std::fmt::Display for CaptureError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Unavailable(m) | Self::Denied(m) => f.write_str(m),
        }
    }
}

/// `DictationInputDevice.pick` (Python `pick_device`): the preferred device (exact name, then a name that contains
/// it, then an endpoint id), else the system default; a Bluetooth default is replaced by the first wired input when
/// `avoid_bluetooth`. Returns the index and why.
pub fn pick(devices: &[DeviceInfo], preferred: Option<&str>, avoid_bluetooth: bool) -> Option<(usize, &'static str)> {
    if devices.is_empty() {
        return None;
    }
    if let Some(wanted) = preferred.map(str::trim).filter(|p| !p.is_empty()) {
        let lowered = wanted.to_lowercase();
        let found = devices
            .iter()
            .position(|d| d.name == wanted)
            .or_else(|| devices.iter().position(|d| d.id == wanted))
            .or_else(|| devices.iter().position(|d| d.name.to_lowercase().contains(&lowered)));
        if let Some(i) = found {
            return Some((i, "picked"));
        }
    }
    let default = devices.iter().position(|d| d.default).unwrap_or(0);
    if avoid_bluetooth
        && devices[default].bluetooth()
        && let Some(i) = devices.iter().position(|d| !d.bluetooth())
    {
        return Some((i, "avoids the Bluetooth headset microphone"));
    }
    Some((
        default,
        if devices[default].default {
            "system default"
        } else {
            "first input"
        },
    ))
}

fn mix_format_of(device: &wasapi::Device) -> Result<(u16, u32), WasapiError> {
    let client = device.get_iaudioclient()?;
    let format = client.get_mixformat()?;
    Ok((format.get_nchannels(), format.get_samplespersec()))
}

/// The active capture endpoints. Call on a thread that has COM initialised ([`com`]).
pub fn list_devices() -> Result<Vec<DeviceInfo>, CaptureError> {
    let wrap = |context: &str| {
        let context = context.to_owned();
        move |e: WasapiError| CaptureError::from_wasapi(&context, &e)
    };
    let enumerator = DeviceEnumerator::new().map_err(wrap("device enumerator"))?;
    let default_id = enumerator
        .get_default_device(Direction::Capture)
        .and_then(|d| d.get_id())
        .ok();
    let collection = enumerator
        .get_device_collection(Direction::Capture)
        .map_err(wrap("device list"))?;
    let mut out = Vec::new();
    for device in &collection {
        let Ok(device) = device else { continue };
        let (Ok(id), Ok(name)) = (device.get_id(), device.get_friendlyname()) else {
            continue;
        };
        // A device whose mix format cannot be read cannot be opened either.
        let Ok((channels, rate)) = mix_format_of(&device) else {
            continue;
        };
        out.push(DeviceInfo {
            default: default_id.as_deref() == Some(id.as_str()),
            id,
            name,
            channels,
            rate,
        });
    }
    Ok(out)
}

/// Initialises COM for this thread (multi-threaded apartment).
pub fn com() -> Result<(), CaptureError> {
    let hr = initialize_mta();
    if hr.is_err() {
        return Err(CaptureError::Unavailable(format!("COM initialisation failed: {hr:?}")));
    }
    Ok(())
}

/// What the capture callback receives.
#[derive(Debug)]
pub struct Block<'a> {
    /// 16 kHz mono samples.
    pub samples: &'a [f32],
    /// Time of the newest sample on the `perf_counter_ns` clock.
    pub end: u64,
    /// The device delivered nothing but zeros in this packet (a silent packet, or all-zero data).
    pub silent: bool,
}

/// A running capture. Dropping it (or [`Capture::stop`]) stops the thread and waits for it.
#[derive(Debug)]
pub struct Capture {
    stop: Arc<AtomicBool>,
    join: Option<JoinHandle<()>>,
    pub device: DeviceInfo,
    pub reason: &'static str,
}

impl Capture {
    pub fn stop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(join) = self.join.take() {
            let _ = join.join();
        }
    }

    /// False once the thread has ended (stopped, or the device was lost).
    pub fn running(&self) -> bool {
        self.join.as_ref().is_some_and(|j| !j.is_finished())
    }
}

impl Drop for Capture {
    fn drop(&mut self) {
        self.stop();
    }
}

/// Opens the microphone on a new thread and starts delivering blocks to `on_block`. `on_lost` runs on that thread,
/// once, when the device stops delivering or fails; it is not called after [`Capture::stop`].
pub fn start<B, L>(
    preferred: Option<String>,
    avoid_bluetooth: bool,
    mut on_block: B,
    on_lost: L,
) -> Result<Capture, CaptureError>
where
    B: FnMut(Block<'_>) + Send + 'static,
    L: FnOnce(String) + Send + 'static,
{
    let stop = Arc::new(AtomicBool::new(false));
    let (ready_tx, ready_rx) = mpsc::channel::<Result<(DeviceInfo, &'static str), CaptureError>>();
    let thread_stop = Arc::clone(&stop);
    let join = thread::Builder::new()
        .name("audio".into())
        .spawn(move || {
            let outcome = run(&preferred, avoid_bluetooth, &thread_stop, &ready_tx, &mut on_block);
            if let Err(message) = outcome
                && !thread_stop.load(Ordering::SeqCst)
            {
                on_lost(message);
            }
        })
        .map_err(|e| CaptureError::Unavailable(format!("cannot start the audio thread: {e}")))?;
    match ready_rx.recv_timeout(OPEN_TIMEOUT) {
        Ok(Ok((device, reason))) => Ok(Capture {
            stop,
            join: Some(join),
            device,
            reason,
        }),
        Ok(Err(e)) => {
            let _ = join.join();
            Err(e)
        }
        Err(_) => {
            // Windows took too long to open the stream: leave the thread to end by itself.
            stop.store(true, Ordering::SeqCst);
            Err(CaptureError::Unavailable("opening the microphone timed out".into()))
        }
    }
}

type Ready = mpsc::Sender<Result<(DeviceInfo, &'static str), CaptureError>>;

/// Opens the stream and reads until stopped. `Err` = the device was lost (the message is journal-safe: no user text).
fn run(
    preferred: &Option<String>,
    avoid_bluetooth: bool,
    stop: &AtomicBool,
    ready: &Ready,
    on_block: &mut dyn FnMut(Block<'_>),
) -> Result<(), String> {
    let opened = match open(preferred.as_deref(), avoid_bluetooth) {
        Ok(opened) => opened,
        Err(e) => {
            let _ = ready.send(Err(e));
            return Ok(());
        }
    };
    let Opened {
        client,
        events,
        reader,
        device,
        reason,
        mut pipeline,
        bytes_per_frame,
        channels,
    } = opened;
    if ready.send(Ok((device, reason))).is_err() {
        return Ok(()); // nobody waits any more
    }
    let started = client.start_stream();
    if let Err(e) = started {
        return Err(format!("the stream did not start: {e}"));
    }
    let result = read_loop(
        stop,
        &events,
        &reader,
        &mut pipeline,
        bytes_per_frame,
        channels,
        on_block,
    );
    let _ = client.stop_stream();
    result
}

struct Opened {
    client: wasapi::AudioClient,
    events: wasapi::Handle,
    reader: wasapi::AudioCaptureClient,
    device: DeviceInfo,
    reason: &'static str,
    pipeline: Pipeline,
    bytes_per_frame: usize,
    channels: usize,
}

fn open(preferred: Option<&str>, avoid_bluetooth: bool) -> Result<Opened, CaptureError> {
    com()?;
    let devices = list_devices()?;
    let (index, reason) = pick(&devices, preferred, avoid_bluetooth)
        .ok_or_else(|| CaptureError::Unavailable("The microphone isn't available.".into()))?;
    let info = devices[index].clone();
    let wrap = |context: &'static str| move |e: WasapiError| CaptureError::from_wasapi(context, &e);
    let enumerator = DeviceEnumerator::new().map_err(wrap("device enumerator"))?;
    let device = enumerator.get_device(&info.id).map_err(wrap("opening the device"))?;
    let mut client = device.get_iaudioclient().map_err(wrap("audio client"))?;
    let mix = client.get_mixformat().map_err(wrap("mix format"))?;
    let (channels, rate) = (usize::from(mix.get_nchannels()), mix.get_samplespersec());
    // The engine's own rate and channel count, but always 32-bit float: `autoconvert` lets Windows convert when the
    // mix format is integer PCM.
    let format = WaveFormat::new(32, 32, SampleType::Float, rate as usize, channels, None);
    let (default_period, _min) = client.get_device_period().map_err(wrap("device period"))?;
    client
        .initialize_client(
            &format,
            Direction::Capture,
            StreamMode::EventsShared {
                autoconvert: true,
                buffer_duration_hns: default_period,
            },
            None,
        )
        .map_err(wrap("initialising the stream"))?;
    let events = client.set_get_eventhandle().map_err(wrap("event handle"))?;
    let reader = client.get_audiocaptureclient().map_err(wrap("capture client"))?;
    let pipeline = Pipeline::new(rate, channels).map_err(|e| CaptureError::Unavailable(e.to_string()))?;
    Ok(Opened {
        client,
        events,
        reader,
        device: info,
        reason,
        pipeline,
        bytes_per_frame: channels * 4,
        channels,
    })
}

fn read_loop(
    stop: &AtomicBool,
    events: &wasapi::Handle,
    reader: &wasapi::AudioCaptureClient,
    pipeline: &mut Pipeline,
    bytes_per_frame: usize,
    channels: usize,
    on_block: &mut dyn FnMut(Block<'_>),
) -> Result<(), String> {
    let mut raw: Vec<u8> = Vec::new();
    let mut interleaved: Vec<f32> = Vec::new();
    let mut mono: Vec<f32> = Vec::new();
    let mut last_packet = Instant::now();
    while !stop.load(Ordering::SeqCst) {
        if events.wait_for_event(WAIT_MS).is_err() {
            if last_packet.elapsed() > SILENCE_LIMIT {
                return Err("the microphone stopped delivering audio".into());
            }
            continue;
        }
        loop {
            let frames = match reader.get_next_packet_size() {
                Ok(Some(0)) => break,
                Ok(Some(n)) => n as usize,
                Ok(None) => break,
                Err(e) => return Err(format!("reading the microphone failed: {e}")),
            };
            raw.resize(frames * bytes_per_frame, 0);
            let (read, info) = reader
                .read_from_device(&mut raw)
                .map_err(|e| format!("reading the microphone failed: {e}"))?;
            last_packet = Instant::now();
            let read = read as usize;
            if read == 0 {
                break;
            }
            interleaved.clear();
            #[allow(clippy::chunks_exact_to_as_chunks)] // a runtime-sized byte slice, not a fixed array
            interleaved.extend(
                raw[..read * bytes_per_frame]
                    .chunks_exact(4)
                    .map(|b| f32::from_le_bytes([b[0], b[1], b[2], b[3]])),
            );
            let silent = info.flags.silent || interleaved.iter().all(|&v| v == 0.0);
            mono.clear();
            if let Err(e) = pipeline.push(&interleaved, &mut mono) {
                return Err(format!("resampling failed: {e}"));
            }
            if mono.is_empty() {
                continue;
            }
            // The newest output sample is `lag` older than "now" (input held back + filter delay).
            let end = clock::now_ns().saturating_sub(pipeline.lag_ns());
            on_block(Block {
                samples: &mono,
                end,
                silent,
            });
            let _ = channels;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn device(name: &str, default: bool) -> DeviceInfo {
        DeviceInfo {
            id: format!("{{id-{name}}}"),
            name: name.into(),
            channels: 2,
            rate: 48_000,
            default,
        }
    }

    #[test]
    fn the_default_is_picked_when_nothing_is_preferred() {
        let devices = [device("Array", false), device("Webcam", true)];
        assert_eq!(pick(&devices, None, true), Some((1, "system default")));
        assert_eq!(pick(&devices, Some("  "), true), Some((1, "system default")));
        assert_eq!(pick(&[], None, true), None);
    }

    #[test]
    fn a_preferred_name_wins_exact_then_partial_then_by_id() {
        let devices = [
            device("Mic (USB Audio)", true),
            device("Mic (Array)", false),
            device("Mic", false),
        ];
        assert_eq!(pick(&devices, Some("Mic"), true), Some((2, "picked")));
        assert_eq!(pick(&devices, Some("array"), true), Some((1, "picked")));
        assert_eq!(pick(&devices, Some("{id-Mic (Array)}"), true), Some((1, "picked")));
        assert_eq!(
            pick(&devices, Some("nothing like it"), true),
            Some((0, "system default"))
        );
    }

    #[test]
    fn a_bluetooth_default_is_replaced_by_a_wired_input() {
        let devices = [
            device("Headset (AirPods Pro) Hands-Free", true),
            device("Mic (Array)", false),
        ];
        assert_eq!(
            pick(&devices, None, true),
            Some((1, "avoids the Bluetooth headset microphone"))
        );
        assert_eq!(pick(&devices, None, false), Some((0, "system default")));
        let only = [device("Bluetooth Headset", true)];
        assert_eq!(pick(&only, None, true), Some((0, "system default")));
    }
}
