//! The hook thread: the low-level hooks, the foreground WinEvent hook, the hidden session window, the message
//! loop, the health check and the jobs Python sends (`KeyboardHook._run` and friends in `dictation/win/hook.py`).
//!
//! Callbacks run on this thread, inside `GetMessageW`; so do the jobs. The tracker therefore lives in a
//! thread-local and is never locked. Nothing here waits on Python: answers to jobs go out through the
//! `hook-replies` thread ([`super::reply`]), so a client that stops reading never stalls the callbacks.

use std::cell::RefCell;
use std::panic::{self, AssertUnwindSafe};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::mpsc::{self, Receiver};
use std::sync::{Arc, TryLockError};

use serde_json::json;
use windows::Win32::Foundation::{
    CloseHandle, HANDLE, HWND, LPARAM, LRESULT, WAIT_ABANDONED, WAIT_OBJECT_0, WAIT_TIMEOUT, WPARAM,
};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::RemoteDesktop::{
    NOTIFY_FOR_THIS_SESSION, WTSRegisterSessionNotification, WTSUnRegisterSessionNotification,
};
use windows::Win32::System::SystemInformation::GetTickCount;
use windows::Win32::System::Threading::{CreateMutexW, GetCurrentThreadId, ReleaseMutex, WaitForSingleObject};
use windows::Win32::UI::Accessibility::{HWINEVENTHOOK, SetWinEventHook, UnhookWinEvent};
use windows::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, GetLastInputInfo, LASTINPUTINFO};
use windows::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, EVENT_SYSTEM_FOREGROUND,
    GetMessageW, HC_ACTION, HHOOK, KBDLLHOOKSTRUCT, KillTimer, MSG, MSLLHOOKSTRUCT, PM_NOREMOVE, PeekMessageW,
    PostThreadMessageW, RegisterClassW, SetTimer, SetWindowsHookExW, TranslateMessage, UnhookWindowsHookEx,
    WH_KEYBOARD_LL, WH_MOUSE_LL, WINDOW_EX_STYLE, WINDOW_STYLE, WINEVENT_OUTOFCONTEXT, WM_APP, WM_KEYDOWN,
    WM_LBUTTONDOWN, WM_MBUTTONDOWN, WM_RBUTTONDOWN, WM_SYSKEYDOWN, WM_TIMER, WM_WTSSESSION_CHANGE, WM_XBUTTONDOWN,
    WNDCLASSW, WTS_CONSOLE_CONNECT, WTS_CONSOLE_DISCONNECT, WTS_REMOTE_CONNECT, WTS_REMOTE_DISCONNECT,
    WTS_SESSION_LOCK, WTS_SESSION_UNLOCK,
};
use windows::core::{PCWSTR, w};

use super::state::{Detail, KeyInput, Policy, Raw, Step, Tracker};
use super::{
    GENERATION, Job, LAST_EVENT_TICK, LATENCY, MOUSE_HOOKED, POLICY, POLICY_GENERATION, REINSTALLS, RUNNING, Running,
    lock, push, reply,
};
use crate::clock::now_ns;
use crate::dispatch::Responder;
use crate::outbox::Outbox;
use crate::protocol::{ErrorCode, MethodError};
use crate::window;

/// `healthInterval`: how often the thread checks that Windows still calls the hook.
const HEALTH_INTERVAL_MS: u32 = 5000;
/// Input the system saw this long after our last callback means the hook was dropped.
const HEALTH_BEHIND_MS: u32 = 1000;
/// Two helpers must never hook at once (two hooks swallowing the same key cause double starts). Held by the hook
/// thread while it runs; a helper that was killed leaves it abandoned, which the next one may take.
const INSTANCE_MUTEX: PCWSTR = w!("Local\\DictatorNativeHook");
const INSTANCE_WAIT_MS: u32 = 1000;
const CLASS_NAME: PCWSTR = w!("DictatorNativeHook");

/// What only the hook thread touches (callbacks and jobs run there, one at a time).
struct Local {
    tracker: Tracker,
    policy: Policy,
    policy_generation: u64,
}

impl Local {
    fn new() -> Self {
        let policy_generation = POLICY_GENERATION.load(Ordering::SeqCst);
        Self {
            tracker: Tracker::default(),
            policy: *lock(&POLICY),
            policy_generation,
        }
    }

