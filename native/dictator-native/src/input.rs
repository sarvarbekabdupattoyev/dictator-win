//! The `input` namespace: `SendInput` for key chords and Unicode text, and the modifier checks the paster makes
//! before it sends Ctrl+V.
//!
//! Ports of `dictation/win/inject.py` and the send half of `winctl/uia.py`. Every event carries a marker in
//! `dwExtraInfo` so the keyboard hook (here or in Python) never mistakes it for the user's: `voice` (dictation) or
//! `agent` (desktop control). The helper refuses to type while the session is locked (keys would land in the lock
//! screen's password box). *Which* window gets the keys is Python's decision (the pinned-window guard runs there,
//! before each call).

use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

use serde::Deserialize;
use serde_json::{Value, json};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBD_EVENT_FLAGS, KEYBDINPUT, KEYEVENTF_EXTENDEDKEY,
    KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, SendInput, VIRTUAL_KEY,
};

use crate::dispatch::Registry;
use crate::keys::{self, KeyEvent, TextStyle};
use crate::protocol::{ErrorCode, MethodError, NoParams, parse_params};
use crate::window::session_locked;

/// "VOICE": `dwExtraInfo` of every event dictation injects (`dictation/win/api.py` `MARKER`).
pub const VOICE_MARKER: usize = 0x0056_4F49_4345;
/// "AGENT": `dwExtraInfo` of the desktop-control tools' events (`winctl/uia.py` `AGENT_INPUT_MARKER`).
pub const AGENT_MARKER: usize = 0x41_4745_4E54;

/// Bumped by `input.halt`: the user pressed Esc twice or took the PC back (`winctl/interrupt.py`). An agent send
/// in progress (`uia.run` type/press) stops before its next batch of keys.
static HALTS: AtomicU64 = AtomicU64::new(0);

/// Records a halt; returns how many there were.
pub fn halt() -> u64 {
    HALTS.fetch_add(1, Ordering::SeqCst) + 1
}

/// How many halts there were; a guarded send compares it with the count it started with.
pub fn halts() -> u64 {
    HALTS.load(Ordering::SeqCst)
}

/// Longest text one call types. Dictated text and agent typing are far shorter; this only bounds a runaway call.
const MAX_TEXT_CHARS: usize = 100_000;
const MODIFIER_LIMIT_MAX_MS: u64 = 5_000;
const LOCKED: &str = "the PC is locked, so keyboard input is off (keys would go to the lock screen)";

const MODIFIER_KEYS: [u16; 8] = [0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C];
/// Alt held turns Ctrl+V into AltGr+V, Win held opens the clipboard history.
const RISKY_MODIFIER_KEYS: [u16; 4] = [0xA4, 0xA5, 0x5B, 0x5C];

#[derive(Clone, Copy, Debug, Default, Deserialize, Eq, PartialEq)]
#[serde(rename_all = "lowercase")]
pub enum Source {
    Voice,
    #[default]
    Agent,
}

impl Source {
    fn marker(self) -> usize {
        match self {
            Self::Voice => VOICE_MARKER,
            Self::Agent => AGENT_MARKER,
        }
    }

    fn style(self) -> TextStyle {
        match self {
            Self::Voice => TextStyle::Voice,
            Self::Agent => TextStyle::Agent,
        }
    }
}

fn to_input(event: &KeyEvent, marker: usize) -> INPUT {
    let mut flags = KEYBD_EVENT_FLAGS(0);
    if event.up {
        flags |= KEYEVENTF_KEYUP;
    }
    if event.unicode {
        flags |= KEYEVENTF_UNICODE;
    }
    if event.extended {
        flags |= KEYEVENTF_EXTENDEDKEY;
    }
    INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 {
            ki: KEYBDINPUT {
                wVk: VIRTUAL_KEY(event.vk),
                wScan: event.scan,
                dwFlags: flags,
                time: 0,
                dwExtraInfo: marker,
            },
        },
    }
}

