//! The read-only desktop commands (`OBSERVE_COMMANDS` of `winctl/desktop.py`), ports of the `_cmd_*` methods of
//! `winctl/uia.py`. Everything here runs on the `uia` thread, which owns the UI Automation client and the table of
//! snapshot refs.

use std::collections::{HashSet, VecDeque};
use std::hash::{BuildHasher, RandomState};
use std::time::{Duration, Instant};

use serde_json::{Map, Value, json};
use windows::Win32::Foundation::HANDLE;
use windows::Win32::System::Com::{CLSCTX_INPROC_SERVER, CoCreateInstance};
use windows::Win32::System::StationsAndDesktops::{
    CloseDesktop, DESKTOP_CONTROL_FLAGS, DESKTOP_READ_CONTROL, GetUserObjectInformationW, OpenInputDesktop, UOI_NAME,
};
use windows::Win32::System::Variant::VARIANT;
use windows::Win32::UI::Accessibility::*;
use windows::Win32::UI::WindowsAndMessaging::{GA_ROOT, GetAncestor, GetForegroundWindow};
use windows::core::{BSTR, Interface};

mod act;

use super::capture;
use super::format::{Info, hex, line, parse_int_auto, role_name, short};
use super::winlist::{Lister, Win, hwnd_of, is_window, process_elevated, window_class, window_pid};

pub use act::COMMANDS as ACT_COMMANDS;
pub const VERSION: &str = "1.0";
const MAX_SNAPSHOTS: usize = 6;
// `find` keeps its matches in a table of their own, so lookups (elements named by --name, wait's probes) never push
// out the snapshot whose refs the model is working with (winctl/uia.py MAX_LOOKUPS).
const MAX_LOOKUPS: usize = 16;
/// The tree text is cut here; Python cuts the whole answer at 60 000 characters anyway.
const TREE_LIMIT: usize = 64_000;
// wait --app ...: look again quickly at first (a dialog is usually there within 100 ms), then at the old pace
// (winctl/uia.py WAIT_POLLS).
const WAIT_POLLS_MS: [u64; 4] = [50, 100, 100, 250];
const CHANGED: &str = "that window closed or changed while the action waited (for approval); look again and retry";
const ELEMENT_GONE: i32 = -2_147_220_991; // UIA_E_ELEMENTNOTAVAILABLE
/// `uia.SCREENSHOT_BLIND`: no picture when the password fields can't be told.
const SCREENSHOT_BLIND: &str = "no screenshot: UI Automation could not say where this window's password fields are, \
                                and a picture is only taken when they can be blacked out. Read the window with \
                                snapshot instead.";
/// `uia.SCREENSHOT_SCALED`: Windows stretches a DPI-unaware window's picture, so its fields' rectangles don't fit.
const SCREENSHOT_SCALED: &str = "no screenshot: Windows scales this window (the app isn't DPI aware), so its password \
                                 fields can't be blacked out exactly. Read the window with snapshot instead.";
/// Windows whose accessibility tree is built on the first question (`uia._LAZY_TREES`): asked once more.
const LAZY_TREES: [&str; 2] = ["Chrome_WidgetWin_1", "MozillaWindowClass"];

/// A command failure the way `DesktopError` carries it: a message and whether retrying is safe.
#[derive(Debug, Clone, PartialEq)]
pub struct Fail {
    pub message: String,
    pub retry: &'static str,
}

impl Fail {
    pub fn new(message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
            retry: "no",
        }
    }

    pub fn safe(message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
            retry: "safe",
        }
    }

    fn failed(what: &str) -> Self {
        Self::new(format!("UI Automation failed: {}", short(what, 300)))
    }
}

impl From<windows::core::Error> for Fail {
    fn from(e: windows::core::Error) -> Self {
        if e.code().0 == ELEMENT_GONE {
            Self::safe("that element is gone; take a new snapshot")
        } else {
            Self::failed(&e.to_string())
        }
    }
}

type Res<T> = Result<T, Fail>;

/// `desktop.Parsed`.
#[derive(Debug, Default, Clone)]
pub struct Parsed {
    pub positional: Vec<String>,
    pub flags: Map<String, Value>,
}

impl Parsed {
    /// The flag as text ("" when absent; `true` reads as "True" like Python's `str(True)`).
    pub fn text(&self, name: &str) -> String {
        match self.flags.get(name) {
            Some(Value::String(s)) => s.clone(),
            Some(Value::Bool(true)) => "True".into(),
            _ => String::new(),
        }
    }

    /// Python truthiness of a flag.
    pub fn has(&self, name: &str) -> bool {
        match self.flags.get(name) {
            Some(Value::String(s)) => !s.is_empty(),
            Some(Value::Bool(b)) => *b,
            Some(Value::Null) | None => false,
            Some(_) => true,
        }
    }

    pub fn int(&self, name: &str, default: i64, lo: i64, hi: i64) -> Res<i64> {
        let Some(raw) = self.flags.get(name) else {
            return Ok(default);
        };
        let flag = name.replace('_', "-");
        let text = match raw {
            Value::String(s) => s.clone(),
            Value::Bool(true) => "True".into(),
            other => other.to_string(),
        };
        let value: i64 = text
            .trim()
            .parse()
            .map_err(|_| Fail::new(format!("--{flag} must be a whole number")))?;
        if !(lo..=hi).contains(&value) {
            return Err(Fail::new(format!("--{flag} must be from {lo} to {hi}")));
        }
        Ok(value)
    }

    pub fn refs(&self) -> Vec<&str> {
        self.positional
            .iter()
            .filter(|p| p.starts_with('@'))
            .map(String::as_str)
            .collect()
    }

    fn non_refs(&self) -> Vec<&String> {
        self.positional.iter().filter(|p| !p.starts_with('@')).collect()
    }
}

/// The windows `target()` pinned in Python.
#[derive(Debug, Default, Clone)]
pub struct Pin {
    pub hwnds: Vec<u64>,
    pub owners: Vec<u32>,
}