    /// Takes the newest policy without waiting: when `set_policy` holds the lock right now, this event keeps the
    /// previous one and the next event picks the new one up.
    fn refresh_policy(&mut self) {
        let generation = POLICY_GENERATION.load(Ordering::SeqCst);
        if generation == self.policy_generation {
            return;
        }
        let policy = match POLICY.try_lock() {
            Ok(p) => *p,
            Err(TryLockError::Poisoned(p)) => *p.into_inner(),
            Err(TryLockError::WouldBlock) => return,
        };
        self.policy = policy;
        self.policy_generation = generation;
    }
}

thread_local! {
    static LOCAL: RefCell<Option<Local>> = const { RefCell::new(None) };
}

/// Runs `f` on this thread's [`Local`]; None when there is none (or it is in use, which only a re-entrant call
/// could cause: the event then passes untouched rather than panicking in a callback).
fn with_local<R>(f: impl FnOnce(&mut Local) -> R) -> Option<R> {
    LOCAL
        .try_with(|cell| cell.try_borrow_mut().ok().and_then(|mut local| local.as_mut().map(f)))
        .ok()
        .flatten()
}

fn apply(step: Step) -> bool {
    if step.bump_revision {
        window::bump_input_revision();
    }
    if let Some(event) = step.event {
        push(event);
    }
    step.swallow
}

fn message_of(wparam: WPARAM) -> u32 {
    u32::try_from(wparam.0).unwrap_or(0)
}

// ---- callbacks (keep them short: Windows drops slow low-level hooks) --------------------------------------------

unsafe extern "system" fn keyboard_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code == HC_ACTION as i32 {
        let started = now_ns();
        // SAFETY: for HC_ACTION, lParam points to a KBDLLHOOKSTRUCT that is valid for the duration of the call.
        let info = unsafe { *(lparam.0 as *const KBDLLHOOKSTRUCT) };
        LAST_EVENT_TICK.store(info.time, Ordering::Relaxed);
        let message = message_of(wparam);
        let input = KeyInput {
            vk: info.vkCode,
            scan: info.scanCode,
            down: message == WM_KEYDOWN || message == WM_SYSKEYDOWN,
            extra: info.dwExtraInfo,
        };
        let decide = || {
            with_local(|local| {
                local.refresh_policy();
                local.tracker.key(&local.policy, input, started)
            })
            .is_some_and(apply)
        };
        // A panic must not unwind into Windows: the key then passes as if we had no hook.
        let swallow = panic::catch_unwind(AssertUnwindSafe(decide)).unwrap_or(false);
        LATENCY.record(now_ns().saturating_sub(started));
        if swallow {
            return LRESULT(1);
        }
    }
    // SAFETY: the documented way to pass an event on.
    unsafe { CallNextHookEx(None, code, wparam, lparam) }
}

unsafe extern "system" fn mouse_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code == HC_ACTION as i32 {
        // SAFETY: for HC_ACTION, lParam points to an MSLLHOOKSTRUCT that is valid for the duration of the call.
        let info = unsafe { *(lparam.0 as *const MSLLHOOKSTRUCT) };
        LAST_EVENT_TICK.store(info.time, Ordering::Relaxed);
        let message = message_of(wparam);
        if matches!(
            message,
            WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_MBUTTONDOWN | WM_XBUTTONDOWN
        ) {
            let started = now_ns(); // moves are many and need no time
            let step = Tracker::mouse(info.dwExtraInfo, true, started);
            let _ = panic::catch_unwind(AssertUnwindSafe(|| apply(step)));
            LATENCY.record(now_ns().saturating_sub(started));
        }
    }
    // SAFETY: as above.
    unsafe { CallNextHookEx(None, code, wparam, lparam) }
}

unsafe extern "system" fn foreground_proc(
    _hook: HWINEVENTHOOK,
    _event: u32,
    hwnd: HWND,
    _object: i32,
    _child: i32,
    _thread: u32,
    _time: u32,
) {
    let _ = panic::catch_unwind(|| {
        window::bump_input_revision();
        push(Raw::foreground(now_ns(), window::hwnd_value(hwnd)));
    });
}

