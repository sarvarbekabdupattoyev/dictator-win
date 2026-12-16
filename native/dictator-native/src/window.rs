//! The `window` namespace: the foreground window (`target`), `reactivate`, `input_revision`, `locked`; plus the
//! desktop-lock check `input` uses.
//!
//! Ports of `dictation/win/focus.py` (the app part; the focused *element* is UI Automation and stays in Python
//! until the `uia` namespace exists), `WindowsPastePlatform.reactivate` and `winctl.winutil.session_locked`.

use std::sync::OnceLock;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

use serde::Deserialize;
use serde_json::{Value, json};
use windows::Win32::Foundation::{CloseHandle, ERROR_ACCESS_DENIED, HANDLE, HWND};
use windows::Win32::Security::{GetTokenInformation, TOKEN_ELEVATION, TOKEN_QUERY, TokenElevation};
use windows::Win32::System::RemoteDesktop::{
    ProcessIdToSessionId, WTS_INFO_CLASS, WTSFreeMemory, WTSQuerySessionInformationW,
};
use windows::Win32::System::Threading::{
    OpenProcess, OpenProcessToken, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION, QueryFullProcessImageNameW,
};
use windows::Win32::UI::WindowsAndMessaging::{
    GetClassNameW, GetForegroundWindow, GetWindowTextW, GetWindowThreadProcessId, IsWindow, SetForegroundWindow,
};
use windows::core::{BOOL, PWSTR};

use crate::dispatch::Registry;
use crate::protocol::{NoParams, parse_params};

/// Bumped by the keyboard hook (`hook` namespace) on every key the user types or the mouse clicks, on the desktop
/// tools' injected keys and clicks, and on every foreground change; the paster compares it before and after a paste
/// to see the user moved on (`KeyboardHook.input_revision` in Python). Stays 0 while the hook runs in Python.
static INPUT_REVISION: AtomicU64 = AtomicU64::new(0);

pub fn bump_input_revision() {
    INPUT_REVISION.fetch_add(1, Ordering::Relaxed);
}

const WTS_SESSION_INFO_EX: WTS_INFO_CLASS = WTS_INFO_CLASS(25);
const REACTIVATE_LIMIT: Duration = Duration::from_millis(220);
const REACTIVATE_POLL: Duration = Duration::from_millis(10);
const REACTIVATE_SETTLE: Duration = Duration::from_millis(25);

pub(crate) fn hwnd_from(value: u64) -> HWND {
    HWND(value as usize as *mut core::ffi::c_void)
}

pub(crate) fn hwnd_value(hwnd: HWND) -> u64 {
    hwnd.0 as usize as u64
}

fn wide_text(buffer: &[u16], len: i32) -> String {
    let len = usize::try_from(len).unwrap_or(0).min(buffer.len());
    String::from_utf16_lossy(&buffer[..len])
}

fn class_name(hwnd: HWND) -> String {
    let mut buffer = [0u16; 256];
    // SAFETY: `buffer` outlives the call and the length is its size.
    let len = unsafe { GetClassNameW(hwnd, &mut buffer) };
    wide_text(&buffer, len)
}

fn title(hwnd: HWND) -> String {
    let mut buffer = [0u16; 512];
    // SAFETY: as above.
    let len = unsafe { GetWindowTextW(hwnd, &mut buffer) };
    wide_text(&buffer, len)
}

fn process_id(hwnd: HWND) -> u32 {
    let mut pid = 0u32;
    // SAFETY: `pid` outlives the call.
    unsafe { GetWindowThreadProcessId(hwnd, Some(&raw mut pid)) };
    pid
}

/// Lower-case image name of a process ("" when it cannot be read).
fn exe_name(pid: u32) -> String {
    // SAFETY: plain Win32 calls; the handle is closed on every path.
    unsafe {
        let Ok(process) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) else {
            return String::new();
        };
        let mut buffer = [0u16; 1024];
        let mut len = u32::try_from(buffer.len()).unwrap_or(0);
        let ok =
            QueryFullProcessImageNameW(process, PROCESS_NAME_WIN32, PWSTR(buffer.as_mut_ptr()), &raw mut len).is_ok();
        let _ = CloseHandle(process);
        if !ok {
            return String::new();
        }
        let path = String::from_utf16_lossy(&buffer[..len as usize]);
        path.rsplit(['\\', '/']).next().unwrap_or("").to_lowercase()
    }
}

/// True when the process runs elevated. A process that cannot be opened is elevated only when opening was denied;
/// an unreadable token counts as higher integrity than ours (same rules as `api.process_elevated`).
fn process_elevated(pid: u32) -> bool {
    // SAFETY: plain Win32 calls; handles are closed on every path.
    unsafe {
        let process = match OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) {
            Ok(p) => p,
            Err(e) => return e.code() == ERROR_ACCESS_DENIED.to_hresult(),
        };
        let elevated = token_elevated(process).unwrap_or(true);
        let _ = CloseHandle(process);
        elevated
    }
}

/// # Safety
/// `process` must be a valid process handle.
unsafe fn token_elevated(process: HANDLE) -> Option<bool> {
    let mut token = HANDLE::default();
    // SAFETY: the caller guarantees the handle; `token` outlives the call and is closed below.
    unsafe {
        OpenProcessToken(process, TOKEN_QUERY, &raw mut token).ok()?;
        let mut elevation = TOKEN_ELEVATION::default();
        let mut size = 0u32;
        let ok = GetTokenInformation(
            token,
            TokenElevation,
            Some((&raw mut elevation).cast()),
            u32::try_from(size_of::<TOKEN_ELEVATION>()).unwrap_or(0),
            &raw mut size,
        )
        .is_ok();
        let _ = CloseHandle(token);
        ok.then_some(elevation.TokenIsElevated != 0)
    }
}

