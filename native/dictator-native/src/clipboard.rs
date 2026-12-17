//! The `clipboard` namespace: sequence number, capture / write / restore / release, and reading the text.
//!
//! Port of `dictation/win/clipboard.py` (study 05 §5.7 step 4). The clipboard belongs to one thread with a
//! message-only window (the owner `EmptyClipboard` needs, and a message pump so another program that takes the
//! clipboard over never waits for us). A capture stays inside the helper: Python holds an opaque `handle`, and gives
//! it back to `restore` or `release`. At most [`MAX_SNAPSHOTS`] captures / [`MAX_SNAPSHOT_BYTES`] bytes are kept;
//! the oldest is dropped first, so a handle Python forgot to release does not leak.
//!
//! - `OpenClipboard` is retried (another process may hold it).
//! - A capture keeps every HGLOBAL format except the ones Windows synthesizes from an authoritative one that is also
//!   present, and the GDI handle formats; slow (delay-rendered) formats are timed and reported.
//! - A clipboard carrying `ExcludeClipboardContentFromMonitorProcessing` (password managers) is *concealed* and is
//!   never restored.
//! - Dictated text written for a paste that will be restored is marked `CanIncludeInClipboardHistory = 0`,
//!   `CanUploadToCloudClipboard = 0` and `ExcludeClipboardContentFromMonitorProcessing`, so it stays out of Win+V
//!   history, the cloud clipboard and clipboard managers.
//!
//! Clipboard contents never reach the log.

use std::collections::{HashMap, VecDeque};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

use serde::Deserialize;
use serde_json::{Value, json};
use windows::Win32::Foundation::{GetLastError, GlobalFree, HANDLE, HGLOBAL, HWND, LPARAM, WPARAM};
use windows::Win32::System::DataExchange::{
    CloseClipboard, EmptyClipboard, EnumClipboardFormats, GetClipboardData, GetClipboardFormatNameW,
    GetClipboardSequenceNumber, IsClipboardFormatAvailable, OpenClipboard, RegisterClipboardFormatW, SetClipboardData,
};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Memory::{GMEM_MOVEABLE, GlobalAlloc, GlobalLock, GlobalSize, GlobalUnlock};
use windows::Win32::System::Threading::GetCurrentThreadId;
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, GetMessageW, HWND_MESSAGE, MSG, PM_NOREMOVE,
    PeekMessageW, PostThreadMessageW, RegisterClassW, TranslateMessage, WINDOW_EX_STYLE, WINDOW_STYLE, WM_APP,
    WNDCLASSW,
};
use windows::core::{PCWSTR, w};

use crate::dispatch::{Registry, Responder};
use crate::protocol::{ErrorCode, MethodError, NoParams, parse_params};

pub const MAX_SNAPSHOTS: usize = 8;
pub const MAX_SNAPSHOT_BYTES: usize = 256 * 1024 * 1024;
const OPEN_RETRIES: u64 = 10;
const OPEN_RETRY_DELAY: Duration = Duration::from_millis(10);
const SLOW_FORMAT: Duration = Duration::from_millis(100);
const START_TIMEOUT: Duration = Duration::from_secs(5);

const CF_TEXT: u32 = 1;
const CF_BITMAP: u32 = 2;
const CF_METAFILEPICT: u32 = 3;
const CF_OEMTEXT: u32 = 7;
const CF_PALETTE: u32 = 9;
const CF_UNICODETEXT: u32 = 13;
const CF_ENHMETAFILE: u32 = 14;
const CF_LOCALE: u32 = 16;
const CF_DIB: u32 = 8;
const CF_DIBV5: u32 = 17;
const CF_OWNERDISPLAY: u32 = 0x80;
const CF_DSPTEXT: u32 = 0x81;
const CF_DSPBITMAP: u32 = 0x82;
const CF_DSPMETAFILEPICT: u32 = 0x83;
const CF_DSPENHMETAFILE: u32 = 0x8E;
const CF_GDIOBJFIRST: u32 = 0x300;
const CF_GDIOBJLAST: u32 = 0x3FF;

pub const CONCEALED_FORMAT: &str = "ExcludeClipboardContentFromMonitorProcessing";
const HISTORY_FORMAT: &str = "CanIncludeInClipboardHistory";
const CLOUD_FORMAT: &str = "CanUploadToCloudClipboard";

