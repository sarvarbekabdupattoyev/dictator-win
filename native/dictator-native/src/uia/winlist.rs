//! Windows and processes as the desktop tools list them: ports of `UIADriver.windows/_describe/running`,
//! `winutil.process_path/process_elevated` and `list-displays`. Runs on the `uia` thread.

use std::collections::HashMap;

use serde_json::{Value, json};
use windows::Win32::Foundation::{CloseHandle, HANDLE, HWND, LPARAM, RECT, TRUE};
use windows::Win32::Graphics::Dwm::{DWMWA_CLOAKED, DwmGetWindowAttribute};
use windows::Win32::Graphics::Gdi::{EnumDisplayMonitors, GetMonitorInfoW, HDC, HMONITOR, MONITORINFO, MONITORINFOEXW};
use windows::Win32::Security::{GetTokenInformation, TOKEN_ELEVATION, TOKEN_QUERY, TokenElevation};
use windows::Win32::Storage::FileSystem::{GetFileVersionInfoSizeW, GetFileVersionInfoW, VerQueryValueW};
use windows::Win32::System::ProcessStatus::EnumProcesses;
use windows::Win32::System::Threading::{
    OpenProcess, OpenProcessToken, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION, QueryFullProcessImageNameW,
};
use windows::Win32::UI::HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI};
use windows::Win32::UI::WindowsAndMessaging::{
    EnumChildWindows, EnumWindows, GW_OWNER, GetClassNameW, GetWindow, GetWindowRect, GetWindowTextW,
    GetWindowThreadProcessId, IsIconic, IsWindow, IsWindowVisible,
};
use windows::core::{BOOL, PCWSTR, PWSTR};

use super::format::short;

/// Shell windows that are never listed (`_SKIP_CLASSES`).
const SKIP_CLASSES: [&str; 4] = ["Progman", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "WorkerW"];

/// One listed top-level window (`_describe`).
#[derive(Debug, Clone)]
pub struct Win {
    pub hwnd: u64,
    pub title: String,
    pub pid: u32,
    pub owner_pid: u32,
    pub exe: String,
    pub app: String,
    pub class: String,
    pub rect: [i64; 4],
    pub minimized: bool,
}

impl Win {
    /// The dictionary `windows()` gives Python (`hwnd` as a number; commands turn it into hex themselves).
    pub fn json(&self) -> Value {
        json!({
            "hwnd": self.hwnd, "title": self.title, "pid": self.pid, "owner_pid": self.owner_pid,
            "exe": self.exe, "app": self.app, "class": self.class, "rect": self.rect, "minimized": self.minimized,
        })
    }

    /// The same with a hex handle and a shortened title: an entry of `list-windows`.
    pub fn listed(&self) -> Value {
        json!({
            "hwnd": super::format::hex(self.hwnd), "title": short(&self.title, 120), "pid": self.pid,
            "owner_pid": self.owner_pid, "exe": self.exe, "app": self.app, "class": self.class, "rect": self.rect,
            "minimized": self.minimized,
        })
    }
}

pub fn hwnd_of(value: u64) -> HWND {
    HWND(value as usize as *mut core::ffi::c_void)
}

fn wide(buffer: &[u16], len: i32) -> String {
    let len = usize::try_from(len).unwrap_or(0).min(buffer.len());
    String::from_utf16_lossy(&buffer[..len])
}

pub fn window_title(hwnd: HWND) -> String {
    let mut buffer = [0u16; 1024];
    // SAFETY: the buffer outlives the call.
    let len = unsafe { GetWindowTextW(hwnd, &mut buffer) };
    wide(&buffer, len)
}

pub fn window_class(hwnd: HWND) -> String {
    let mut buffer = [0u16; 256];
    // SAFETY: as above.
    let len = unsafe { GetClassNameW(hwnd, &mut buffer) };
    wide(&buffer, len)
}

pub fn window_pid(hwnd: HWND) -> u32 {
    let mut pid = 0u32;
    // SAFETY: `pid` outlives the call.
    unsafe { GetWindowThreadProcessId(hwnd, Some(&raw mut pid)) };
    pid
}