fn ensure_unlocked() -> Result<(), MethodError> {
    if session_locked() == Some(true) {
        return Err(MethodError::new(ErrorCode::Locked, LOCKED));
    }
    Ok(())
}

/// One `SendInput` call for a batch.
fn send_batch(batch: &[KeyEvent], marker: usize) -> Result<(), MethodError> {
    if batch.is_empty() {
        return Ok(());
    }
    let inputs: Vec<INPUT> = batch.iter().map(|e| to_input(e, marker)).collect();
    // SAFETY: `inputs` is a valid slice of fully initialised INPUT structs.
    let sent = unsafe { SendInput(&inputs, i32::try_from(size_of::<INPUT>()).unwrap_or(0)) };
    if sent as usize != inputs.len() {
        return Err(MethodError::new(
            ErrorCode::Denied,
            format!(
                "Windows blocked the key input ({sent} of {} events; a higher-privilege window may be in front)",
                inputs.len()
            ),
        ));
    }
    Ok(())
}

/// Presses and releases `chord`; the caller has the lock state checked.
pub fn press_chord(chord: &str, source: Source) -> Result<(), MethodError> {
    let codes = keys::parse_chord(chord).map_err(MethodError::bad_request)?;
    ensure_unlocked()?;
    send_batch(&keys::chord_events(&codes), source.marker())
}

pub fn type_text(text: &str, source: Source) -> Result<(), MethodError> {
    if text.chars().count() > MAX_TEXT_CHARS {
        return Err(MethodError::bad_request(format!(
            "text is longer than {MAX_TEXT_CHARS} characters"
        )));
    }
    ensure_unlocked()?;
    for batch in keys::text_batches(text, source.style()) {
        ensure_unlocked()?; // a long text takes seconds: Win+L in the middle stops it
        send_batch(&batch, source.marker())?;
    }
    Ok(())
}

/// Why a guarded send stopped: the caller's guard said no (nothing more was sent), or the input itself failed.
#[derive(Debug)]
pub enum Guarded<E> {
    Guard(E),
    Input(MethodError),
}

/// `press_chord` with `guard` checked right before the keys go out (the pinned window is still in front).
pub fn press_chord_guarded<E>(
    chord: &str,
    source: Source,
    guard: &mut dyn FnMut() -> Result<(), E>,
) -> Result<(), Guarded<E>> {
    let codes = keys::parse_chord(chord).map_err(|m| Guarded::Input(MethodError::bad_request(m)))?;
    ensure_unlocked().map_err(Guarded::Input)?;
    guard().map_err(Guarded::Guard)?;
    send_batch(&keys::chord_events(&codes), source.marker()).map_err(Guarded::Input)
}

/// `type_text` with `guard` checked before every batch: focus moving away stops the typing.
pub fn type_text_guarded<E>(
    text: &str,
    source: Source,
    guard: &mut dyn FnMut() -> Result<(), E>,
) -> Result<(), Guarded<E>> {
    if text.chars().count() > MAX_TEXT_CHARS {
        return Err(Guarded::Input(MethodError::bad_request(format!(
            "text is longer than {MAX_TEXT_CHARS} characters"
        ))));
    }
    ensure_unlocked().map_err(Guarded::Input)?;
    for batch in keys::text_batches(text, source.style()) {
        ensure_unlocked().map_err(Guarded::Input)?;
        guard().map_err(Guarded::Guard)?;
        send_batch(&batch, source.marker()).map_err(Guarded::Input)?;
    }
    Ok(())
}

fn key_down(vk: u16) -> bool {
    // SAFETY: no pointers; the high bit of the result is "down".
    unsafe { GetAsyncKeyState(i32::from(vk)) < 0 }
}