unsafe extern "system" fn window_proc(hwnd: HWND, message: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if message == WM_WTSSESSION_CHANGE {
        let change = message_of(wparam);
        if matches!(
            change,
            WTS_SESSION_LOCK
                | WTS_SESSION_UNLOCK
                | WTS_CONSOLE_CONNECT
                | WTS_CONSOLE_DISCONNECT
                | WTS_REMOTE_CONNECT
                | WTS_REMOTE_DISCONNECT
        ) {
            // Key-ups are lost across the secure desktop: forget what we tracked.
            let _ = panic::catch_unwind(|| {
                with_local(|local| local.tracker.reset());
                push(Raw::tap_disabled(now_ns(), Detail::SessionChange(change)));
            });
            return LRESULT(0);
        }
    }
    // SAFETY: default handling for our own window's messages.
    unsafe { DefWindowProcW(hwnd, message, wparam, lparam) }
}

// ---- installing -------------------------------------------------------------------------------------------------

struct Hooks {
    keyboard: HHOOK,
    mouse: Option<HHOOK>,
}

fn install() -> Result<Hooks, MethodError> {
    // SAFETY: plain Win32 calls; the procedures are `extern "system"` functions that live for the whole process.
    unsafe {
        let module =
            GetModuleHandleW(None).map_err(|e| MethodError::internal(format!("GetModuleHandleW failed: {e}")))?;
        let keyboard = SetWindowsHookExW(WH_KEYBOARD_LL, Some(keyboard_proc), Some(module.into()), 0).map_err(|e| {
            MethodError::new(
                ErrorCode::Denied,
                format!("SetWindowsHookExW(WH_KEYBOARD_LL) failed: {e}"),
            )
        })?;
        let mouse = match SetWindowsHookExW(WH_MOUSE_LL, Some(mouse_proc), Some(module.into()), 0) {
            Ok(h) => Some(h),
            Err(e) => {
                log::warn!("mouse hook failed ({e}); a click will not discard a held shortcut");
                None
            }
        };
        MOUSE_HOOKED.store(mouse.is_some(), Ordering::Relaxed);
        Ok(Hooks { keyboard, mouse })
    }
}

impl Drop for Hooks {
    fn drop(&mut self) {
        // SAFETY: our own hook handles, unhooked once (also when the thread unwinds).
        unsafe {
            let _ = UnhookWindowsHookEx(self.keyboard);
            if let Some(mouse) = self.mouse {
                let _ = UnhookWindowsHookEx(mouse);
            }
        }
        MOUSE_HOOKED.store(false, Ordering::Relaxed);
    }
}

fn uninstall(hooks: &mut Option<Hooks>) {
    *hooks = None;
}

/// The session window and the foreground WinEvent hook (`_create_window`). Both optional, as in Python.
struct Watchers {
    window: Option<HWND>,
    session_registered: bool,
    foreground: Option<HWINEVENTHOOK>,
}

impl Watchers {
    fn create() -> Self {
        // SAFETY: plain Win32 calls on this thread; everything created here is released in `drop` on this thread.
        unsafe {
            let instance = GetModuleHandleW(None).ok();
            let class = WNDCLASSW {
                lpfnWndProc: Some(window_proc),
                hInstance: instance.map(Into::into).unwrap_or_default(),
                lpszClassName: CLASS_NAME,
                ..Default::default()
            };
            let _ = RegisterClassW(&raw const class); // fails harmlessly when already registered
            let window = CreateWindowExW(
                WINDOW_EX_STYLE(0),
                CLASS_NAME,
                w!("Dictator native hook"),
                WINDOW_STYLE(0),
                0,
                0,
                0,
                0,
                None,
                None,
                instance.map(Into::into),
                None,
            )
            .inspect_err(|e| log::warn!("session window failed ({e}); lock/unlock won't reset the shortcut"))
            .ok();
            let session_registered =
                window.is_some_and(|w| WTSRegisterSessionNotification(w, NOTIFY_FOR_THIS_SESSION).is_ok());
            let hook = SetWinEventHook(
                EVENT_SYSTEM_FOREGROUND,
                EVENT_SYSTEM_FOREGROUND,
                None,
                Some(foreground_proc),
                0,
                0,
                WINEVENT_OUTOFCONTEXT,
            );
            let foreground = (!hook.0.is_null()).then_some(hook);
            if foreground.is_none() {
                log::warn!("foreground WinEvent hook failed; window switches won't be reported");
            }
            Self {
                window,
                session_registered,
                foreground,
            }
        }
    }
}