/// `@s1a2b3c4:e12` -> (`s1a2b3c4`, 12).
pub fn parse_ref(text: &str) -> Option<(&str, usize)> {
    let body = text.strip_prefix('@')?;
    let (sid, element) = body.split_once(":e")?;
    let sid_ok = (7..=13).contains(&sid.len())
        && sid.starts_with('s')
        && sid.bytes().all(|b| b.is_ascii_digit() || b.is_ascii_lowercase());
    let element_ok = (1..=6).contains(&element.len()) && element.bytes().all(|b| b.is_ascii_digit());
    if !(sid_ok && element_ok) {
        return None;
    }
    Some((sid, element.parse().ok()?))
}

/// A command's deadline.
pub struct Clock {
    deadline: Instant,
}

impl Clock {
    pub fn new(limit: Duration) -> Self {
        Self {
            deadline: Instant::now() + limit,
        }
    }

    fn check(&self) -> Res<()> {
        if Instant::now() >= self.deadline {
            Err(Fail::failed("the command ran out of time"))
        } else {
            Ok(())
        }
    }
}

/// One program in `list-apps`: its exe, the answer being built, its pids and its window count.
type AppEntry = (String, Map<String, Value>, Vec<u32>, usize);

pub struct State {
    auto: IUIAutomation,
    pub lister: Lister,
    snapshots: VecDeque<(String, Vec<IUIAutomationElement>)>,
    lookups: VecDeque<(String, Vec<IUIAutomationElement>)>,
    counter: u64,
    hasher: RandomState,
    /// `input::halts()` when the request being run arrived (reader thread): a halt after that stops its keys, even
    /// one that came while the window was being brought to the front.
    pub halts_at_request: u64,
}

fn bool_of(v: &VARIANT) -> Option<bool> {
    bool::try_from(v).ok()
}

fn int_of(v: &VARIANT) -> Option<i32> {
    i32::try_from(v).ok()
}

fn text_of(v: &VARIANT) -> Option<String> {
    BSTR::try_from(v).ok().map(|b| bstr(&b))
}

fn bstr(b: &BSTR) -> String {
    String::from_utf16_lossy(b)
}

const CACHED: [UIA_PROPERTY_ID; 23] = [
    UIA_NamePropertyId,
    UIA_ControlTypePropertyId,
    UIA_AutomationIdPropertyId,
    UIA_ClassNamePropertyId,
    UIA_BoundingRectanglePropertyId,
    UIA_IsEnabledPropertyId,
    UIA_IsOffscreenPropertyId,
    UIA_HasKeyboardFocusPropertyId,
    UIA_IsKeyboardFocusablePropertyId,
    UIA_IsPasswordPropertyId,
    UIA_ProcessIdPropertyId,
    UIA_IsInvokePatternAvailablePropertyId,
    UIA_IsTogglePatternAvailablePropertyId,
    UIA_IsValuePatternAvailablePropertyId,
    UIA_IsSelectionItemPatternAvailablePropertyId,
    UIA_IsExpandCollapsePatternAvailablePropertyId,
    UIA_IsScrollPatternAvailablePropertyId,
    UIA_IsRangeValuePatternAvailablePropertyId,
    UIA_ValueValuePropertyId,
    UIA_ValueIsReadOnlyPropertyId,
    UIA_ToggleToggleStatePropertyId,
    UIA_ExpandCollapseExpandCollapseStatePropertyId,
    UIA_SelectionItemIsSelectedPropertyId,
];

/// `_info` on a cached element.
fn info_of(el: &IUIAutomationElement) -> Info {
    // SAFETY: cached reads on an element built with these properties; failures read as "unknown".
    let get = |id: UIA_PROPERTY_ID| unsafe { el.GetCachedPropertyValue(id).ok() };
    let flag = |id: UIA_PROPERTY_ID| get(id).and_then(|v| bool_of(&v));
    let control_type = get(UIA_ControlTypePropertyId).and_then(|v| int_of(&v)).unwrap_or(0);
    let mut patterns: Vec<&'static str> = Vec::new();
    for (id, label) in [
        (UIA_IsInvokePatternAvailablePropertyId, "invoke"),
        (UIA_IsTogglePatternAvailablePropertyId, "toggle"),
        (UIA_IsValuePatternAvailablePropertyId, "value"),
        (UIA_IsSelectionItemPatternAvailablePropertyId, "select"),
        (UIA_IsExpandCollapsePatternAvailablePropertyId, "expand"),
        (UIA_IsRangeValuePatternAvailablePropertyId, "range"),
        (UIA_IsScrollPatternAvailablePropertyId, "scroll"),
    ] {
        if flag(id) == Some(true) {
            patterns.push(label);
        }
    }
    let mut states: Vec<&'static str> = Vec::new();
    if flag(UIA_HasKeyboardFocusPropertyId) == Some(true) {
        states.push("focused");
    }
    let enabled = flag(UIA_IsEnabledPropertyId);
    if enabled == Some(false) {
        states.push("disabled");
    }
    if flag(UIA_IsOffscreenPropertyId) == Some(true) {
        states.push("offscreen");
    }
    let mut value = String::new();
    if patterns.contains(&"value") {
        if flag(UIA_IsPasswordPropertyId) == Some(true) {
            value = "[hidden]".into();
            states.push("password");
        } else {
            value = get(UIA_ValueValuePropertyId)
                .and_then(|v| text_of(&v))
                .unwrap_or_default();
        }
        if flag(UIA_ValueIsReadOnlyPropertyId) == Some(true) {
            states.push("readonly");
        }
    }
    if patterns.contains(&"toggle") {
        states.push(match get(UIA_ToggleToggleStatePropertyId).and_then(|v| int_of(&v)) {
            Some(0) => "unchecked",
            Some(1) => "checked",
            _ => "mixed",
        });
    }
    if patterns.contains(&"expand")
        && let Some(state @ 0..=2) = get(UIA_ExpandCollapseExpandCollapseStatePropertyId).and_then(|v| int_of(&v))
    {
        states.push(if state == 0 { "collapsed" } else { "expanded" });
    }
    if patterns.contains(&"select") && flag(UIA_SelectionItemIsSelectedPropertyId) == Some(true) {
        states.push("selected");
    }
    // SAFETY: cached read, as above.
    let rect = unsafe { el.CachedBoundingRectangle() }.map_or_else(
        |_| Vec::new(),
        |r| {
            vec![
                i64::from(r.left),
                i64::from(r.top),
                i64::from(r.right - r.left),
                i64::from(r.bottom - r.top),
            ]
        },
    );
    let interactive = patterns.iter().any(|p| *p != "scroll")
        || (flag(UIA_IsKeyboardFocusablePropertyId) == Some(true) && enabled != Some(false));
    Info {
        role: role_name(control_type),
        name: get(UIA_NamePropertyId).and_then(|v| text_of(&v)).unwrap_or_default(),
        automation_id: get(UIA_AutomationIdPropertyId)
            .and_then(|v| text_of(&v))
            .unwrap_or_default(),
        class: get(UIA_ClassNamePropertyId)
            .and_then(|v| text_of(&v))
            .unwrap_or_default(),
        patterns,
        states,
        value,
        rect,
        interactive,
    }
}