/// The format Windows synthesizes `fmt` from, when it does.
fn synthesized_from(fmt: u32) -> Option<u32> {
    match fmt {
        CF_TEXT | CF_OEMTEXT | CF_LOCALE => Some(CF_UNICODETEXT),
        CF_BITMAP | CF_DIBV5 => Some(CF_DIB),
        CF_METAFILEPICT => Some(CF_ENHMETAFILE),
        _ => None,
    }
}

fn is_handle_format(fmt: u32) -> bool {
    matches!(
        fmt,
        CF_BITMAP
            | CF_ENHMETAFILE
            | CF_PALETTE
            | CF_METAFILEPICT
            | CF_OWNERDISPLAY
            | CF_DSPBITMAP
            | CF_DSPMETAFILEPICT
            | CF_DSPENHMETAFILE
    )
}

/// Skip formats Windows regenerates from an authoritative one that is also present, and GDI handles
/// (`paste_rules.should_preserve`). `CF_DSPTEXT` is kept like the Python code keeps it.
pub fn should_preserve(fmt: u32, present: &[u32]) -> bool {
    let _ = CF_DSPTEXT;
    let source = synthesized_from(fmt);
    if is_handle_format(fmt) && source.is_none_or(|s| !present.contains(&s)) {
        return false;
    }
    source.is_none_or(|s| !present.contains(&s))
}

#[derive(Debug)]
struct Format {
    format: u32,
    name: String,
    data: Vec<u8>,
}

#[derive(Debug)]
struct Snapshot {
    formats: Vec<Format>,
    concealed: bool,
    bytes: usize,
}

/// The captures the helper keeps for Python (owned by the clipboard thread).
#[derive(Debug, Default)]
struct Store {
    next: u64,
    map: HashMap<u64, Snapshot>,
    order: VecDeque<u64>,
    bytes: usize,
}

/// The first handle of this helper process. Handles never repeat in the next process: a snapshot Python kept across
/// a helper restart (the paster captures at key press) then names no capture ("unknown clipboard handle") instead of
/// another one taken since. Below 2^52, so the number is exact in any JSON reader.
fn handle_base() -> u64 {
    let pid = u64::from(std::process::id()) & 0xF_FFFF;
    let time = crate::clock::now_ns() & 0x7FFF_FFFF;
    (pid << 32) | time
}

impl Store {
    fn starting_at(base: u64) -> Self {
        Store {
            next: base,
            ..Store::default()
        }
    }

    fn insert(&mut self, snapshot: Snapshot) -> u64 {
        self.next += 1;
        let id = self.next;
        self.bytes += snapshot.bytes;
        self.map.insert(id, snapshot);
        self.order.push_back(id);
        while self.map.len() > MAX_SNAPSHOTS || (self.bytes > MAX_SNAPSHOT_BYTES && self.map.len() > 1) {
            let Some(oldest) = self.order.pop_front() else { break };
            if oldest != id {
                self.remove(oldest);
            }
        }
        id
    }

    fn remove(&mut self, id: u64) -> bool {
        self.order.retain(|x| *x != id);
        match self.map.remove(&id) {
            Some(s) => {
                self.bytes -= s.bytes;
                true
            }
            None => false,
        }
    }
}

// ---- Win32 -----------------------------------------------------------------------------------------------------

struct Open;

impl Open {
    fn new(owner: HWND) -> Result<Self, MethodError> {
        for attempt in 0..OPEN_RETRIES {
            // SAFETY: `owner` is our own message-only window.
            if unsafe { OpenClipboard(Some(owner)) }.is_ok() {
                return Ok(Self);
            }
            std::thread::sleep(OPEN_RETRY_DELAY * u32::try_from(attempt + 1).unwrap_or(1));
        }
        Err(MethodError::new(
            ErrorCode::Busy,
            "the clipboard is held by another window",
        ))
    }
}

impl Drop for Open {
    fn drop(&mut self) {
        // SAFETY: balanced with the successful OpenClipboard in `new`.
        let _ = unsafe { CloseClipboard() };
    }
}

fn registered(name: &str) -> u32 {
    let wide: Vec<u16> = name.encode_utf16().chain(std::iter::once(0)).collect();
    // SAFETY: `wide` is NUL-terminated and outlives the call.
    unsafe { RegisterClipboardFormatW(PCWSTR(wide.as_ptr())) }
}