fn cloaked(hwnd: HWND) -> bool {
    let mut value = 0u32;
    // SAFETY: `value` is a DWORD, as DWMWA_CLOAKED wants.
    let result =
        unsafe { DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, (&raw mut value).cast(), size_of::<u32>() as u32) };
    result.is_ok() && value != 0
}

/// The full image path of a process ("" when it cannot be read).
pub fn process_path(pid: u32) -> String {
    // SAFETY: plain Win32 calls; the handle is closed on every path.
    unsafe {
        let Ok(process) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) else {
            return String::new();
        };
        let mut buffer = vec![0u16; 32768];
        let mut len = u32::try_from(buffer.len()).unwrap_or(0);
        let ok =
            QueryFullProcessImageNameW(process, PROCESS_NAME_WIN32, PWSTR(buffer.as_mut_ptr()), &raw mut len).is_ok();
        let _ = CloseHandle(process);
        if ok {
            String::from_utf16_lossy(&buffer[..len as usize])
        } else {
            String::new()
        }
    }
}

pub fn base_name(path: &str) -> String {
    path.rsplit(['\\', '/']).next().unwrap_or("").to_owned()
}

/// `winutil.process_elevated`: `Some(true/false)` from the token, `None` when Windows will not say.
pub fn process_elevated(pid: u32) -> Option<bool> {
    // SAFETY: plain Win32 calls; handles are closed on every path.
    unsafe {
        let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?;
        let result = token_elevated(process);
        let _ = CloseHandle(process);
        result
    }
}

/// # Safety
/// `process` must be a valid process handle.
unsafe fn token_elevated(process: HANDLE) -> Option<bool> {
    let mut token = HANDLE::default();
    // SAFETY: the caller guarantees the handle; `token` is closed below.
    unsafe {
        OpenProcessToken(process, TOKEN_QUERY, &raw mut token).ok()?;
        let mut elevation = TOKEN_ELEVATION::default();
        let mut size = 0u32;
        let ok = GetTokenInformation(
            token,
            TokenElevation,
            Some((&raw mut elevation).cast()),
            size_of::<TOKEN_ELEVATION>() as u32,
            &raw mut size,
        )
        .is_ok();
        let _ = CloseHandle(token);
        ok.then_some(elevation.TokenIsElevated != 0)
    }
}

/// `FileDescription` of an executable's version resource, when there is a short one.
fn file_description(path: &str) -> Option<String> {
    let wide_path: Vec<u16> = path.encode_utf16().chain(Some(0)).collect();
    // SAFETY: the buffers outlive the calls; VerQueryValueW returns pointers into `data`, read before it drops.
    unsafe {
        let size = GetFileVersionInfoSizeW(PCWSTR(wide_path.as_ptr()), None);
        if size == 0 || size > 4 * 1024 * 1024 {
            return None;
        }
        let mut data = vec![0u8; size as usize];
        GetFileVersionInfoW(PCWSTR(wide_path.as_ptr()), None, size, data.as_mut_ptr().cast()).ok()?;
        let mut ptr: *mut core::ffi::c_void = std::ptr::null_mut();
        let mut len = 0u32;
        let translation: Vec<u16> = "\\VarFileInfo\\Translation".encode_utf16().chain(Some(0)).collect();
        if !VerQueryValueW(
            data.as_ptr().cast(),
            PCWSTR(translation.as_ptr()),
            &raw mut ptr,
            &raw mut len,
        )
        .as_bool()
            || len < 4
            || ptr.is_null()
        {
            return None;
        }
        let pair = std::slice::from_raw_parts(ptr.cast::<u16>(), 2);
        let key = format!("\\StringFileInfo\\{:04x}{:04x}\\FileDescription", pair[0], pair[1]);
        let key: Vec<u16> = key.encode_utf16().chain(Some(0)).collect();
        let mut text: *mut core::ffi::c_void = std::ptr::null_mut();
        let mut chars = 0u32;
        if !VerQueryValueW(
            data.as_ptr().cast(),
            PCWSTR(key.as_ptr()),
            &raw mut text,
            &raw mut chars,
        )
        .as_bool()
            || chars == 0
            || text.is_null()
        {
            return None;
        }
        let units = std::slice::from_raw_parts(text.cast::<u16>(), chars as usize);
        let end = units.iter().position(|&u| u == 0).unwrap_or(units.len());
        Some(String::from_utf16_lossy(&units[..end]))
    }
}

