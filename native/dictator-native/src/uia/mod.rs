//! The `uia` namespace: the read side of desktop control (`windows`, `running`, `preceding_text`, `ref_info`, `run`).
//!
//! One `uia` thread owns the COM apartment (MTA), the UI Automation client and the table of snapshot refs; the
//! methods are *deferred*: they queue a job for that thread and answer from it, so a slow or frozen app never
//! stalls the reader (and `sys.ping`). The queue is bounded (`busy` when full). A command's own failure
//! (`DesktopError` in Python) is an `ok` response whose result is `{"error": {"message", "retry"}}`; the protocol's
//! errors stay for broken requests and a missing UI Automation.

mod capture;
mod commands;
mod format;
mod winlist;

use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::mpsc::{SyncSender, sync_channel};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;

use serde::Deserialize;
use serde_json::{Map, Value, json};
use windows::Win32::System::Com::{COINIT_MULTITHREADED, CoInitializeEx, CoUninitialize};
use windows::Win32::UI::HiDpi::{DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, SetThreadDpiAwarenessContext};

use crate::dispatch::{Registry, Responder};
use crate::protocol::{ErrorCode, MethodError, parse_params};

use commands::{ACT_COMMANDS, Clock, Fail, Parsed, Pin, State};

/// `desktop.OBSERVE_COMMANDS`.
pub const OBSERVE_COMMANDS: [&str; 13] = [
    "snapshot",
    "find",
    "get",
    "is",
    "list-surfaces",
    "list-windows",
    "list-apps",
    "list-displays",
    "status",
    "permissions",
    "version",
    "wait",
    "screenshot",
];

const QUEUE: usize = 64;
/// A command's own time limit (Python's `TIMEOUT` is 90 s).
const DEFAULT_LIMIT_MS: u64 = 85_000;
const MAX_LIMIT_MS: u64 = 120_000;

type Job = Box<dyn FnOnce(Option<&mut State>) + Send>;

fn worker() -> &'static SyncSender<Job> {
    static WORKER: OnceLock<SyncSender<Job>> = OnceLock::new();
    WORKER.get_or_init(|| {
        let (tx, rx) = sync_channel::<Job>(QUEUE);
        let spawned = std::thread::Builder::new().name("uia".into()).spawn(move || {
            // SAFETY: balanced with CoUninitialize below; MTA, so UI Automation calls never need a message pump.
            let com = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) }.is_ok();
            // Physical pixels like Dictator's own (Qt, per-monitor aware) process, so rectangles, window sizes and
            // displays read the same here as in the Python driver. Only this thread: the other namespaces keep theirs.
            // SAFETY: plain call on the current thread.
            unsafe { SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2) };
            let mut state = match State::new() {
                Ok(state) => Some(state),
                Err(e) => {
                    log::error!("UI Automation is not available: {e}");
                    None
                }
            };
            for job in rx {
                let state = state.as_mut();
                // A panic in a job drops its responder, which answers `internal`; the thread keeps serving.
                if catch_unwind(AssertUnwindSafe(|| job(state))).is_err() {
                    log::error!("a uia job panicked");
                }
            }
            drop(state);
            if com {
                // SAFETY: this thread initialised COM above.
                unsafe { CoUninitialize() };
            }
        });
        if let Err(e) = spawned {
            log::error!("cannot start the uia thread: {e}");
        }
        tx
    })
}

/// Queues `work` for the `uia` thread; its outcome answers `responder`.
fn post<F>(responder: Responder, work: F)
where
    F: FnOnce(&mut State) -> Result<Value, MethodError> + Send + 'static,
{
    // The responder is shared so a full queue can still answer `busy` (the job is dropped unrun).
    let slot = Arc::new(Mutex::new(Some(responder)));
    let in_job = Arc::clone(&slot);
    let job: Job = Box::new(move |state| {
        let Some(responder) = in_job.lock().ok().and_then(|mut s| s.take()) else {
            return;
        };
        match state {
            Some(state) => responder.reply(work(state)),
            None => responder.err(MethodError::new(
                ErrorCode::Unavailable,
                "UI Automation is not available",
            )),
        }
    });
    if worker().try_send(job).is_err()
        && let Some(responder) = slot.lock().ok().and_then(|mut s| s.take())
    {
        responder.err(MethodError::new(
            ErrorCode::Busy,
            "too many UI Automation requests are waiting",
        ));
    }
}