fn format_name(fmt: u32) -> String {
    let mut buffer = [0u16; 256];
    // SAFETY: the buffer outlives the call.
    let len = unsafe { GetClipboardFormatNameW(fmt, &mut buffer) };
    String::from_utf16_lossy(&buffer[..usize::try_from(len).unwrap_or(0).min(buffer.len())])
}

fn global_bytes(handle: HANDLE) -> Option<Vec<u8>> {
    let global = HGLOBAL(handle.0);
    // SAFETY: the handle came from GetClipboardData while the clipboard is open; the lock is released again.
    unsafe {
        let size = GlobalSize(global);
        if size == 0 {
            return None;
        }
        let pointer = GlobalLock(global);
        if pointer.is_null() {
            return None;
        }
        let data = std::slice::from_raw_parts(pointer.cast::<u8>(), size).to_vec();
        let _ = GlobalUnlock(global);
        Some(data)
    }
}

/// `SetClipboardData` with a fresh global holding `data` (the clipboard must be open and emptied by us).
fn put(fmt: u32, data: &[u8]) -> Result<(), MethodError> {
    let fail = |what: &str| MethodError::new(ErrorCode::Internal, format!("{what} (format {fmt})"));
    // SAFETY: the allocation is locked only while it is filled; ownership passes to the clipboard on success.
    unsafe {
        let global = GlobalAlloc(GMEM_MOVEABLE, data.len().max(1)).map_err(|_| fail("GlobalAlloc failed"))?;
        let pointer = GlobalLock(global);
        if pointer.is_null() {
            let _ = GlobalFree(Some(global));
            return Err(fail("GlobalLock failed"));
        }
        std::ptr::copy_nonoverlapping(data.as_ptr(), pointer.cast::<u8>(), data.len());
        let _ = GlobalUnlock(global);
        if SetClipboardData(fmt, Some(HANDLE(global.0))).is_err() {
            let _ = GlobalFree(Some(global));
            return Err(fail("SetClipboardData failed"));
        }
    }
    Ok(())
}

fn sequence_number() -> u32 {
    // SAFETY: no arguments.
    unsafe { GetClipboardSequenceNumber() }
}

fn capture(owner: HWND) -> Result<(Snapshot, Vec<Value>), MethodError> {
    let _open = Open::new(owner)?;
    let mut present = Vec::new();
    let mut fmt = 0u32;
    loop {
        // SAFETY: the clipboard is open.
        fmt = unsafe { EnumClipboardFormats(fmt) };
        if fmt == 0 {
            break;
        }
        present.push(fmt);
    }
    let mut formats = Vec::new();
    let mut slow = Vec::new();
    let mut bytes = 0usize;
    let mut concealed = false;
    for &fmt in &present {
        let name = if fmt >= 0xC000 { format_name(fmt) } else { String::new() };
        if !should_preserve(fmt, &present) || (CF_GDIOBJFIRST..=CF_GDIOBJLAST).contains(&fmt) {
            continue;
        }
        let started = Instant::now();
        // SAFETY: the clipboard is open.
        let handle = unsafe { GetClipboardData(fmt) };
        let took = started.elapsed();
        if took > SLOW_FORMAT {
            let label = if name.is_empty() { fmt.to_string() } else { name.clone() };
            slow.push(json!({"format": label, "ms": u64::try_from(took.as_millis()).unwrap_or(u64::MAX)}));
        }
        let is_concealed = name == CONCEALED_FORMAT;
        let data = match handle {
            Ok(h) if !h.0.is_null() => global_bytes(h),
            _ => None,
        };
        if data.is_none() && !is_concealed {
            continue;
        }
        concealed |= is_concealed;
        let data = data.unwrap_or_default();
        bytes += data.len();
        if bytes > MAX_SNAPSHOT_BYTES {
            return Err(MethodError::new(
                ErrorCode::Unavailable,
                "the clipboard holds too much data to keep",
            ));
        }
        formats.push(Format {
            format: fmt,
            name,
            data,
        });
    }
    Ok((
        Snapshot {
            formats,
            concealed,
            bytes,
        },
        slow,
    ))
}