/// Window lister with the app-name cache (`_descriptions`).
#[derive(Default)]
pub struct Lister {
    names: HashMap<String, String>,
}

impl Lister {
    /// `_app_name`: the file description (when 1..=60 characters), else the file name without its extension.
    pub fn app_name(&mut self, path: &str) -> String {
        if path.is_empty() {
            return "unknown".into();
        }
        if let Some(name) = self.names.get(path) {
            return name.clone();
        }
        let base = base_name(path);
        let mut name = base.rsplit_once('.').map_or(base.clone(), |(stem, _)| stem.to_owned());
        if let Some(desc) = file_description(path) {
            let trimmed = desc.trim();
            if !trimmed.is_empty() && trimmed.chars().count() <= 60 {
                name = trimmed.to_owned();
            }
        }
        self.names.insert(path.to_owned(), name.clone());
        name
    }

    /// Every visible, titled, un-owned, un-cloaked top-level window (`windows()`).
    pub fn windows(&mut self) -> Vec<Win> {
        let mut handles: Vec<HWND> = Vec::new();
        unsafe extern "system" fn visit(hwnd: HWND, lparam: LPARAM) -> BOOL {
            // SAFETY: lparam is the address of the Vec below, alive for the whole EnumWindows call.
            let handles = unsafe { &mut *(lparam.0 as *mut Vec<HWND>) };
            handles.push(hwnd);
            TRUE
        }
        // SAFETY: the callback only touches the Vec passed through lparam.
        unsafe {
            let _ = EnumWindows(Some(visit), LPARAM((&raw mut handles) as isize));
        }
        let mut found = Vec::new();
        for hwnd in handles {
            // SAFETY: plain Win32 queries on a handle that may be stale (they then just fail).
            let (shown, owned) = unsafe {
                (
                    IsWindowVisible(hwnd).as_bool(),
                    GetWindow(hwnd, GW_OWNER).is_ok_and(|w| !w.0.is_null()),
                )
            };
            if !shown || owned {
                continue;
            }
            let title = window_title(hwnd);
            let class = window_class(hwnd);
            if title.is_empty() || SKIP_CLASSES.contains(&class.as_str()) || cloaked(hwnd) {
                continue;
            }
            found.push(self.describe_with(hwnd, title, class));
        }
        found
    }

    /// `_describe` for one handle.
    pub fn describe(&mut self, hwnd: HWND) -> Win {
        let title = window_title(hwnd);
        let class = window_class(hwnd);
        self.describe_with(hwnd, title, class)
    }

    fn describe_with(&mut self, hwnd: HWND, title: String, class: String) -> Win {
        let owner = window_pid(hwnd);
        let mut pid = owner;
        if class == "ApplicationFrameWindow" {
            // a packaged app: the real process owns the CoreWindow child
            let mut children: Vec<HWND> = Vec::new();
            unsafe extern "system" fn visit(child: HWND, lparam: LPARAM) -> BOOL {
                // SAFETY: lparam is the address of the Vec below.
                let children = unsafe { &mut *(lparam.0 as *mut Vec<HWND>) };
                children.push(child);
                TRUE
            }
            // SAFETY: as in `windows`.
            unsafe {
                let _ = EnumChildWindows(Some(hwnd), Some(visit), LPARAM((&raw mut children) as isize));
            }
            if let Some(real) = children.iter().map(|c| window_pid(*c)).find(|p| *p != owner) {
                pid = real;
            }
        }
        let path = process_path(pid);
        let mut rect = RECT::default();
        // SAFETY: `rect` outlives the call.
        let have_rect = unsafe { GetWindowRect(hwnd, &raw mut rect) }.is_ok();
        let rect = if have_rect {
            [
                i64::from(rect.left),
                i64::from(rect.top),
                i64::from(rect.right - rect.left),
                i64::from(rect.bottom - rect.top),
            ]
        } else {
            [0; 4]
        };
        let exe = base_name(&path).to_lowercase();
        Win {
            hwnd: hwnd.0 as usize as u64,
            title,
            pid,
            owner_pid: owner,
            exe: if exe.is_empty() { "?".into() } else { exe },
            app: self.app_name(&path),
            class,
            rect,
            // SAFETY: plain query.
            minimized: unsafe { IsIconic(hwnd).as_bool() },
        }
    }
}