fn children_of(el: &IUIAutomationElement) -> Vec<IUIAutomationElement> {
    // SAFETY: cached read; a leaf or a failure gives no children.
    unsafe {
        let Ok(array) = el.GetCachedChildren() else {
            return Vec::new();
        };
        array_items(&array)
    }
}

fn array_items(array: &IUIAutomationElementArray) -> Vec<IUIAutomationElement> {
    // SAFETY: plain reads of an array we own.
    unsafe {
        let len = array.Length().unwrap_or(0);
        (0..len).filter_map(|i| array.GetElement(i).ok()).collect()
    }
}

fn id_of(el: &IUIAutomationElement) -> String {
    // SAFETY: plain read.
    unsafe { el.CurrentAutomationId() }
        .map(|s| bstr(&s))
        .unwrap_or_default()
}

/// The top-level window of an element, like `Control.GetTopLevelControl().NativeWindowHandle` (0 when none).
fn top_level_hwnd(auto: &IUIAutomation, el: &IUIAutomationElement) -> u64 {
    // SAFETY: plain UIA reads; failures end the walk.
    unsafe {
        let Ok(walker) = auto.ControlViewWalker() else {
            return 0;
        };
        let mut current = el.clone();
        for _ in 0..64 {
            if let Ok(handle) = current.CurrentNativeWindowHandle()
                && !handle.0.is_null()
            {
                let root = GetAncestor(handle, GA_ROOT);
                let chosen = if root.0.is_null() { handle } else { root };
                return chosen.0 as usize as u64;
            }
            match walker.GetParentElement(&current) {
                Ok(parent) => current = parent,
                Err(_) => return 0,
            }
        }
        0
    }
}

fn secure_desktop() -> bool {
    // SAFETY: plain Win32 calls; the desktop handle is closed on every path.
    unsafe {
        let Ok(desktop) = OpenInputDesktop(DESKTOP_CONTROL_FLAGS(0), false, DESKTOP_READ_CONTROL) else {
            return true; // the secure desktop cannot be opened by a normal process
        };
        let mut name = [0u16; 256];
        let mut needed = 0u32;
        let ok = GetUserObjectInformationW(
            HANDLE(desktop.0),
            UOI_NAME,
            Some(name.as_mut_ptr().cast()),
            size_of_val(&name) as u32,
            Some(&raw mut needed),
        )
        .is_ok();
        let _ = CloseDesktop(desktop);
        if !ok {
            return false;
        }
        let end = name.iter().position(|&u| u == 0).unwrap_or(name.len());
        String::from_utf16_lossy(&name[..end]).to_lowercase() != "default"
    }
}

/// `time.strftime("%Y%m%d-%H%M%S")` in local time.
fn local_stamp() -> String {
    use windows::Win32::System::SystemInformation::GetLocalTime;
    // SAFETY: no arguments.
    let t = unsafe { GetLocalTime() };
    format!(
        "{:04}{:02}{:02}-{:02}{:02}{:02}",
        t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond
    )
}