fn write_text(owner: HWND, text: &str, transient: bool) -> Result<u32, MethodError> {
    {
        let _open = Open::new(owner)?;
        // SAFETY: the clipboard is open.
        unsafe { EmptyClipboard() }
            .map_err(|e| MethodError::new(ErrorCode::Internal, format!("EmptyClipboard: {e}")))?;
        let utf16: Vec<u8> = text
            .encode_utf16()
            .chain(std::iter::once(0))
            .flat_map(u16::to_le_bytes)
            .collect();
        put(CF_UNICODETEXT, &utf16)?;
        if transient {
            let zero = 0u32.to_le_bytes();
            put(registered(HISTORY_FORMAT), &zero)?;
            put(registered(CLOUD_FORMAT), &zero)?;
            put(registered(CONCEALED_FORMAT), &[0])?;
        }
    }
    Ok(sequence_number())
}

fn restore(owner: HWND, snapshot: &Snapshot) -> Result<(), MethodError> {
    let _open = Open::new(owner)?;
    // SAFETY: the clipboard is open.
    unsafe { EmptyClipboard() }.map_err(|e| MethodError::new(ErrorCode::Internal, format!("EmptyClipboard: {e}")))?;
    for f in &snapshot.formats {
        let fmt = if f.name.is_empty() {
            f.format
        } else {
            registered(&f.name)
        };
        let _ = put(fmt, &f.data); // a format that cannot be put back is skipped, like the Python code
    }
    Ok(())
}

fn read_text(owner: HWND) -> Result<Option<String>, MethodError> {
    let _open = Open::new(owner)?;
    // SAFETY: the clipboard is open.
    let Ok(handle) = (unsafe { GetClipboardData(CF_UNICODETEXT) }) else {
        return Ok(None);
    };
    let data = global_bytes(handle).unwrap_or_default();
    let units: Vec<u16> = data.as_chunks::<2>().0.iter().map(|c| u16::from_le_bytes(*c)).collect();
    let end = units.iter().position(|u| *u == 0).unwrap_or(units.len());
    Ok(Some(String::from_utf16_lossy(&units[..end])))
}

// ---- the clipboard thread --------------------------------------------------------------------------------------

enum Job {
    Capture(Responder),
    Write {
        text: String,
        transient: bool,
        responder: Responder,
    },
    Restore {
        handle: u64,
        responder: Responder,
    },
    Release {
        handle: u64,
        responder: Responder,
    },
    Text(Responder),
    /// Runs on the clipboard thread (with its owner window) for the desktop tools' `clipboard-*` commands.
    Call(Box<dyn FnOnce(HWND) + Send>),
}

struct Handle {
    jobs: Sender<Job>,
    thread_id: u32,
}

static THREAD: OnceLock<Result<Handle, String>> = OnceLock::new();
static START: Mutex<()> = Mutex::new(());

fn handle() -> Result<&'static Handle, MethodError> {
    if let Some(started) = THREAD.get() {
        return started
            .as_ref()
            .map_err(|e| MethodError::new(ErrorCode::Unavailable, e.clone()));
    }
    let _guard = START.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    THREAD
        .get_or_init(start_thread)
        .as_ref()
        .map_err(|e| MethodError::new(ErrorCode::Unavailable, e.clone()))
}

fn start_thread() -> Result<Handle, String> {
    let (jobs_tx, jobs_rx) = mpsc::channel::<Job>();
    let (ready_tx, ready_rx) = mpsc::channel::<Result<u32, String>>();
    std::thread::Builder::new()
        .name("clipboard".into())
        .spawn(move || run_thread(&jobs_rx, &ready_tx))
        .map_err(|e| format!("cannot start the clipboard thread: {e}"))?;
    match ready_rx.recv_timeout(START_TIMEOUT) {
        Ok(Ok(thread_id)) => Ok(Handle {
            jobs: jobs_tx,
            thread_id,
        }),
        Ok(Err(e)) => Err(e),
        Err(_) => Err("the clipboard thread did not start".into()),
    }
}

unsafe extern "system" fn window_proc(
    hwnd: HWND,
    msg: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> windows::Win32::Foundation::LRESULT {
    // SAFETY: the default handling, with the arguments Windows gave us.
    unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) }
}