impl Drop for Watchers {
    fn drop(&mut self) {
        // SAFETY: releasing what `create` made, on the same thread.
        unsafe {
            if let Some(hook) = self.foreground.take() {
                let _ = UnhookWinEvent(hook);
            }
            if let Some(window) = self.window.take() {
                if self.session_registered {
                    let _ = WTSUnRegisterSessionNotification(window);
                }
                let _ = DestroyWindow(window);
            }
        }
    }
}

/// The named mutex that keeps two helpers from hooking at once; released (on this thread) when dropped.
struct InstanceMutex(HANDLE);

impl InstanceMutex {
    fn acquire() -> Result<Self, MethodError> {
        // SAFETY: plain Win32 calls; the handle is closed on every path.
        unsafe {
            let handle = CreateMutexW(None, false, INSTANCE_MUTEX)
                .map_err(|e| MethodError::internal(format!("CreateMutexW failed: {e}")))?;
            match WaitForSingleObject(handle, INSTANCE_WAIT_MS) {
                WAIT_OBJECT_0 | WAIT_ABANDONED => Ok(Self(handle)),
                WAIT_TIMEOUT => {
                    let _ = CloseHandle(handle);
                    Err(MethodError::new(
                        ErrorCode::Busy,
                        "another Dictator helper is already hooking the keyboard",
                    ))
                }
                other => {
                    let _ = CloseHandle(handle);
                    Err(MethodError::internal(format!(
                        "waiting for the hook mutex failed ({})",
                        other.0
                    )))
                }
            }
        }
    }
}

impl Drop for InstanceMutex {
    fn drop(&mut self) {
        // SAFETY: we own the mutex (acquired on this thread) and its handle.
        unsafe {
            let _ = ReleaseMutex(self.0);
            let _ = CloseHandle(self.0);
        }
    }
}

// ---- the thread -------------------------------------------------------------------------------------------------

/// Wakes the hook thread to run its jobs (0 = it has no message queue yet; it drains the jobs once it has one).
pub(super) fn wake(thread_id: u32) {
    if thread_id != 0 {
        // SAFETY: posting to a thread of our own process that runs a message loop.
        let _ = unsafe { PostThreadMessageW(thread_id, WM_APP, WPARAM(0), LPARAM(0)) };
    }
}

/// `hook.start`: starts the thread (it answers once the hooks are in), or answers at once when it runs.
pub(super) fn start(outbox: Outbox, responder: Responder) {
    let mut running = lock(&RUNNING);
    if running.is_some() {
        drop(running);
        return responder.ok(json!({"already": true, "mouse": MOUSE_HOOKED.load(Ordering::Relaxed)}));
    }
    let generation = GENERATION.fetch_add(1, Ordering::SeqCst) + 1;
    let (jobs, rx) = mpsc::channel();
    let thread_id = Arc::new(AtomicU32::new(0));
    let id = Arc::clone(&thread_id);
    // RUNNING stays locked until it names this thread; the thread clears it at its end (after taking the lock).
    let spawned = std::thread::Builder::new()
        .name("hook".into())
        .spawn(move || run(generation, rx, &id, outbox, responder));
    match spawned {
        Ok(_) => {
            *running = Some(Running {
                generation,
                jobs,
                thread_id,
            });
        }
        // The closure, and with it the responder, was dropped: it answers `internal` by itself.
        Err(e) => log::error!("cannot start the hook thread: {e}"),
    }
}

/// Ends the thread's run: clears `RUNNING`, answers the jobs left over, and tells Python when the hook stopped
/// without being asked to (Python then falls back to its own hook).
struct Ended {
    generation: u64,
    outbox: Outbox,
    jobs: Receiver<Job>,
    stop: Option<Responder>,
    /// True when ending is expected (start refused, or `hook.stop`).
    quiet: bool,
    reason: &'static str,
}

impl Drop for Ended {
    fn drop(&mut self) {
        {
            let mut running = lock(&RUNNING);
            if running.as_ref().is_some_and(|r| r.generation == self.generation) {
                *running = None;
            }
        }
        // No job can be sent to this thread any more: answer the ones that came too late.
        while let Ok(job) = self.jobs.try_recv() {
            job.answer_idle();
        }
        let _ = LOCAL.try_with(|cell| cell.try_borrow_mut().map(|mut local| local.take()));
        if let Some(responder) = self.stop.take() {
            reply(responder, Ok(json!({})));
        } else if !self.quiet {
            let reason = if std::thread::panicking() {
                "the hook thread panicked"
            } else {
                self.reason
            };
            log::error!("keyboard hook stopped: {reason}");
            self.outbox.event("hook.stopped", &json!({"reason": reason}));
        }
    }
}