fn fail_json(fail: &Fail) -> Value {
    json!({"error": {"message": fail.message, "retry": fail.retry}})
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct WindowsParams {
    /// Describe exactly these windows (that still exist) instead of listing every visible one.
    #[serde(default)]
    hwnds: Option<Vec<u64>>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct RunningParams {
    exe: String,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct PrecedingParams {
    #[serde(default = "three")]
    count: i32,
}

fn three() -> i32 {
    3
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct RefParams {
    #[serde(rename = "ref")]
    reference: String,
}

#[derive(Debug, Deserialize, Default)]
#[serde(deny_unknown_fields)]
struct TargetParams {
    #[serde(default)]
    hwnds: Vec<u64>,
    #[serde(default)]
    owners: Vec<u32>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct RunParams {
    command: String,
    #[serde(default)]
    positional: Vec<String>,
    #[serde(default)]
    flags: Map<String, Value>,
    #[serde(default)]
    stdin: Option<String>,
    #[serde(default)]
    target: Option<TargetParams>,
    #[serde(default)]
    screenshot_dir: Option<String>,
    #[serde(default)]
    timeout_ms: Option<u64>,
}

/// Looks like an absolute local path: a drive letter, not a UNC or device path.
fn local_absolute(path: &str) -> bool {
    crate::paths::local_path(path, None).is_some()
}

pub fn register(registry: &mut Registry) {
    registry.feature("uia");
    registry.deferred("uia.windows", |_, params, responder| {
        let p = match parse_params::<WindowsParams>(params) {
            Ok(p) => p,
            Err(e) => return responder.err(e),
        };
        post(responder, move |state| {
            let wins = match p.hwnds {
                Some(list) => list
                    .into_iter()
                    .filter(|h| winlist::is_window(*h))
                    .map(|h| state.lister.describe(winlist::hwnd_of(h)))
                    .collect::<Vec<_>>(),
                None => state.lister.windows(),
            };
            Ok(json!({"windows": wins.iter().map(winlist::Win::json).collect::<Vec<_>>()}))
        });
    });
    registry.deferred("uia.running", |_, params, responder| {
        let p = match parse_params::<RunningParams>(params) {
            Ok(p) => p,
            Err(e) => return responder.err(e),
        };
        // Needs no UI Automation: its own short-lived thread would be overkill, the call is quick.
        responder.ok(json!({"running": winlist::running(&p.exe)}));
    });
    registry.deferred("uia.preceding_text", |_, params, responder| {
        let p = match parse_params::<PrecedingParams>(params) {
            Ok(p) => p,
            Err(e) => return responder.err(e),
        };
        if !(1..=64).contains(&p.count) {
            return responder.err(MethodError::bad_request("`count` must be from 1 to 64"));
        }
        post(responder, move |state| match state.preceding_text(p.count) {
            Ok(text) => Ok(json!({"text": text})),
            Err(fail) => Ok(fail_json(&fail)),
        });
    });
    registry.deferred("uia.ref_info", |_, params, responder| {
        let p = match parse_params::<RefParams>(params) {
            Ok(p) => p,
            Err(e) => return responder.err(e),
        };
        post(responder, move |state| match state.ref_info(&p.reference) {
            Ok(info) => Ok(json!({"data": info})),
            Err(fail) => Ok(fail_json(&fail)),
        });
    });
    registry.deferred("uia.run", |_, params, responder| {
        let p = match parse_params::<RunParams>(params) {
            Ok(p) => p,
            Err(e) => return responder.err(e),
        };
        if !OBSERVE_COMMANDS.contains(&p.command.as_str()) && !ACT_COMMANDS.contains(&p.command.as_str()) {
            return responder.err(MethodError::new(
                ErrorCode::BadRequest,
                format!(
                    "`{}` is not a command of this helper (`launch` stays in Python)",
                    p.command
                ),
            ));
        }
        if let Some(dir) = &p.screenshot_dir
            && !local_absolute(dir)
        {
            return responder.err(MethodError::bad_request(
                "`screenshot_dir` must be an absolute local path",
            ));
        }
        let limit = Duration::from_millis(p.timeout_ms.unwrap_or(DEFAULT_LIMIT_MS).clamp(100, MAX_LIMIT_MS));
        // read here, in arrival order with `input.halt`: a halt sent after this request stops its keys
        let halts = crate::input::halts();
        post(responder, move |state| {
            state.halts_at_request = halts;
            let parsed = Parsed {
                positional: p.positional,
                flags: p.flags,
            };
            let pin = p.target.map(|t| Pin {
                hwnds: t.hwnds,
                owners: t.owners,
            });
            let clock = Clock::new(limit);
            Ok(
                match state.run(
                    &p.command,
                    &parsed,
                    pin.as_ref(),
                    p.stdin.as_deref(),
                    p.screenshot_dir.as_deref(),
                    &clock,
                ) {
                    Ok(data) => json!({"data": data}),
                    Err(fail) => fail_json(&fail),
                },
            )
        });
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn screenshot_folders_must_be_local_absolute_paths() {
        assert!(local_absolute("C:\\Temp\\x"));
        assert!(local_absolute("d:/temp"));
        assert!(!local_absolute("\\\\server\\share"));
        assert!(!local_absolute("\\\\?\\C:\\x"));
        assert!(!local_absolute("relative\\dir"));
    }

    #[test]
    fn failures_carry_message_and_retry() {
        let v = fail_json(&Fail::safe("x"));
        assert_eq!(v["error"]["message"], "x");
        assert_eq!(v["error"]["retry"], "safe");
    }
}