fn create_window() -> Result<HWND, String> {
    // SAFETY: plain Win32 calls; the class name is a static wide string.
    unsafe {
        let instance = GetModuleHandleW(None).map_err(|e| format!("GetModuleHandle: {e}"))?;
        let class = WNDCLASSW {
            lpfnWndProc: Some(window_proc),
            hInstance: instance.into(),
            lpszClassName: w!("DictatorNativeClipboard"),
            ..Default::default()
        };
        if RegisterClassW(&raw const class) == 0 {
            return Err(format!("RegisterClass failed ({:?})", GetLastError()));
        }
        CreateWindowExW(
            WINDOW_EX_STYLE(0),
            w!("DictatorNativeClipboard"),
            w!(""),
            WINDOW_STYLE(0),
            0,
            0,
            0,
            0,
            Some(HWND_MESSAGE),
            None,
            Some(instance.into()),
            None,
        )
        .map_err(|e| format!("CreateWindow: {e}"))
    }
}

fn run_thread(jobs: &Receiver<Job>, ready: &Sender<Result<u32, String>>) {
    let window = match create_window() {
        Ok(w) => w,
        Err(e) => {
            let _ = ready.send(Err(e));
            return;
        }
    };
    let mut msg = MSG::default();
    // SAFETY: creates this thread's message queue so posted wake-ups are not lost.
    unsafe {
        let _ = PeekMessageW(&raw mut msg, None, WM_APP, WM_APP, PM_NOREMOVE);
        let _ = ready.send(Ok(GetCurrentThreadId()));
    }
    let mut store = Store::starting_at(handle_base());
    loop {
        // SAFETY: a standard message loop on the thread that owns the window.
        let got = unsafe { GetMessageW(&raw mut msg, None, 0, 0) };
        if got.0 <= 0 {
            break;
        }
        if msg.hwnd.0.is_null() && msg.message == WM_APP {
            while let Ok(job) = jobs.try_recv() {
                run_job(window, &mut store, job);
            }
        } else {
            // SAFETY: the message came from GetMessageW.
            unsafe {
                let _ = TranslateMessage(&raw const msg);
                DispatchMessageW(&raw const msg);
            }
        }
    }
    // SAFETY: our own window.
    let _ = unsafe { DestroyWindow(window) };
}

fn run_job(window: HWND, store: &mut Store, job: Job) {
    match job {
        Job::Capture(responder) => responder.reply(capture(window).map(|(snapshot, slow)| {
            let (concealed, formats, bytes) = (snapshot.concealed, snapshot.formats.len(), snapshot.bytes);
            let id = store.insert(snapshot);
            json!({"handle": id, "concealed": concealed, "formats": formats, "bytes": bytes, "slow": slow})
        })),
        Job::Write {
            text,
            transient,
            responder,
        } => {
            responder.reply(write_text(window, &text, transient).map(|sequence| json!({"sequence": sequence})));
        }
        Job::Restore { handle, responder } => {
            let outcome = match store.map.get(&handle) {
                None => Err(MethodError::bad_request("unknown clipboard handle")),
                Some(s) if s.concealed => Err(MethodError::bad_request("a concealed clipboard is never restored")),
                Some(s) => restore(window, s).map(|()| json!({})),
            };
            responder.reply(outcome);
        }
        Job::Release { handle, responder } => {
            responder.ok(json!({"released": store.remove(handle)}));
        }
        Job::Text(responder) => responder.reply(read_text(window).map(|text| json!({"text": text}))),
        Job::Call(work) => work(window),
    }
}

/// What `clipboard-get` finds.
#[derive(Debug, PartialEq, Eq)]
pub enum Contents {
    /// Marked private by the app that copied it (a password manager): never read.
    Concealed,
    NoText,
    Text(String),
}

/// Runs `work` on the clipboard thread and waits for its result.
fn on_thread<T: Send + 'static>(work: impl FnOnce(HWND) -> T + Send + 'static) -> Result<T, MethodError> {
    let (tx, rx) = mpsc::channel();
    let h = handle()?;
    let job = Job::Call(Box::new(move |window| {
        let _ = tx.send(work(window));
    }));
    h.jobs
        .send(job)
        .map_err(|_| MethodError::new(ErrorCode::Unavailable, "the clipboard thread has stopped"))?;
    // SAFETY: waking a thread of our own process that runs a message loop.
    unsafe { PostThreadMessageW(h.thread_id, WM_APP, WPARAM(0), LPARAM(0)) }
        .map_err(|e| log::warn!("cannot wake the clipboard thread: {e}"))
        .ok();
    rx.recv_timeout(Duration::from_secs(10))
        .map_err(|_| MethodError::new(ErrorCode::Timeout, "the clipboard did not answer"))
}