fn run(generation: u64, jobs: Receiver<Job>, thread_id: &AtomicU32, outbox: Outbox, responder: Responder) {
    let mut ended = Ended {
        generation,
        outbox,
        jobs,
        stop: None,
        quiet: true,
        reason: "the message loop ended",
    };
    let instance = match InstanceMutex::acquire() {
        Ok(m) => m,
        Err(e) => return reply(responder, Err(e)),
    };
    let mut msg = MSG::default();
    // SAFETY: creates this thread's message queue so posted wake-ups are not lost.
    unsafe {
        let _ = PeekMessageW(&raw mut msg, None, WM_APP, WM_APP, PM_NOREMOVE);
        thread_id.store(GetCurrentThreadId(), Ordering::SeqCst);
    }
    LOCAL.with(|cell| *cell.borrow_mut() = Some(Local::new()));
    let mut hooks = match install() {
        Ok(h) => Some(h),
        Err(e) => return reply(responder, Err(e)),
    };
    let watchers = Watchers::create();
    // SAFETY: a thread timer (no window): its id is the one SetTimer returns, not the one passed in.
    let timer = unsafe { SetTimer(None, 0, HEALTH_INTERVAL_MS, None) };
    // SAFETY: no arguments.
    LAST_EVENT_TICK.store(unsafe { GetTickCount() }, Ordering::Relaxed);
    LATENCY.reset();
    ended.quiet = false;
    reply(
        responder,
        Ok(json!({"already": false, "mouse": MOUSE_HOOKED.load(Ordering::Relaxed)})),
    );
    let mut health = Health::default();
    let mut stop = drain(&ended.jobs, &mut hooks);
    while stop.is_none() {
        // SAFETY: a standard message loop on this thread.
        let got = unsafe { GetMessageW(&raw mut msg, None, 0, 0) };
        if got.0 == 0 {
            ended.reason = "WM_QUIT reached the hook thread";
            break;
        }
        if got.0 < 0 {
            ended.reason = "GetMessageW failed";
            break;
        }
        if msg.hwnd.0.is_null() && msg.message == WM_TIMER && msg.wParam.0 == timer {
            health.check(&mut hooks);
        } else if msg.hwnd.0.is_null() && msg.message == WM_APP {
            stop = drain(&ended.jobs, &mut hooks);
        } else {
            // SAFETY: the message came from GetMessageW.
            unsafe {
                let _ = TranslateMessage(&raw const msg);
                DispatchMessageW(&raw const msg);
            }
        }
    }
    if timer != 0 {
        // SAFETY: our own thread timer.
        let _ = unsafe { KillTimer(None, timer) };
    }
    uninstall(&mut hooks);
    drop(watchers);
    drop(instance);
    ended.quiet = stop.is_some();
    ended.stop = stop;
}

/// Runs the queued jobs; returns the `hook.stop` responder when one came (later jobs get their idle answer).
fn drain(jobs: &Receiver<Job>, hooks: &mut Option<Hooks>) -> Option<Responder> {
    while let Ok(job) = jobs.try_recv() {
        match job {
            Job::Stop(responder) => return Some(responder),
            Job::Reinstall(responder) => {
                // `WM_REINSTALL` in hook.py: no tracking reset, no event.
                uninstall(hooks);
                let outcome = install().map(|h| {
                    *hooks = Some(h);
                    json!({"running": true, "mouse": MOUSE_HOOKED.load(Ordering::Relaxed)})
                });
                reply(responder, outcome);
            }
            Job::Modifiers(responder) => {
                let flags = with_local(|local| local.tracker.flags()).unwrap_or(0);
                reply(responder, Ok(json!({"flags": flags})));
            }
            Job::DropStale { settle_ns, responder } => {
                let flags =
                    with_local(|local| local.tracker.drop_stale(now_ns(), settle_ns, physically_down)).flatten();
                reply(responder, Ok(json!({"flags": flags})));
            }
        }
    }
    None
}

fn physically_down(code: u32) -> bool {
    // SAFETY: no pointers.
    let state = unsafe { GetAsyncKeyState(i32::try_from(code).unwrap_or(0)) };
    state.cast_unsigned() & 0x8000 != 0
}

#[derive(Default)]
struct Health {
    failing: bool,
}