impl State {
    pub fn new() -> Result<Self, String> {
        // SAFETY: COM was initialised on this thread by the caller.
        let auto: IUIAutomation =
            unsafe { CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER) }.map_err(|e| e.to_string())?;
        // A frozen app must not hold the helper for the default 20 s: bound each connection and transaction.
        // SAFETY: plain setters on the client object.
        unsafe {
            if let Ok(auto2) = auto.cast::<IUIAutomation2>() {
                let _ = auto2.SetConnectionTimeout(2000);
                let _ = auto2.SetTransactionTimeout(5000);
            }
        }
        Ok(Self {
            auto,
            lister: Lister::default(),
            snapshots: VecDeque::new(),
            lookups: VecDeque::new(),
            counter: 0,
            hasher: RandomState::new(),
            halts_at_request: crate::input::halts(),
        })
    }

    fn new_snapshot(&mut self) -> String {
        self.counter += 1;
        let sid = format!("s{:08x}", self.hasher.hash_one(self.counter) as u32);
        self.snapshots.push_back((sid.clone(), Vec::new()));
        while self.snapshots.len() > MAX_SNAPSHOTS {
            self.snapshots.pop_front();
        }
        sid
    }

    /// A table for `find`'s matches (`_new_snapshot(lookup=True)`).
    fn new_lookup(&mut self) -> String {
        self.counter += 1;
        let sid = format!("s{:08x}", self.hasher.hash_one(self.counter) as u32);
        self.lookups.push_back((sid.clone(), Vec::new()));
        while self.lookups.len() > MAX_LOOKUPS {
            self.lookups.pop_front();
        }
        sid
    }

    /// `_drop_snapshot`, for a probe whose ref nobody is given.
    fn drop_lookup(&mut self, sid: &str) {
        self.lookups.retain(|(s, _)| s != sid);
    }

    fn table_mut(&mut self, sid: &str) -> &mut Vec<IUIAutomationElement> {
        if let Some(index) = self.lookups.iter().position(|(s, _)| s == sid) {
            return &mut self.lookups[index].1;
        }
        let index = self.snapshots.iter().position(|(s, _)| s == sid).unwrap_or(0);
        &mut self.snapshots[index].1
    }

    /// `_element`.
    pub fn element(&self, reference: &str) -> Res<IUIAutomationElement> {
        let Some((sid, n)) = parse_ref(reference) else {
            return Err(Fail::new(format!(
                "{reference} isn't a ref; refs look like @s1a2b3c4:e12"
            )));
        };
        let Some((_, table)) = self.snapshots.iter().chain(self.lookups.iter()).find(|(s, _)| s == sid) else {
            return Err(Fail::safe(format!(
                "{reference} belongs to an old snapshot; take a new snapshot"
            )));
        };
        n.checked_sub(1)
            .and_then(|i| table.get(i))
            .cloned()
            .ok_or_else(|| Fail::safe(format!("{reference} isn't in that snapshot")))
    }

    fn cache_request(&self) -> Res<IUIAutomationCacheRequest> {
        // SAFETY: plain setters on a fresh request object.
        unsafe {
            let cr = self.auto.CreateCacheRequest()?;
            for id in CACHED {
                cr.AddProperty(id)?;
            }
            cr.SetTreeScope(TreeScope_Subtree)?;
            cr.SetTreeFilter(&self.auto.ControlViewCondition()?)?;
            cr.SetAutomationElementMode(AutomationElementMode_Full)?;
            Ok(cr)
        }
    }

    // ------------------------------------------------------------------ windows
    fn matching(&mut self, app: &str) -> Res<Vec<Win>> {
        let key = app.trim().to_lowercase();
        if key.is_empty() {
            return Err(Fail::new("--app needs a name"));
        }
        let wins = self.lister.windows();
        let stem = key.strip_suffix(".exe").unwrap_or(&key).to_owned();
        let stem_exe = format!("{stem}.exe");
        let exact: Vec<Win> = wins
            .iter()
            .filter(|w| w.exe == key || w.exe == stem_exe || w.app.to_lowercase() == key)
            .cloned()
            .collect();
        if !exact.is_empty() {
            return Ok(exact);
        }
        Ok(wins
            .into_iter()
            .filter(|w| w.title.to_lowercase().contains(&key))
            .collect())
    }

    fn window_by_handle(&mut self, raw: &str) -> Res<Win> {
        let Some(value) = parse_int_auto(raw).and_then(|v| u64::try_from(v).ok()) else {
            return Err(Fail::new("--window takes a window handle from list-windows"));
        };
        self.lister
            .windows()
            .into_iter()
            .find(|w| w.hwnd == value)
            .ok_or_else(|| Fail::safe(format!("no visible window {raw}; run list-windows")))
    }

    fn foreground(&mut self) -> Res<Win> {
        // SAFETY: no arguments.
        let front = unsafe { GetForegroundWindow() }.0 as usize as u64;
        self.lister
            .windows()
            .into_iter()
            .find(|w| w.hwnd == front)
            .ok_or_else(|| Fail::safe("no app window is in front; pass --app"))
    }

    /// `_pinned_windows`: each pinned window still open and still owned by the same process.
    pub fn pinned(&mut self, pin: &Pin) -> Res<Vec<Win>> {
        let mut out = Vec::new();
        for (i, hwnd) in pin.hwnds.iter().enumerate() {
            let owner = pin.owners.get(i).copied();
            let alive = is_window(*hwnd) && owner.is_none_or(|o| window_pid(hwnd_of(*hwnd)) == o);
            if !alive {
                return Err(Fail::safe(CHANGED));
            }
            out.push(self.lister.describe(hwnd_of(*hwnd)));
        }
        Ok(out)
    }

    /// `_target_windows`.
    fn target_windows(&mut self, parsed: &Parsed, pin: Option<&Pin>) -> Res<Vec<Win>> {
        if let Some(pin) = pin
            && !pin.hwnds.is_empty()
        {
            return self.pinned(pin);
        }
        if parsed.has("window") {
            return Ok(vec![self.window_by_handle(&parsed.text("window"))?]);
        }
        if parsed.has("app") {
            let wins = self.matching(&parsed.text("app"))?;
            if wins.is_empty() {
                return Err(Fail::safe(format!(
                    "no open window of {}; launch it or run list-apps",
                    parsed.text("app")
                )));
            }
            return Ok(wins);
        }
        Ok(vec![self.foreground()?])
    }

    // ------------------------------------------------------------------ dispatch
    pub fn run(
        &mut self,
        command: &str,
        parsed: &Parsed,
        pin: Option<&Pin>,
        stdin: Option<&str>,
        screenshot_dir: Option<&str>,
        clock: &Clock,
    ) -> Res<Value> {
        match command {
            "list-apps" => Ok(self.list_apps()),
            "list-windows" => self.list_windows(parsed),
            "list-displays" => Ok(json!({"displays": super::winlist::displays()})),
            "status" => Ok(Self::status()),
            "permissions" => Ok(json!({
                "accessibility": "granted (Windows needs no permission for UI Automation)",
                "elevated_apps": "refused: Dictator never elevates",
                "secure_surfaces": "refused: UAC, sign-in and credential prompts",
            })),
            "version" => Ok(json!({
                "name": "dictator-winctl", "version": VERSION,
                "uiautomation": format!("native {}", crate::VERSION),
            })),
            "snapshot" => self.snapshot(parsed, pin, clock),
            "find" => self.find(parsed, pin, clock),
            "get" => self.get(parsed),
            "is" => self.is(parsed),
            "list-surfaces" => self.list_surfaces(parsed, pin),
            "wait" => self.wait(parsed, clock),
            "screenshot" => self.screenshot(parsed, pin, screenshot_dir),
            other if act::COMMANDS.contains(&other) => self.act(other, parsed, stdin, pin),
            other => Err(Fail::new(format!("{other} isn't available on Windows"))),
        }
    }

    fn list_apps(&mut self) -> Value {
        let mut apps: Vec<AppEntry> = Vec::new();
        for w in self.lister.windows() {
            let index = if let Some(i) = apps.iter().position(|(exe, ..)| *exe == w.exe) {
                i
            } else {
                let mut entry = Map::new();
                entry.insert("app".into(), json!(w.app));
                entry.insert("exe".into(), json!(w.exe));
                entry.insert("pids".into(), json!([]));
                entry.insert("windows".into(), json!(0));
                entry.insert("titles".into(), json!([]));
                apps.push((w.exe.clone(), entry, Vec::new(), 0));
                apps.len() - 1
            };
            let (_, entry, pids, windows) = &mut apps[index];
            *windows += 1;
            if !pids.contains(&w.pid) {
                pids.push(w.pid);
            }
            if let Some(Value::Array(titles)) = entry.get_mut("titles")
                && titles.len() < 3
            {
                titles.push(json!(short(&w.title, 80)));
            }
        }
        let list: Vec<Value> = apps
            .into_iter()
            .map(|(_, mut entry, pids, windows)| {
                let elevated = pids.iter().any(|p| process_elevated(*p).is_none_or(|e| e));
                entry.insert("pids".into(), json!(pids));
                entry.insert("windows".into(), json!(windows));
                entry.insert("elevated".into(), json!(elevated));
                Value::Object(entry)
            })
            .collect();
        json!({"apps": list})
    }

    fn list_windows(&mut self, parsed: &Parsed) -> Res<Value> {
        let wins = if parsed.has("app") {
            self.matching(&parsed.text("app"))?
        } else {
            self.lister.windows()
        };
        Ok(json!({"windows": wins.iter().map(Win::listed).collect::<Vec<_>>()}))
    }

    fn status() -> Value {
        let elevated = process_elevated(std::process::id()).unwrap_or(false);
        json!({
            "platform": "windows", "backend": "UI Automation", "version": VERSION,
            "dictator_elevated": elevated, "secure_desktop": secure_desktop(),
            "pc_locked": crate::window::session_locked(), "physical_mouse": false,
        })
    }

    // ------------------------------------------------------------------ roots
    fn menubar_condition(&self) -> Res<IUIAutomationCondition> {
        // SAFETY: plain UIA call.
        Ok(unsafe {
            self.auto
                .CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(UIA_MenuBarControlTypeId.0))
        }?)
    }

    /// `_roots`: the elements a snapshot or find starts from, with the window each belongs to.
    fn roots(&mut self, parsed: &Parsed, pin: Option<&Pin>) -> Res<Vec<(IUIAutomationElement, Option<Win>)>> {
        if parsed.has("root") {
            return Ok(vec![(self.element(&parsed.text("root"))?, None)]);
        }
        let surface = if parsed.has("surface") {
            parsed.text("surface")
        } else {
            "window".into()
        };
        if !["window", "menubar", "menu"].contains(&surface.as_str()) {
            return Err(Fail::new("--surface must be window, menubar or menu"));
        }
        let wins = self.target_windows(parsed, pin)?;
        // SAFETY: plain UIA queries; every COM error becomes a `Fail`.
        unsafe {
            if surface == "menu" {
                let pids: HashSet<u32> = wins.iter().map(|w| w.pid).collect();
                let root = self.auto.GetRootElement()?;
                let by_type = self
                    .auto
                    .CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(UIA_MenuControlTypeId.0))?;
                let by_class = self
                    .auto
                    .CreatePropertyCondition(UIA_ClassNamePropertyId, &VARIANT::from("#32768"))?;
                let cond = self.auto.CreateOrCondition(&by_type, &by_class)?;
                let menus = array_items(&root.FindAll(TreeScope_Children, &cond)?);
                let mine: Vec<IUIAutomationElement> = menus
                    .iter()
                    .filter(|m| m.CurrentProcessId().is_ok_and(|p| pids.contains(&(p as u32))))
                    .cloned()
                    .collect();
                let chosen = if mine.is_empty() { menus } else { mine };
                if chosen.is_empty() {
                    return Err(Fail::safe("no menu is open; expand or click a menu first"));
                }
                return Ok(chosen.into_iter().map(|m| (m, None)).collect());
            }
            let mut roots = Vec::new();
            for w in wins {
                roots.push((self.auto.ElementFromHandle(hwnd_of(w.hwnd))?, w));
            }
            if surface == "menubar" {
                let cond = self.menubar_condition()?;
                let mut bars = Vec::new();
                for (el, w) in &roots {
                    let items = array_items(&el.FindAll(TreeScope_Descendants, &cond)?);
                    let real = items.iter().find(|b| id_of(b) != "SystemMenuBar");
                    if let Some(b) = real.or(items.first()) {
                        bars.push((b.clone(), Some(w.clone())));
                    }
                }
                if bars.is_empty() {
                    return Err(Fail::new(
                        "this app has no classic menu bar; use snapshot -i and its toolbar/menu buttons",
                    ));
                }
                return Ok(bars);
            }
            Ok(roots.into_iter().map(|(e, w)| (e, Some(w))).collect())
        }
    }

    fn build_cached(el: &IUIAutomationElement, cr: &IUIAutomationCacheRequest) -> Res<IUIAutomationElement> {
        // SAFETY: plain UIA call.
        Ok(unsafe { el.BuildUpdatedCache(cr) }?)
    }

    fn snapshot(&mut self, parsed: &Parsed, pin: Option<&Pin>, clock: &Clock) -> Res<Value> {
        let interactive = parsed.has("interactive");
        let compact = parsed.has("compact");
        // leave out what is scrolled off screen: fewer lines for the model to read (winctl/uia.py `_cmd_snapshot`)
        let visible = parsed.has("visible");
        let max_depth = parsed.int("max_depth", 12, 1, 40)? as usize;
        let limit = parsed.int("limit", 400, 1, 3000)? as usize;
        let sid = self.new_snapshot();
        let mut lines: Vec<String> = Vec::new();
        let mut count = 0usize;
        let mut hidden = 0usize;
        let mut truncated = false;
        let cr = self.cache_request()?;
        let mut windows_out = Vec::new();
        let roots = self.roots(parsed, pin)?;
        for (root, win) in roots {
            if let Some(win) = &win {
                windows_out.push(json!({
                    "hwnd": hex(win.hwnd), "title": short(&win.title, 120), "app": win.app, "pid": win.pid,
                }));
                lines.push(format!(
                    "window \"{}\" app={} hwnd={}",
                    short(&win.title, 120),
                    win.app,
                    hex(win.hwnd)
                ));
            }
            let cached = Self::build_cached(&root, &cr)?;
            let mut stack: Vec<(IUIAutomationElement, usize)> = vec![(cached, 0)];
            while let Some((el, depth)) = stack.pop() {
                clock.check()?;
                let info = info_of(&el);
                let mut shown = !interactive || info.interactive;
                if shown && visible && info.states.contains(&"offscreen") {
                    shown = false;
                    hidden += 1;
                }
                if shown {
                    if count >= limit {
                        truncated = true;
                        break;
                    }
                    count += 1;
                    self.table_mut(&sid).push(el.clone());
                    lines.push(format!(
                        "{}{}",
                        "  ".repeat(depth),
                        line(&format!("@{sid}:e{count}"), &info, compact)
                    ));
                }
                if depth + 1 < max_depth {
                    let next = if shown || !(interactive || visible) {
                        depth + 1
                    } else {
                        depth
                    };
                    for kid in children_of(&el).into_iter().rev() {
                        stack.push((kid, next));
                    }
                }
            }
            if truncated {
                break;
            }
        }
        let mut tree = lines.join("\n");
        if tree.chars().count() > TREE_LIMIT {
            tree = tree.chars().take(TREE_LIMIT).collect();
        }
        let mut out =
            json!({"snapshot": sid, "windows": windows_out, "elements": count, "truncated": truncated, "tree": tree});
        if visible {
            out["offscreen_left_out"] = json!(hidden);
        }
        Ok(out)
    }

    fn find(&mut self, parsed: &Parsed, pin: Option<&Pin>, clock: &Clock) -> Res<Value> {
        let name = parsed.text("name").to_lowercase();
        let role_raw = parsed.text("role").to_lowercase();
        let role = role_raw.strip_suffix("control").unwrap_or(&role_raw).to_owned();
        let aid = parsed.text("id");
        let text = parsed.text("text").to_lowercase();
        if name.is_empty() && role.is_empty() && aid.is_empty() && text.is_empty() {
            return Err(Fail::new("find needs --name, --role, --id or --text"));
        }
        let limit = if parsed.has("first") {
            1
        } else {
            parsed.int("limit", 50, 1, 500)? as usize
        };
        let cr = self.cache_request()?;
        let roots = self.roots(parsed, pin)?; // before the table: a window that isn't there must not cost a lookup
        let sid = self.new_lookup();
        let mut matches: Vec<Value> = Vec::new();
        for (root, _) in roots {
            let mut stack = vec![Self::build_cached(&root, &cr)?];
            while matches.len() < limit {
                clock.check()?;
                let Some(el) = stack.pop() else { break };
                let info = info_of(&el);
                let haystack = format!("{} {}", info.name, info.value).to_lowercase();
                if (name.is_empty() || info.name.to_lowercase().contains(&name))
                    && (role.is_empty() || info.role.to_lowercase() == role)
                    && (aid.is_empty() || info.automation_id == aid)
                    && (text.is_empty() || haystack.contains(&text))
                {
                    let table = self.table_mut(&sid);
                    table.push(el.clone());
                    let n = table.len();
                    let mut m = Map::new();
                    m.insert("ref".into(), json!(format!("@{sid}:e{n}")));
                    m.insert("role".into(), json!(info.role));
                    m.insert("name".into(), json!(short(&info.name, 120)));
                    if !info.value.is_empty() {
                        m.insert("value".into(), json!(short(&info.value, 120)));
                    }
                    m.insert("states".into(), json!(info.states));
                    m.insert("rect".into(), json!(info.rect));
                    matches.push(Value::Object(m));
                }
                stack.extend(children_of(&el).into_iter().rev());
            }
        }
        Ok(json!({"snapshot": sid, "matches": matches}))
    }

    // ------------------------------------------------------------------ get / is
    fn one_ref(parsed: &Parsed) -> Res<&str> {
        parsed
            .refs()
            .first()
            .copied()
            .ok_or_else(|| Fail::new("pass a ref from the latest snapshot, e.g. @s1a2b3c4:e12"))
    }

    /// `_props` (live reads, not the cache).
    fn props(el: &IUIAutomationElement) -> Res<Map<String, Value>> {
        // SAFETY: plain UIA reads on an element we hold.
        unsafe {
            let rect = el.CurrentBoundingRectangle()?;
            let control_type = el.CurrentControlType()?.0;
            let password = el.CurrentIsPassword().is_ok_and(|b| b.as_bool());
            let mut out = Map::new();
            out.insert("name".into(), json!(bstr(&el.CurrentName()?)));
            out.insert("role".into(), json!(role_name(control_type)));
            out.insert("automation_id".into(), json!(bstr(&el.CurrentAutomationId()?)));
            out.insert("class".into(), json!(bstr(&el.CurrentClassName()?)));
            out.insert("enabled".into(), json!(el.CurrentIsEnabled()?.as_bool()));
            out.insert("focused".into(), json!(el.CurrentHasKeyboardFocus()?.as_bool()));
            out.insert("offscreen".into(), json!(el.CurrentIsOffscreen()?.as_bool()));
            out.insert(
                "rect".into(),
                json!([rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top]),
            );
            if let Ok(value) = el.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId) {
                let text = if password {
                    "[hidden]".to_owned()
                } else {
                    short(&bstr(&value.CurrentValue()?), 2000)
                };
                out.insert("value".into(), json!(text));
                out.insert("readonly".into(), json!(value.CurrentIsReadOnly()?.as_bool()));
            }
            if let Ok(toggle) = el.GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId) {
                out.insert(
                    "checked".into(),
                    match toggle.CurrentToggleState()?.0 {
                        0 => json!(false),
                        1 => json!(true),
                        _ => json!("mixed"),
                    },
                );
            }
            if let Ok(ec) = el.GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId) {
                out.insert(
                    "expanded".into(),
                    json!(matches!(ec.CurrentExpandCollapseState()?.0, 1 | 2)),
                );
            }
            if let Ok(sel) = el.GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId) {
                out.insert("selected".into(), json!(sel.CurrentIsSelected()?.as_bool()));
            }
            if let Ok(range) = el.GetCurrentPatternAs::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId) {
                out.insert(
                    "range".into(),
                    json!({"value": range.CurrentValue()?, "min": range.CurrentMinimum()?, "max": range.CurrentMaximum()?}),
                );
            }
            Ok(out)
        }
    }

    fn get(&self, parsed: &Parsed) -> Res<Value> {
        let reference = Self::one_ref(parsed)?;
        let props = Self::props(&self.element(reference)?)?;
        let wanted = parsed.non_refs();
        if wanted.is_empty() {
            return Ok(Value::Object(props));
        }
        let mut out = Map::new();
        for key in wanted {
            out.insert(key.clone(), props.get(key).cloned().unwrap_or(Value::Null));
        }
        Ok(Value::Object(out))
    }

    fn is(&self, parsed: &Parsed) -> Res<Value> {
        let reference = Self::one_ref(parsed)?;
        let states = parsed.non_refs();
        if states.len() != 1 {
            return Err(Fail::new(
                "is takes a ref and one state: enabled, visible, focused, checked, selected, expanded, offscreen",
            ));
        }
        let p = Self::props(&self.element(reference)?)?;
        let flag = |key: &str| p.get(key).and_then(Value::as_bool).unwrap_or(false);
        let state = states[0].as_str();
        let value = match state {
            "enabled" => flag("enabled"),
            "visible" => !flag("offscreen"),
            "offscreen" => flag("offscreen"),
            "focused" => flag("focused"),
            "checked" => p.get("checked") == Some(&json!(true)),
            "selected" => p.get("selected") == Some(&json!(true)),
            "expanded" => p.get("expanded") == Some(&json!(true)),
            _ => return Err(Fail::new(format!("unknown state {state}"))),
        };
        Ok(json!({"ref": reference, "state": state, "value": value}))
    }

    fn list_surfaces(&mut self, parsed: &Parsed, pin: Option<&Pin>) -> Res<Value> {
        let wins = self.target_windows(parsed, pin)?;
        let cond = self.menubar_condition()?;
        let mut out = Vec::new();
        for w in wins {
            // SAFETY: plain UIA queries.
            let has_bar = unsafe {
                let el = self.auto.ElementFromHandle(hwnd_of(w.hwnd))?;
                array_items(&el.FindAll(TreeScope_Descendants, &cond)?)
                    .iter()
                    .any(|b| id_of(b) != "SystemMenuBar")
            };
            let mut surfaces = vec!["window"];
            if has_bar {
                surfaces.push("menubar");
            }
            out.push(json!({"hwnd": hex(w.hwnd), "title": short(&w.title, 120), "surfaces": surfaces}));
        }
        let mut menu = parsed.clone();
        menu.flags.insert("surface".into(), json!("menu"));
        let menu_open = self.roots(&menu, pin).is_ok();
        Ok(json!({"windows": out, "menu_open": menu_open}))
    }

    fn wait(&mut self, parsed: &Parsed, clock: &Clock) -> Res<Value> {
        if !parsed.positional.is_empty() && !(parsed.has("app") || parsed.has("window")) {
            let ms: i64 = parsed.positional[0]
                .trim()
                .parse()
                .map_err(|_| Fail::new("wait takes milliseconds, or --app with --name/--role"))?;
            if !(0..=30_000).contains(&ms) {
                return Err(Fail::new("wait is at most 30000 ms"));
            }
            std::thread::sleep(Duration::from_millis(ms as u64));
            return Ok(json!({"waited_ms": ms}));
        }
        let timeout = parsed.int("timeout", 10_000, 0, 30_000)? as u64;
        let gone = parsed.has("gone");
        let started = Instant::now();
        let deadline = started + Duration::from_millis(timeout);
        let mut probe = Parsed::default();
        for key in ["app", "window", "name", "role", "id", "text"] {
            if let Some(v) = parsed.flags.get(key) {
                probe.flags.insert(key.into(), v.clone());
            }
        }
        probe.flags.insert("first".into(), json!(true));
        let mut looks = 0usize;
        loop {
            clock.check()?;
            let found = if ["name", "role", "id", "text"].iter().any(|k| probe.has(k)) {
                self.find(&probe, None, clock).map(|v| {
                    if let Some(sid) = v["snapshot"].as_str() {
                        self.drop_lookup(sid); // nobody is given this probe's ref
                    }
                    v["matches"].as_array().is_some_and(|m| !m.is_empty())
                })
            } else {
                self.target_windows(&probe, None).map(|w| !w.is_empty())
            }
            .unwrap_or(false);
            if found != gone {
                return Ok(json!({"met": true, "waited_ms": started.elapsed().as_millis() as u64}));
            }
            if Instant::now() >= deadline {
                return Err(Fail::safe("the condition wasn't met in time"));
            }
            std::thread::sleep(Duration::from_millis(WAIT_POLLS_MS[looks.min(WAIT_POLLS_MS.len() - 1)]));
            looks += 1;
        }
    }

    fn screenshot(&mut self, parsed: &Parsed, pin: Option<&Pin>, dir: Option<&str>) -> Res<Value> {
        let dir = dir.ok_or_else(|| Fail::failed("no screenshot folder given"))?;
        let (hwnd, title) = if let Some(reference) = parsed.refs().first() {
            let el = self.element(reference)?;
            (top_level_hwnd(&self.auto, &el), String::new())
        } else {
            let win = self.target_windows(parsed, pin)?.remove(0);
            (win.hwnd, win.title)
        };
        let window = hwnd_of(hwnd);
        // a lazy tree is asked twice on the first look only
        let mut first = true;
        let (width, height, png, masked) = capture::capture_masked(window, || {
            let rects = self.password_rects(window, first);
            first = false;
            rects
        })
        .map_err(|e| {
            if e == SCREENSHOT_BLIND || e == SCREENSHOT_SCALED {
                Fail::new(&e)
            } else {
                Fail::safe(format!("no screenshot: {e}"))
            }
        })?;
        let folder = std::path::Path::new(dir);
        std::fs::create_dir_all(folder).map_err(|e| Fail::failed(&e.to_string()))?;
        self.counter += 1;
        let token = self.hasher.hash_one(self.counter) as u16;
        let path = folder.join(format!("window-{}-{token:04x}.png", local_stamp()));
        std::fs::write(&path, &png).map_err(|e| Fail::failed(&e.to_string()))?;
        let mut out = json!({
            "path": path.to_string_lossy(), "width": width, "height": height, "bytes": png.len(),
            "title": short(&title, 120),
            "note": "Saved on the PC. In docker mode copy it with mcp__macmcp__get_mac_file.",
        });
        if masked > 0 {
            out["masked"] = json!(masked);
            out["note"] = json!(format!(
                "Saved on the PC. In docker mode copy it with mcp__macmcp__get_mac_file. {masked} password field(s) \
                 are blacked out."
            ));
        }
        Ok(out)
    }

    /// Screen rectangles of every password field in a window (UIA IsPassword); `SCREENSHOT_BLIND` when UI
    /// Automation can't tell and `SCREENSHOT_SCALED` when the fields can't be placed on the picture: then no picture
    /// may be taken (`uia.password_rects`).
    fn password_rects(
        &self,
        hwnd: windows::Win32::Foundation::HWND,
        retry: bool,
    ) -> Result<Vec<capture::Rect>, String> {
        let mut rects = self.find_password_rects(hwnd)?;
        if rects.is_empty() && retry && LAZY_TREES.contains(&window_class(hwnd).as_str()) {
            std::thread::sleep(Duration::from_millis(200));
            rects = self.find_password_rects(hwnd)?;
        }
        if !rects.is_empty() && capture::scaled_by_windows(hwnd) {
            return Err(SCREENSHOT_SCALED.into());
        }
        Ok(rects)
    }

    fn find_password_rects(&self, hwnd: windows::Win32::Foundation::HWND) -> Result<Vec<capture::Rect>, String> {
        // SAFETY: plain UIA queries; any COM error means "can't tell".
        let found = unsafe {
            (|| -> windows::core::Result<Vec<capture::Rect>> {
                let root = self.auto.ElementFromHandle(hwnd)?;
                let cond = self
                    .auto
                    .CreatePropertyCondition(UIA_IsPasswordPropertyId, &VARIANT::from(true))?;
                let found = root.FindAll(TreeScope_Descendants, &cond)?;
                let mut rects = Vec::new();
                for i in 0..found.Length()? {
                    // every field must be read: one skipped would be one left visible
                    let r = found.GetElement(i)?.CurrentBoundingRectangle()?;
                    rects.push((r.left, r.top, r.right, r.bottom));
                }
                Ok(rects)
            })()
        };
        found.map_err(|_| SCREENSHOT_BLIND.to_string())
    }

    // ------------------------------------------------------------------ small methods for Python
    /// `uia.ref_info`: the process, top-level window and password flag of a ref'd element.
    pub fn ref_info(&self, reference: &str) -> Res<Value> {
        let el = self.element(reference)?;
        // SAFETY: plain UIA reads.
        unsafe {
            Ok(json!({
                "pid": el.CurrentProcessId()?,
                "hwnd": top_level_hwnd(&self.auto, &el),
                "password": el.CurrentIsPassword().is_ok_and(|b| b.as_bool()),
            }))
        }
    }

    /// `FocusProbe.preceding_text`: up to `count` characters before the caret (never in a password field).
    pub fn preceding_text(&self, count: i32) -> Res<Option<String>> {
        // SAFETY: plain UIA calls; "no caret", "no text pattern" and password fields are `None`.
        unsafe {
            let Ok(el) = self.auto.GetFocusedElement() else {
                return Ok(None);
            };
            if el.CurrentIsPassword().is_ok_and(|b| b.as_bool()) {
                return Ok(None);
            }
            let Ok(pattern) = el.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId) else {
                return Ok(None);
            };
            let selection = pattern.GetSelection()?;
            if selection.Length()? < 1 {
                return Ok(None);
            }
            let caret = selection.GetElement(0)?;
            let before = caret.Clone()?;
            before.MoveEndpointByRange(TextPatternRangeEndpoint_End, &caret, TextPatternRangeEndpoint_Start)?;
            before.MoveEndpointByUnit(TextPatternRangeEndpoint_Start, TextUnit_Character, -count)?;
            Ok(Some(bstr(&before.GetText(count)?)))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn refs_are_parsed_like_the_python_regex() {
        assert_eq!(parse_ref("@s1a2b3c4:e12"), Some(("s1a2b3c4", 12)));
        assert_eq!(parse_ref("@s1a2b3c4:e0"), Some(("s1a2b3c4", 0)));
        assert_eq!(parse_ref("@s1a2b3c4:e1234567"), None);
        assert_eq!(parse_ref("@x1a2b3c4:e1"), None);
        assert_eq!(parse_ref("@s12:e1"), None);
        assert_eq!(parse_ref("s1a2b3c4:e1"), None);
        assert_eq!(parse_ref("@S1a2b3c4:e1"), None);
    }

    #[test]
    fn flags_follow_python_truthiness() {
        let mut p = Parsed::default();
        p.flags.insert("a".into(), json!("x"));
        p.flags.insert("b".into(), json!(true));
        p.flags.insert("c".into(), json!(""));
        assert!(p.has("a") && p.has("b") && !p.has("c") && !p.has("d"));
        assert_eq!(p.text("a"), "x");
    }

    #[test]
    fn whole_numbers_are_checked_with_the_python_messages() {
        let mut p = Parsed::default();
        p.flags.insert("max_depth".into(), json!("50"));
        assert_eq!(
            p.int("max_depth", 12, 1, 40).unwrap_err().message,
            "--max-depth must be from 1 to 40"
        );
        p.flags.insert("max_depth".into(), json!("x"));
        assert_eq!(
            p.int("max_depth", 12, 1, 40).unwrap_err().message,
            "--max-depth must be a whole number"
        );
        assert_eq!(Parsed::default().int("limit", 400, 1, 3000).unwrap(), 400);
    }
}