/// `clipboard-get`: the text, unless the clipboard is marked private (`CONCEALED_FORMAT` or the older
/// `Clipboard Viewer Ignore`).
pub fn read_for_agent() -> Result<Contents, MethodError> {
    on_thread(|window| {
        let _open = Open::new(window)?;
        // SAFETY: the clipboard is open.
        let concealed = [CONCEALED_FORMAT, "Clipboard Viewer Ignore"]
            .iter()
            .any(|name| unsafe { IsClipboardFormatAvailable(registered(name)) }.is_ok());
        if concealed {
            return Ok(Contents::Concealed);
        }
        // SAFETY: the clipboard is open.
        if unsafe { IsClipboardFormatAvailable(CF_UNICODETEXT) }.is_err() {
            return Ok(Contents::NoText);
        }
        // SAFETY: the clipboard is open.
        let Ok(handle) = (unsafe { GetClipboardData(CF_UNICODETEXT) }) else {
            return Ok(Contents::NoText);
        };
        let data = global_bytes(handle).unwrap_or_default();
        let units: Vec<u16> = data.as_chunks::<2>().0.iter().map(|c| u16::from_le_bytes(*c)).collect();
        let end = units.iter().position(|u| *u == 0).unwrap_or(units.len());
        Ok(Contents::Text(String::from_utf16_lossy(&units[..end])))
    })?
}

/// `clipboard-set`: replaces the clipboard with `text` (history and cloud sync as the user has them).
pub fn set_for_agent(text: &str) -> Result<(), MethodError> {
    let text = text.to_owned();
    on_thread(move |window| write_text(window, &text, false).map(|_| ()))?
}

/// `clipboard-clear`.
pub fn clear_for_agent() -> Result<(), MethodError> {
    on_thread(|window| {
        let _open = Open::new(window)?;
        // SAFETY: the clipboard is open.
        unsafe { EmptyClipboard() }.map_err(|e| MethodError::new(ErrorCode::Internal, format!("EmptyClipboard: {e}")))
    })?
}