impl Health {
    /// `_health`: when the system saw input more than a second after our last callback, Windows dropped the hook
    /// (`LowLevelHooksTimeout`): install it again, forget the tracked keys and tell the gesture machine
    /// (`tapDisabled`: cancel and wait for a neutral keyboard).
    ///
    /// One addition to hook.py: no reinstall while an elevated window is in front and this helper is not elevated.
    /// Windows keeps that window's input from our hooks by design (UIPI), so a reinstall cannot help, and doing it
    /// every 5 s would keep cancelling the shortcut and fill the journal.
    fn check(&mut self, hooks: &mut Option<Hooks>) {
        let mut info = LASTINPUTINFO {
            cbSize: u32::try_from(size_of::<LASTINPUTINFO>()).unwrap_or(8),
            dwTime: 0,
        };
        // SAFETY: `info` outlives the call and has its size set.
        if !unsafe { GetLastInputInfo(&raw mut info) }.as_bool() {
            return;
        }
        let behind = info.dwTime.wrapping_sub(LAST_EVENT_TICK.load(Ordering::Relaxed)); // ticks wrap after 49.7 days
        if !(HEALTH_BEHIND_MS < behind && behind < 0x8000_0000) {
            return;
        }
        if window::foreground_elevated_above_us() {
            // SAFETY: no arguments.
            LAST_EVENT_TICK.store(unsafe { GetTickCount() }, Ordering::Relaxed);
            return;
        }
        REINSTALLS.fetch_add(1, Ordering::Relaxed);
        uninstall(hooks);
        match install() {
            Ok(h) => {
                *hooks = Some(h);
                self.failing = false;
            }
            Err(e) => {
                if !self.failing {
                    log::warn!("keyboard hook re-install failed: {}", e.message);
                }
                self.failing = true;
            }
        }
        // SAFETY: no arguments.
        LAST_EVENT_TICK.store(unsafe { GetTickCount() }, Ordering::Relaxed);
        with_local(|local| local.tracker.reset());
        push(Raw::tap_disabled(now_ns(), Detail::Reinstalled));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc::sync_channel;
    use windows::Win32::UI::WindowsAndMessaging::WM_KEYUP;

    /// The callback's own cost (decision, queueing, revision bump, latency record, `CallNextHookEx`), called the
    /// way Windows calls it, with the real event queue and forwarder behind it. Windows' dispatch is not included:
    /// the interactive test in `tests/hook.rs` measures the real thing on an unlocked desktop.
    #[test]
    fn the_keyboard_callback_is_fast() {
        let (tx, rx) = sync_channel(1024);
        std::thread::spawn(move || for _ in rx {});
        super::super::events(&Outbox::new(tx));
        LOCAL.with(|cell| {
            let mut local = Local::new();
            local.policy = serde_json::from_value(json!({"binding": {"key": 0x87, "control": "either"}})).unwrap();
            local.policy_generation = POLICY_GENERATION.load(Ordering::SeqCst);
            *cell.borrow_mut() = Some(local);
        });
        let keys = [0xA2_u32, 0x87, 0x41, 0xA0, 0x20];
        let mut samples = Vec::with_capacity(20_000);
        for i in 0..20_000_usize {
            let info = KBDLLHOOKSTRUCT {
                vkCode: keys[i % keys.len()],
                scanCode: 0,
                time: 0,
                dwExtraInfo: 0,
                ..Default::default()
            };
            let message = if (i / keys.len()).is_multiple_of(2) {
                WM_KEYDOWN
            } else {
                WM_KEYUP
            };
            let started = now_ns();
            // SAFETY: `info` outlives the call, as Windows guarantees for a real event.
            unsafe {
                keyboard_proc(
                    HC_ACTION as i32,
                    WPARAM(message as usize),
                    LPARAM(&raw const info as isize),
                )
            };
            samples.push(now_ns() - started);
        }
        LOCAL.with(|cell| *cell.borrow_mut() = None);
        samples.sort_unstable();
        let p50 = samples[samples.len() / 2];
        let p99 = samples[samples.len() * 99 / 100];
        let max = samples[samples.len() - 1];
        eprintln!(
            "keyboard callback: p50 {p50} ns, p99 {p99} ns, max {max} ns over {} calls",
            samples.len()
        );
        assert!(p99 < 1_000_000, "p99 {p99} ns");
    }
}