/// True when the foreground window belongs to an elevated process and this helper is not elevated: Windows then
/// keeps that window's keyboard and mouse input from our low-level hooks (UIPI).
pub fn foreground_elevated_above_us() -> bool {
    static SELF_ELEVATED: OnceLock<bool> = OnceLock::new();
    // SAFETY: no arguments.
    let hwnd = unsafe { GetForegroundWindow() };
    if hwnd.0.is_null() {
        return false;
    }
    let pid = process_id(hwnd);
    if pid == 0 || pid == std::process::id() {
        return false;
    }
    !*SELF_ELEVATED.get_or_init(|| process_elevated(std::process::id())) && process_elevated(pid)
}

/// `Some(true)` while this Windows session is locked, `Some(false)` when unlocked, `None` when unknown. Asks
/// Terminal Services (`WTSINFOEX_LEVEL1.SessionFlags`: 0 = locked, 1 = unlocked); the input-desktop check does not
/// see the Windows 10/11 lock screen.
pub fn session_locked() -> Option<bool> {
    // SAFETY: plain Win32 calls; the buffer WTS allocates is freed on every path.
    unsafe {
        let mut session = 0u32;
        ProcessIdToSessionId(std::process::id(), &raw mut session).ok()?;
        let mut buffer = PWSTR::null();
        let mut size = 0u32;
        WTSQuerySessionInformationW(None, session, WTS_SESSION_INFO_EX, &raw mut buffer, &raw mut size).ok()?;
        let raw = std::slice::from_raw_parts(buffer.0.cast::<u8>(), size as usize).to_vec();
        WTSFreeMemory(buffer.0.cast());
        // Level-1 record: level @0, SessionId @8, SessionState @12, SessionFlags @16.
        if raw.len() < 20 || u32::from_le_bytes(raw[0..4].try_into().ok()?) != 1 {
            return None;
        }
        match i32::from_le_bytes(raw[16..20].try_into().ok()?) {
            0 => Some(true),
            1 => Some(false),
            _ => None,
        }
    }
}

/// Foreground window as the paster needs it.
pub fn target() -> Value {
    // SAFETY: no arguments.
    let hwnd = unsafe { GetForegroundWindow() };
    if hwnd.0.is_null() {
        return json!({"hwnd": 0, "pid": 0, "exe": "", "elevated": false, "class": "", "title": ""});
    }
    let pid = process_id(hwnd);
    json!({
        "hwnd": hwnd_value(hwnd),
        "pid": pid,
        "exe": exe_name(pid),
        "elevated": if pid == std::process::id() { false } else { process_elevated(pid) },
        "class": class_name(hwnd),
        "title": title(hwnd),
    })
}

/// Brings `hwnd` to the front; true once it is the foreground window (waits up to 220 ms, then 25 ms to settle).
pub fn reactivate(hwnd: HWND) -> bool {
    // SAFETY: plain Win32 calls with a window handle that may be stale (they then just fail).
    unsafe {
        if hwnd.0.is_null() || !IsWindow(Some(hwnd)).as_bool() {
            return false;
        }
        let _: BOOL = SetForegroundWindow(hwnd);
        let deadline = Instant::now() + REACTIVATE_LIMIT;
        while Instant::now() < deadline {
            if GetForegroundWindow() == hwnd {
                std::thread::sleep(REACTIVATE_SETTLE);
                return true;
            }
            std::thread::sleep(REACTIVATE_POLL);
        }
        false
    }
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Reactivate {
    hwnd: u64,
}

pub fn register(registry: &mut Registry) {
    registry.feature("window");
    registry.method("window.target", |_, params| {
        parse_params::<NoParams>(params)?;
        Ok(target())
    });
    registry.method("window.input_revision", |_, params| {
        parse_params::<NoParams>(params)?;
        Ok(json!({"revision": INPUT_REVISION.load(Ordering::Relaxed)}))
    });
    registry.method("window.locked", |_, params| {
        parse_params::<NoParams>(params)?;
        Ok(json!({"locked": session_locked()}))
    });
    // Waits up to ~250 ms: deferred, so the reader (and `sys.ping`) keeps running.
    registry.deferred("window.reactivate", |_, params, responder| {
        let hwnd = match parse_params::<Reactivate>(params) {
            Ok(p) => p.hwnd,
            Err(e) => return responder.err(e),
        };
        let spawned = std::thread::Builder::new()
            .name("window-reactivate".into())
            .spawn(move || {
                responder.ok(json!({"active": reactivate(hwnd_from(hwnd))}));
            });
        if let Err(e) = spawned {
            // The closure (and the responder) is dropped by the failed spawn and answers `internal` itself.
            log::error!("cannot start the reactivate thread: {e}");
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hwnd_round_trips() {
        assert_eq!(hwnd_value(hwnd_from(0x1234)), 0x1234);
        assert!(hwnd_from(0).0.is_null());
    }

    #[test]
    fn the_session_lock_state_is_known_or_unknown_but_never_panics() {
        let _ = session_locked();
    }

    #[test]
    fn the_foreground_target_has_every_field() {
        let t = target();
        for key in ["hwnd", "pid", "exe", "elevated", "class", "title"] {
            assert!(t.get(key).is_some(), "{key}");
        }
    }

    #[test]
    fn reactivating_a_dead_window_is_false() {
        assert!(!reactivate(hwnd_from(0)));
        assert!(!reactivate(hwnd_from(0x7fff_fff0)));
    }
}