// ---- protocol --------------------------------------------------------------------------------------------------

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct WriteParams {
    text: String,
    #[serde(default)]
    transient: bool,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct HandleParams {
    handle: u64,
}

pub fn register(registry: &mut Registry) {
    registry.feature("clipboard");
    registry.method("clipboard.sequence", |_, params| {
        parse_params::<NoParams>(params)?;
        Ok(json!({"sequence": sequence_number()}))
    });
    registry.deferred("clipboard.capture", |_, params, responder| {
        match parse_params::<NoParams>(params) {
            Ok(NoParams {}) => dispatch(Job::Capture(responder)),
            Err(e) => responder.err(e),
        }
    });
    registry.deferred("clipboard.write", |_, params, responder| {
        match parse_params::<WriteParams>(params) {
            Ok(p) => dispatch(Job::Write {
                text: p.text,
                transient: p.transient,
                responder,
            }),
            Err(e) => responder.err(e),
        }
    });
    registry.deferred("clipboard.restore", |_, params, responder| {
        match parse_params::<HandleParams>(params) {
            Ok(p) => dispatch(Job::Restore {
                handle: p.handle,
                responder,
            }),
            Err(e) => responder.err(e),
        }
    });
    registry.deferred("clipboard.release", |_, params, responder| {
        match parse_params::<HandleParams>(params) {
            Ok(p) => dispatch(Job::Release {
                handle: p.handle,
                responder,
            }),
            Err(e) => responder.err(e),
        }
    });
    registry.deferred("clipboard.text", |_, params, responder| {
        match parse_params::<NoParams>(params) {
            Ok(NoParams {}) => dispatch(Job::Text(responder)),
            Err(e) => responder.err(e),
        }
    });
}

/// Hands a job to the clipboard thread; when that is not possible the job's responder answers the error.
fn dispatch(job: Job) {
    if let Err((Some(responder), error)) = submit_or_return(job) {
        responder.err(error);
    }
}

fn submit_or_return(job: Job) -> Result<(), (Option<Responder>, MethodError)> {
    let h = match handle() {
        Ok(h) => h,
        Err(e) => return Err((responder_of(job), e)),
    };
    match h.jobs.send(job) {
        Ok(()) => {
            // SAFETY: waking a thread of our own process that runs a message loop.
            unsafe { PostThreadMessageW(h.thread_id, WM_APP, WPARAM(0), LPARAM(0)) }
                .map_err(|e| {
                    // The job is already queued: the thread picks it up on its next wake-up, so only log.
                    log::warn!("cannot wake the clipboard thread: {e}");
                })
                .ok();
            Ok(())
        }
        Err(mpsc::SendError(job)) => Err((
            responder_of(job),
            MethodError::new(ErrorCode::Unavailable, "the clipboard thread has stopped"),
        )),
    }
}

fn responder_of(job: Job) -> Option<Responder> {
    match job {
        Job::Capture(r) | Job::Text(r) => Some(r),
        Job::Write { responder, .. } | Job::Restore { responder, .. } | Job::Release { responder, .. } => {
            Some(responder)
        }
        Job::Call(_) => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn snapshot(bytes: usize) -> Snapshot {
        Snapshot {
            formats: Vec::new(),
            concealed: false,
            bytes,
        }
    }

    #[test]
    fn windows_synthesized_formats_are_not_kept_when_their_source_is_present() {
        let present = [CF_UNICODETEXT, CF_TEXT, CF_OEMTEXT, CF_LOCALE, 0xC123];
        assert!(should_preserve(CF_UNICODETEXT, &present));
        assert!(!should_preserve(CF_TEXT, &present));
        assert!(!should_preserve(CF_OEMTEXT, &present));
        assert!(!should_preserve(CF_LOCALE, &present));
        assert!(should_preserve(0xC123, &present));
        // plain CF_TEXT with no Unicode text beside it is kept
        assert!(should_preserve(CF_TEXT, &[CF_TEXT]));
    }

    #[test]
    fn gdi_handle_formats_are_skipped_unless_synthesized_from_a_present_format() {
        assert!(!should_preserve(CF_PALETTE, &[CF_PALETTE]));
        assert!(!should_preserve(CF_BITMAP, &[CF_BITMAP]));
        assert!(!should_preserve(CF_ENHMETAFILE, &[CF_ENHMETAFILE]));
        assert!(!should_preserve(CF_BITMAP, &[CF_BITMAP, CF_DIB]));
        assert!(should_preserve(CF_DIB, &[CF_BITMAP, CF_DIB]));
    }

    #[test]
    fn handles_start_where_this_process_says_and_stay_exact_in_json() {
        let base = handle_base();
        assert!(base < 1 << 52);
        let mut store = Store::starting_at(base);
        assert_eq!(store.insert(snapshot(1)), base + 1);
        assert_eq!(store.insert(snapshot(1)), base + 2);
    }

    #[test]
    fn the_store_keeps_at_most_eight_captures_and_drops_the_oldest() {
        let mut store = Store::default();
        let ids: Vec<u64> = (0..10).map(|_| store.insert(snapshot(1))).collect();
        assert_eq!(store.map.len(), MAX_SNAPSHOTS);
        assert!(!store.map.contains_key(&ids[0]));
        assert!(!store.map.contains_key(&ids[1]));
        assert!(store.map.contains_key(&ids[9]));
        assert_eq!(store.bytes, MAX_SNAPSHOTS);
    }

    #[test]
    fn the_store_drops_old_captures_over_the_byte_budget_but_keeps_the_newest() {
        let mut store = Store::default();
        let first = store.insert(snapshot(MAX_SNAPSHOT_BYTES / 2 + 1));
        let second = store.insert(snapshot(MAX_SNAPSHOT_BYTES / 2 + 1));
        assert!(!store.map.contains_key(&first));
        assert!(store.map.contains_key(&second));
        let huge = store.insert(snapshot(MAX_SNAPSHOT_BYTES * 2));
        assert!(store.map.contains_key(&huge));
        assert_eq!(store.map.len(), 1);
    }

    #[test]
    fn release_frees_a_capture_once() {
        let mut store = Store::default();
        let id = store.insert(snapshot(5));
        assert!(store.remove(id));
        assert!(!store.remove(id));
        assert_eq!(store.bytes, 0);
    }
}