pub fn is_window(hwnd: u64) -> bool {
    // SAFETY: plain query on a possibly stale handle.
    unsafe { IsWindow(Some(hwnd_of(hwnd))).as_bool() }
}

/// `running`: some process has this image name (lower case, with `.exe`).
pub fn running(exe: &str) -> bool {
    let exe = exe.to_lowercase();
    let mut pids = vec![0u32; 8192];
    let mut bytes = 0u32;
    // SAFETY: the buffer and its byte size describe the same allocation.
    let ok = unsafe { EnumProcesses(pids.as_mut_ptr(), (pids.len() * 4) as u32, &raw mut bytes) }.is_ok();
    if !ok {
        return false;
    }
    let count = (bytes as usize / 4).min(pids.len());
    pids[..count]
        .iter()
        .any(|&pid| pid != 0 && base_name(&process_path(pid)).to_lowercase() == exe)
}

/// `list-displays`.
pub fn displays() -> Vec<Value> {
    let mut monitors: Vec<HMONITOR> = Vec::new();
    unsafe extern "system" fn visit(monitor: HMONITOR, _dc: HDC, _rect: *mut RECT, lparam: LPARAM) -> BOOL {
        // SAFETY: lparam is the address of the Vec below.
        let monitors = unsafe { &mut *(lparam.0 as *mut Vec<HMONITOR>) };
        monitors.push(monitor);
        TRUE
    }
    // SAFETY: the callback only touches the Vec passed through lparam.
    unsafe {
        let _ = EnumDisplayMonitors(None, None, Some(visit), LPARAM((&raw mut monitors) as isize));
    }
    let mut out = Vec::new();
    for monitor in monitors {
        let mut info = MONITORINFOEXW::default();
        info.monitorInfo.cbSize = size_of::<MONITORINFOEXW>() as u32;
        // SAFETY: `info` is a MONITORINFOEXW with its size set; MONITORINFOEXW starts with a MONITORINFO.
        let ok = unsafe { GetMonitorInfoW(monitor, (&raw mut info).cast::<MONITORINFO>()) }.as_bool();
        if !ok {
            continue;
        }
        let (mut dpi_x, mut dpi_y) = (0u32, 0u32);
        // SAFETY: both outputs outlive the call.
        let dpi_ok = unsafe { GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, &raw mut dpi_x, &raw mut dpi_y) }.is_ok();
        let dpi = if dpi_ok { dpi_x } else { 96 };
        let m = info.monitorInfo.rcMonitor;
        let w = info.monitorInfo.rcWork;
        let device_end = info
            .szDevice
            .iter()
            .position(|&u| u == 0)
            .unwrap_or(info.szDevice.len());
        let scale = (f64::from(dpi) / 96.0 * 100.0).round() / 100.0;
        out.push(json!({
            "device": String::from_utf16_lossy(&info.szDevice[..device_end]),
            "primary": info.monitorInfo.dwFlags & 1 != 0,
            "rect": [m.left, m.top, m.right - m.left, m.bottom - m.top],
            "work_area": [w.left, w.top, w.right, w.bottom],
            "scale": scale,
        }));
    }
    out
}