fn any_down(keys: &[u16]) -> bool {
    keys.iter().any(|vk| key_down(*vk))
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct ChordParams {
    chord: String,
    #[serde(default)]
    source: Source,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct TextParams {
    text: String,
    #[serde(default)]
    source: Source,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct WaitParams {
    #[serde(default = "default_limit_ms")]
    limit_ms: u64,
    #[serde(default = "default_poll_ms")]
    poll_ms: u64,
}

fn default_limit_ms() -> u64 {
    350
}

fn default_poll_ms() -> u64 {
    10
}

pub fn register(registry: &mut Registry) {
    registry.feature("input");
    // Quick and on the reader thread, so it is answered while a `uia.run` types on the UI Automation thread.
    registry.method("input.halt", |_, params| {
        parse_params::<NoParams>(params)?;
        Ok(json!({"halts": halt()}))
    });
    registry.method("input.chord", |_, params| {
        let p: ChordParams = parse_params(params)?;
        press_chord(&p.chord, p.source)?;
        Ok(json!({}))
    });
    // Typing can take a while for long text: its own thread, so `sys.ping` keeps being answered.
    registry.deferred("input.text", |_, params, responder| {
        let p: TextParams = match parse_params(params) {
            Ok(p) => p,
            Err(e) => return responder.err(e),
        };
        let spawned = std::thread::Builder::new().name("input-text".into()).spawn(move || {
            responder.reply(type_text(&p.text, p.source).map(|()| json!({})));
        });
        if let Err(e) = spawned {
            log::error!("cannot start the typing thread: {e}");
        }
    });
    registry.method("input.modifiers", |_, params| {
        parse_params::<NoParams>(params)?;
        Ok(json!({"held": any_down(&MODIFIER_KEYS), "risky": any_down(&RISKY_MODIFIER_KEYS)}))
    });
    // Waits until Ctrl/Alt/Shift/Win are physically up: {"released": false} when still held at the limit.
    registry.deferred("input.wait_modifiers", |_, params, responder| {
        let p: WaitParams = match parse_params(params) {
            Ok(p) => p,
            Err(e) => return responder.err(e),
        };
        let spawned = std::thread::Builder::new().name("input-wait".into()).spawn(move || {
            responder.ok(wait_modifiers(
                Duration::from_millis(p.limit_ms.min(MODIFIER_LIMIT_MAX_MS)),
                Duration::from_millis(p.poll_ms.clamp(1, 1000)),
            ));
        });
        if let Err(e) = spawned {
            log::error!("cannot start the modifier wait thread: {e}");
        }
    });
}

fn wait_modifiers(limit: Duration, poll: Duration) -> Value {
    let deadline = Instant::now() + limit;
    while any_down(&MODIFIER_KEYS) {
        if Instant::now() >= deadline {
            return json!({"released": false});
        }
        std::thread::sleep(poll);
    }
    json!({"released": true})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn markers_match_python() {
        assert_eq!(VOICE_MARKER, 0x564F494345);
        assert_eq!(AGENT_MARKER, 0x4147454E54);
        assert_eq!(&VOICE_MARKER.to_be_bytes()[3..], b"VOICE");
        assert_eq!(&AGENT_MARKER.to_be_bytes()[3..], b"AGENT");
    }

    #[test]
    fn unicode_events_have_no_virtual_key() {
        let batches = keys::text_batches("é", TextStyle::Voice);
        let input = to_input(&batches[0][0], VOICE_MARKER);
        // SAFETY: we built a keyboard INPUT just above.
        let ki = unsafe { input.Anonymous.ki };
        assert_eq!(ki.wVk.0, 0);
        assert_eq!(ki.wScan, 0xE9);
        assert_eq!(ki.dwFlags, KEYEVENTF_UNICODE);
        assert_eq!(ki.dwExtraInfo, VOICE_MARKER);
    }

    #[test]
    fn bad_chords_are_bad_requests_before_anything_is_sent() {
        let e = press_chord("win+r", Source::Agent).unwrap_err();
        assert_eq!(e.code, ErrorCode::BadRequest);
    }

    #[test]
    fn overlong_text_is_refused() {
        let e = type_text(&"x".repeat(MAX_TEXT_CHARS + 1), Source::Voice).unwrap_err();
        assert_eq!(e.code, ErrorCode::BadRequest);
    }
}
