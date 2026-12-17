//! The ACT commands of `desktop.ACT_COMMANDS` (all but `launch`, which stays in Python: it is path policy plus
//! `ShellExecute`, and its approval is keyed on what Python resolved).
//!
//! A port of the `_cmd_*` methods of `winctl/uia.py`, with the same answers and messages. Keys (`type` without a
//! value field, `press`, `right-click`) go out through `input` after the same pinned-window guard: the window is
//! still in front, same process, and no secure screen came up, checked before every batch.

use std::time::{Duration, Instant};

use windows::Win32::Foundation::{HWND, LPARAM, WPARAM};
use windows::Win32::UI::WindowsAndMessaging::{
    FindWindowW, IsIconic, IsWindowVisible, PostMessageW, SHOW_WINDOW_CMD, SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE,
    SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, SetForegroundWindow, SetWindowPos, ShowWindow, WM_CLOSE,
};
use windows::core::{PCWSTR, w};

use super::*;
use crate::clipboard::{self, Contents};
use crate::input::{self, Guarded, Source};
use crate::protocol::{ErrorCode, MethodError};
use crate::window::session_locked;

const LOCKED_KEYBOARD: &str = "the PC is locked, so keyboard input is off (keys would go to the lock screen); use UI \
Automation actions instead (click, set-value, type into a value field, select, toggle, expand, scroll), or Chrome, \
PowerShell and files";
const FRONT_CHANGED: &str = "the window in front changed, so the rest of the keys weren't sent; snapshot and try again";
const SECURE_CAME_UP: &str = "a secure screen (UAC or the lock screen) came up, so keys weren't sent";
const HALTED: &str = "the user took the PC back (Esc twice, or their own mouse or keys), so the rest of the keys \
                      weren't sent";
const NOT_FRONT: &str = "Windows didn't let Dictator bring that window to the front, so keys weren't sent; ask the \
user to click the window once";
const NOTIFICATIONS: &str = "Windows lets only packaged apps read or dismiss notifications, and Dictator doesn't send \
Windows-key chords; ask the user to open the notification center if it is needed";
const CLIPBOARD_TEXT_LIMIT: usize = 60_000;
const CONCEALED_NOTE: &str = "the clipboard holds something an app marked as private (a password manager's copy); it \
isn't read. Ask the user to paste it themselves if it is needed.";

/// The commands this module runs (everything in `ACT_COMMANDS` except `launch`).
pub const COMMANDS: [&str; 30] = [
    "click",
    "type",
    "set-value",
    "clear",
    "focus",
    "select",
    "toggle",
    "check",
    "uncheck",
    "expand",
    "collapse",
    "scroll",
    "scroll-to",
    "press",
    "right-click",
    "close-app",
    "focus-window",
    "resize-window",
    "move-window",
    "minimize",
    "maximize",
    "restore",
    "clipboard-get",
    "clipboard-set",
    "clipboard-clear",
    "list-notifications",
    "dismiss-notification",
    "dismiss-all-notifications",
    "notification-action",
    "open-system-surface",
];

fn pattern<T: Interface>(el: &IUIAutomationElement, id: UIA_PATTERN_ID) -> Option<T> {
    // SAFETY: plain UIA call; an element without the pattern is `None`.
    unsafe { el.GetCurrentPatternAs::<T>(id) }.ok()
}

fn done(pairs: &[(&str, Value)]) -> Value {
    let mut map = Map::new();
    for (k, v) in pairs {
        map.insert((*k).into(), v.clone());
    }
    Value::Object(map)
}

fn input_failure(e: MethodError) -> Fail {
    match e.code {
        ErrorCode::Locked => Fail::safe(LOCKED_KEYBOARD),
        ErrorCode::Denied => Fail::safe("Windows blocked the key input (a higher-privilege window may be in front)"),
        ErrorCode::BadRequest => Fail::new(e.message),
        _ => Fail::new("the key input did not complete"),
    }
}

fn guarded_failure(e: Guarded<Fail>) -> Fail {
    match e {
        Guarded::Guard(fail) => fail,
        Guarded::Input(e) => input_failure(e),
    }
}

/// Checked right before every `SendInput` batch (`UIADriver._guard`).
struct Guard {
    hwnd: HWND,
    owner: u32,
    halts: u64,
}

impl Guard {
    /// `halts`: `input::halts()` when the request arrived (`State::halts_at_request`).
    fn new(hwnd: u64, owner: Option<u32>, halts: u64) -> Self {
        let hwnd = hwnd_of(hwnd);
        Self {
            hwnd,
            owner: owner.unwrap_or_else(|| window_pid(hwnd)),
            halts,
        }
    }

    fn check(&self) -> Res<()> {
        if crate::input::halts() != self.halts {
            return Err(Fail::safe(HALTED));
        }
        // SAFETY: no arguments.
        let front = unsafe { GetForegroundWindow() };
        if front != self.hwnd || window_pid(front) != self.owner {
            return Err(Fail::safe(FRONT_CHANGED));
        }
        if secure_desktop() {
            return Err(Fail::safe(SECURE_CAME_UP));
        }
        Ok(())
    }
}

impl State {
    pub(super) fn act(&mut self, command: &str, parsed: &Parsed, stdin: Option<&str>, pin: Option<&Pin>) -> Res<Value> {
        match command {
            "click" => self.click(parsed),
            "right-click" => self.right_click(parsed, pin),
            "focus" => {
                let reference = Self::one_ref(parsed)?;
                // SAFETY: plain UIA call.
                unsafe { self.element(reference)?.SetFocus() }?;
                Ok(done(&[("ref", json!(reference)), ("focused", json!(true))]))
            }
            "set-value" => self.set_value(parsed, &Self::text_arg(parsed, stdin)),
            "clear" => self.set_value(parsed, ""),
            "type" => self.type_text(parsed, &Self::text_arg(parsed, stdin), pin),
            "select" => self.select(parsed),
            "toggle" => self.toggle_to(parsed, None),
            "check" => self.toggle_to(parsed, Some(true)),
            "uncheck" => self.toggle_to(parsed, Some(false)),
            "expand" => self.expand(parsed, true),
            "collapse" => self.expand(parsed, false),
            "scroll" => self.scroll(parsed),
            "scroll-to" => self.scroll_to(parsed),
            "press" => self.press(parsed, pin),
            "focus-window" => self.window_cmd(parsed, pin, "focused", |s, h| s.front(h)),
            "minimize" => self.window_cmd(parsed, pin, "minimized", |_, h| show(h, SW_MINIMIZE)),
            "maximize" => self.window_cmd(parsed, pin, "maximized", |_, h| show(h, SW_MAXIMIZE)),
            "restore" => self.window_cmd(parsed, pin, "restored", |_, h| show(h, SW_RESTORE)),
            "move-window" => self.move_window(parsed, pin, false),
            "resize-window" => self.move_window(parsed, pin, true),
            "close-app" => self.close_app(parsed, pin),
            "clipboard-get" => Self::clipboard_get(),
            "clipboard-set" => {
                let text = Self::text_arg(parsed, stdin);
                clipboard::set_for_agent(&text).map_err(clipboard_failure)?;
                Ok(done(&[("set", json!(true)), ("chars", json!(text.chars().count()))]))
            }
            "clipboard-clear" => {
                clipboard::clear_for_agent().map_err(clipboard_failure)?;
                Ok(done(&[("cleared", json!(true))]))
            }
            "list-notifications" | "dismiss-notification" | "dismiss-all-notifications" | "notification-action" => {
                Err(Fail::new(NOTIFICATIONS))
            }
            "open-system-surface" => self.open_system_surface(parsed),
            other => Err(Fail::new(format!("{other} isn't available on Windows"))),
        }
    }

    /// `_text_arg`: stdin, else `--text`, else the words that are not refs.
    fn text_arg(parsed: &Parsed, stdin: Option<&str>) -> String {
        if let Some(text) = stdin {
            return text.to_owned();
        }
        if parsed.flags.get("text").is_some_and(|v| !v.is_null()) {
            return parsed.text("text");
        }
        parsed
            .non_refs()
            .iter()
            .map(|s| s.as_str())
            .collect::<Vec<_>>()
            .join(" ")
    }

    fn click(&self, parsed: &Parsed) -> Res<Value> {
        let reference = Self::one_ref(parsed)?;
        let el = self.element(reference)?;
        // SAFETY: plain UIA calls; each pattern is used only if the element has it.
        unsafe {
            if !el.CurrentIsEnabled()?.as_bool() {
                return Err(Fail::safe("that element is disabled"));
            }
            let via = if let Some(p) = pattern::<IUIAutomationInvokePattern>(&el, UIA_InvokePatternId) {
                p.Invoke()?;
                "invoke"
            } else if let Some(p) =
                pattern::<IUIAutomationLegacyIAccessiblePattern>(&el, UIA_LegacyIAccessiblePatternId)
                && p.CurrentDefaultAction().is_ok_and(|a| !a.is_empty())
            {
                p.DoDefaultAction()?;
                "default-action"
            } else if let Some(p) = pattern::<IUIAutomationSelectionItemPattern>(&el, UIA_SelectionItemPatternId) {
                p.Select()?;
                "select"
            } else if let Some(p) = pattern::<IUIAutomationTogglePattern>(&el, UIA_TogglePatternId) {
                p.Toggle()?;
                "toggle"
            } else if let Some(p) = pattern::<IUIAutomationExpandCollapsePattern>(&el, UIA_ExpandCollapsePatternId) {
                if is_open(&p) {
                    p.Collapse()?;
                } else {
                    p.Expand()?;
                }
                "expand-collapse"
            } else {
                return Err(Fail::new(
                    "that element has no click action in UI Automation (the physical mouse stays off); try focus and \
                     press enter",
                ));
            };
            Ok(done(&[
                ("ref", json!(reference)),
                ("clicked", json!(true)),
                ("via", json!(via)),
            ]))
        }
    }

    fn set_value(&self, parsed: &Parsed, text: &str) -> Res<Value> {
        let reference = Self::one_ref(parsed)?;
        let el = self.element(reference)?;
        // SAFETY: plain UIA calls.
        unsafe {
            if let Some(p) = pattern::<IUIAutomationValuePattern>(&el, UIA_ValuePatternId)
                && !p.CurrentIsReadOnly()?.as_bool()
            {
                p.SetValue(&BSTR::from(text))?;
                return Ok(done(&[
                    ("ref", json!(reference)),
                    ("set", json!(true)),
                    ("chars", json!(text.chars().count())),
                ]));
            }
            if let Some(p) = pattern::<IUIAutomationRangeValuePattern>(&el, UIA_RangeValuePatternId)
                && !p.CurrentIsReadOnly()?.as_bool()
            {
                let number: f64 = text
                    .trim()
                    .parse()
                    .ok()
                    .filter(|n: &f64| n.is_finite())
                    .ok_or_else(|| Fail::new("this element takes a number"))?;
                p.SetValue(number)?;
                return Ok(done(&[
                    ("ref", json!(reference)),
                    ("set", json!(true)),
                    ("value", json!(number)),
                ]));
            }
        }
        Err(Fail::new("that element has no editable value; use type"))
    }

    fn type_text(&mut self, parsed: &Parsed, text: &str, pin: Option<&Pin>) -> Res<Value> {
        let reference = Self::one_ref(parsed)?;
        let el = self.element(reference)?;
        let typed = text.chars().count();
        // SAFETY: plain UIA calls.
        unsafe {
            if let Some(p) = pattern::<IUIAutomationValuePattern>(&el, UIA_ValuePatternId)
                && !p.CurrentIsReadOnly()?.as_bool()
                && !el.CurrentIsPassword()?.as_bool()
            {
                let current = p.CurrentValue().map(|b| bstr(&b)).unwrap_or_default();
                p.SetValue(&BSTR::from(format!("{current}{text}")))?;
                return Ok(done(&[
                    ("ref", json!(reference)),
                    ("typed", json!(typed)),
                    ("via", json!("value")),
                ]));
            }
        }
        let (hwnd, owner) = self.key_window(Some(&el), parsed, pin)?;
        self.front(hwnd)?;
        // SAFETY: plain UIA call.
        unsafe { el.SetFocus() }?;
        let guard = Guard::new(hwnd, owner, self.halts_at_request);
        input::type_text_guarded(text, Source::Agent, &mut || guard.check()).map_err(guarded_failure)?;
        Ok(done(&[
            ("ref", json!(reference)),
            ("typed", json!(typed)),
            ("via", json!("keyboard")),
            ("input", json!("keyboard")),
        ]))
    }

    fn press(&mut self, parsed: &Parsed, pin: Option<&Pin>) -> Res<Value> {
        let keys = parsed.non_refs();
        if keys.len() != 1 {
            return Err(Fail::new("press takes one key chord, e.g. ctrl+s, enter, alt+f"));
        }
        let chord = keys[0].clone();
        crate::keys::parse_chord(&chord).map_err(Fail::new)?; // validated before touching the window
        let (hwnd, owner) = if let Some(reference) = parsed.refs().first() {
            let el = self.element(reference)?;
            let key = self.key_window(Some(&el), parsed, pin)?;
            self.front(key.0)?;
            // SAFETY: plain UIA call.
            unsafe { el.SetFocus() }?;
            key
        } else {
            let key = self.key_window(None, parsed, pin)?;
            self.front(key.0)?;
            key
        };
        let guard = Guard::new(hwnd, owner, self.halts_at_request);
        input::press_chord_guarded(&chord, Source::Agent, &mut || guard.check()).map_err(guarded_failure)?;
        Ok(done(&[("pressed", json!(chord)), ("input", json!("keyboard"))]))
    }

    fn right_click(&mut self, parsed: &Parsed, pin: Option<&Pin>) -> Res<Value> {
        let reference = Self::one_ref(parsed)?;
        let el = self.element(reference)?;
        let (hwnd, owner) = self.key_window(Some(&el), parsed, pin)?;
        self.front(hwnd)?;
        // SAFETY: plain UIA call.
        unsafe { el.SetFocus() }?;
        let guard = Guard::new(hwnd, owner, self.halts_at_request);
        input::press_chord_guarded("shift+f10", Source::Agent, &mut || guard.check()).map_err(guarded_failure)?;
        Ok(done(&[
            ("ref", json!(reference)),
            ("menu", json!("requested")),
            ("input", json!("keyboard")),
            ("next", json!("snapshot --surface menu to see the context menu")),
        ]))
    }

    /// `_key_window`: the window `target()` pinned (still open, same process), else the element's top-level window
    /// or the `--app` / `--window` / foreground window.
    fn key_window(
        &mut self,
        el: Option<&IUIAutomationElement>,
        parsed: &Parsed,
        pin: Option<&Pin>,
    ) -> Res<(u64, Option<u32>)> {
        if let Some(pin) = pin
            && let Some(&hwnd) = pin.hwnds.first()
        {
            let owner = pin.owners.first().copied();
            if !is_window(hwnd) || owner.is_some_and(|o| window_pid(hwnd_of(hwnd)) != o) {
                return Err(Fail::safe(CHANGED));
            }
            return Ok((hwnd, owner));
        }
        if let Some(el) = el {
            let hwnd = top_level_hwnd(&self.auto, el);
            if hwnd == 0 {
                return Err(Fail::new("UI Automation failed: that element has no top-level window"));
            }
            return Ok((hwnd, None));
        }
        Ok((self.target_windows(parsed, None)?.remove(0).hwnd, None))
    }

    /// `_front`: bring `hwnd` to the front for keys; refuses while the PC is locked.
    fn front(&mut self, hwnd: u64) -> Res<()> {
        if session_locked() == Some(true) {
            return Err(Fail::safe(LOCKED_KEYBOARD));
        }
        let handle = hwnd_of(hwnd);
        // SAFETY: plain Win32 / UIA calls with a window handle that may be stale (they then just fail).
        unsafe {
            if GetForegroundWindow() == handle {
                return Ok(());
            }
            if IsIconic(handle).as_bool() {
                let _ = ShowWindow(handle, SW_RESTORE);
            }
            let _ = SetForegroundWindow(handle);
            if GetForegroundWindow() != handle
                && let Ok(el) = self.auto.ElementFromHandle(handle)
            {
                let _ = el.SetFocus();
            }
            std::thread::sleep(Duration::from_millis(50));
            if GetForegroundWindow() != handle {
                return Err(Fail::safe(NOT_FRONT));
            }
        }
        Ok(())
    }

    fn select(&self, parsed: &Parsed) -> Res<Value> {
        let reference = Self::one_ref(parsed)?;
        let el = self.element(reference)?;
        let item_name = parsed
            .non_refs()
            .iter()
            .map(|s| s.as_str())
            .collect::<Vec<_>>()
            .join(" ");
        if item_name.is_empty() {
            let Some(p) = pattern::<IUIAutomationSelectionItemPattern>(&el, UIA_SelectionItemPatternId) else {
                return Err(Fail::new(
                    "that element can't be selected; pass the item name for a list or combo box",
                ));
            };
            // SAFETY: plain UIA call.
            unsafe { p.Select() }?;
            return Ok(done(&[("ref", json!(reference)), ("selected", json!(true))]));
        }
        let ec = pattern::<IUIAutomationExpandCollapsePattern>(&el, UIA_ExpandCollapsePatternId);
        if let Some(ec) = &ec {
            // SAFETY: plain UIA call.
            unsafe { ec.Expand() }?;
            std::thread::sleep(Duration::from_millis(200));
        }
        let Some(item) = self.find_item(&el, &item_name) else {
            return Err(Fail::safe(format!("no item named {item_name} in that list")));
        };
        let Some(sel) = pattern::<IUIAutomationSelectionItemPattern>(&item, UIA_SelectionItemPatternId) else {
            return Err(Fail::new("that item can't be selected"));
        };
        // SAFETY: plain UIA calls.
        unsafe {
            sel.Select()?;
            if let Some(ec) = &ec
                && is_open(ec)
            {
                ec.Collapse()?;
            }
        }
        Ok(done(&[("ref", json!(reference)), ("selected", json!(item_name))]))
    }

    /// `Control(searchDepth=4, Name=...).Exists(1, 0.1)`: a descendant (up to four levels down) with exactly this
    /// name, looked for for up to a second.
    fn find_item(&self, root: &IUIAutomationElement, name: &str) -> Option<IUIAutomationElement> {
        let deadline = Instant::now() + Duration::from_secs(1);
        loop {
            // SAFETY: plain UIA reads.
            unsafe {
                if let Ok(walker) = self.auto.ControlViewWalker() {
                    let mut level = vec![root.clone()];
                    for _ in 0..4 {
                        let mut next = Vec::new();
                        for parent in &level {
                            let mut child = walker.GetFirstChildElement(parent).ok();
                            while let Some(c) = child {
                                if c.CurrentName().is_ok_and(|n| bstr(&n) == name) {
                                    return Some(c);
                                }
                                child = walker.GetNextSiblingElement(&c).ok();
                                next.push(c);
                            }
                        }
                        level = next;
                    }
                }
            }
            if Instant::now() >= deadline {
                return None;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
    }

    fn toggle_to(&self, parsed: &Parsed, want: Option<bool>) -> Res<Value> {
        let reference = Self::one_ref(parsed)?;
        let el = self.element(reference)?;
        let Some(toggle) = pattern::<IUIAutomationTogglePattern>(&el, UIA_TogglePatternId) else {
            return Err(Fail::new("that element isn't a checkbox or toggle"));
        };
        // SAFETY: plain UIA calls.
        let state = unsafe {
            match want {
                None => toggle.Toggle()?,
                Some(on) => {
                    for _ in 0..3 {
                        if toggle.CurrentToggleState()?.0 == i32::from(on) {
                            break;
                        }
                        toggle.Toggle()?;
                    }
                }
            }
            toggle.CurrentToggleState()?.0
        };
        let checked = match state {
            0 => json!(false),
            1 => json!(true),
            _ => json!("mixed"),
        };
        Ok(done(&[("ref", json!(reference)), ("checked", checked)]))
    }

    fn expand(&self, parsed: &Parsed, expand: bool) -> Res<Value> {
        let reference = Self::one_ref(parsed)?;
        let el = self.element(reference)?;
        let Some(ec) = pattern::<IUIAutomationExpandCollapsePattern>(&el, UIA_ExpandCollapsePatternId) else {
            return Err(Fail::new("that element can't expand or collapse"));
        };
        // SAFETY: plain UIA call.
        unsafe {
            if expand { ec.Expand() } else { ec.Collapse() }?;
        }
        Ok(done(&[("ref", json!(reference)), ("expanded", json!(expand))]))
    }

    fn scroll(&self, parsed: &Parsed) -> Res<Value> {
        let reference = Self::one_ref(parsed)?;
        let direction = parsed
            .non_refs()
            .first()
            .map_or_else(|| "down".to_owned(), |s| (*s).clone());
        if !["up", "down", "left", "right"].contains(&direction.as_str()) {
            return Err(Fail::new("scroll direction is up, down, left or right"));
        }
        let amount = parsed.int("amount", 3, 1, 50)?;
        let mut current = self.element(reference)?;
        let mut found = None;
        // SAFETY: plain UIA reads; the walk ends at the root.
        unsafe {
            let walker = self.auto.ControlViewWalker()?;
            for _ in 0..64 {
                if let Some(p) = pattern::<IUIAutomationScrollPattern>(&current, UIA_ScrollPatternId) {
                    found = Some(p);
                    break;
                }
                match walker.GetParentElement(&current) {
                    Ok(parent) => current = parent,
                    Err(_) => break,
                }
            }
        }
        let Some(scroll) = found else {
            return Err(Fail::new("nothing scrollable there"));
        };
        let h = match direction.as_str() {
            "left" => ScrollAmount_SmallDecrement,
            "right" => ScrollAmount_SmallIncrement,
            _ => ScrollAmount_NoAmount,
        };
        let v = match direction.as_str() {
            "up" => ScrollAmount_SmallDecrement,
            "down" => ScrollAmount_SmallIncrement,
            _ => ScrollAmount_NoAmount,
        };
        // SAFETY: plain UIA calls.
        let percent = unsafe {
            for _ in 0..amount {
                scroll.Scroll(h, v)?;
            }
            scroll.CurrentVerticalScrollPercent()?
        };
        Ok(done(&[
            ("ref", json!(reference)),
            ("scrolled", json!(direction)),
            ("amount", json!(amount)),
            ("vertical_percent", json!(percent)),
        ]))
    }

    fn scroll_to(&self, parsed: &Parsed) -> Res<Value> {
        let reference = Self::one_ref(parsed)?;
        let el = self.element(reference)?;
        let Some(item) = pattern::<IUIAutomationScrollItemPattern>(&el, UIA_ScrollItemPatternId) else {
            return Err(Fail::new("that element can't scroll itself into view"));
        };
        // SAFETY: plain UIA call.
        unsafe { item.ScrollIntoView() }?;
        Ok(done(&[("ref", json!(reference)), ("visible", json!(true))]))
    }

    // ------------------------------------------------------------------ windows
    /// `_window_cmd`: `action` on the first target window (every one for `close-app`), each checked right before.
    fn window_cmd(
        &mut self,
        parsed: &Parsed,
        pin: Option<&Pin>,
        name: &str,
        action: impl Fn(&mut Self, u64) -> Res<()>,
    ) -> Res<Value> {
        let wins = self.target_windows(parsed, pin)?;
        let take = if name == "close-app" { wins.len() } else { 1 };
        let chosen: Vec<Win> = wins.into_iter().take(take).collect();
        for w in &chosen {
            if !is_window(w.hwnd) || window_pid(hwnd_of(w.hwnd)) != w.owner_pid {
                return Err(Fail::safe(CHANGED));
            }
            action(self, w.hwnd)?;
        }
        Ok(done(&[
            (name, json!(true)),
            ("windows", json!(chosen.iter().map(|w| hex(w.hwnd)).collect::<Vec<_>>())),
        ]))
    }

    fn close_app(&mut self, parsed: &Parsed, pin: Option<&Pin>) -> Res<Value> {
        let mut parsed = parsed.clone();
        if !parsed.has("app") && !parsed.has("window") && !parsed.positional.is_empty() {
            let first = parsed.positional[0].clone();
            parsed.flags.insert("app".into(), json!(first));
        }
        if !parsed.has("app") && !parsed.has("window") {
            return Err(Fail::new("close-app needs --app or --window"));
        }
        self.window_cmd(&parsed, pin, "close-app", |_, hwnd| {
            // SAFETY: posting WM_CLOSE to a window handle that may be stale (it then just fails).
            let _ = unsafe { PostMessageW(Some(hwnd_of(hwnd)), WM_CLOSE, WPARAM(0), LPARAM(0)) };
            Ok(())
        })
    }

    fn move_window(&mut self, parsed: &Parsed, pin: Option<&Pin>, size: bool) -> Res<Value> {
        let win = self.target_windows(parsed, pin)?.remove(0);
        let [mut x, mut y, mut w, mut h] = win.rect;
        let flags = if size {
            w = parsed.int("width", w, 100, 20_000)?;
            h = parsed.int("height", h, 100, 20_000)?;
            SWP_NOMOVE
        } else {
            x = parsed.int("x", x, -20_000, 20_000)?;
            y = parsed.int("y", y, -20_000, 20_000)?;
            SWP_NOSIZE
        };
        let narrow = |v: i64| i32::try_from(v).unwrap_or(0);
        // SAFETY: plain Win32 call; a stale handle just fails.
        unsafe {
            SetWindowPos(
                hwnd_of(win.hwnd),
                None,
                narrow(x),
                narrow(y),
                narrow(w),
                narrow(h),
                flags | SWP_NOZORDER | SWP_NOACTIVATE,
            )
        }?;
        Ok(done(&[("hwnd", json!(hex(win.hwnd))), ("rect", json!([x, y, w, h]))]))
    }

    // ------------------------------------------------------------------ clipboard, taskbar
    fn clipboard_get() -> Res<Value> {
        match clipboard::read_for_agent().map_err(clipboard_failure)? {
            Contents::Concealed => Ok(done(&[
                ("text", Value::Null),
                ("concealed", json!(true)),
                ("note", json!(CONCEALED_NOTE)),
            ])),
            Contents::NoText => Ok(done(&[
                ("text", Value::Null),
                ("note", json!("the clipboard holds no text")),
            ])),
            Contents::Text(text) => {
                let chars = text.chars().count();
                Ok(done(&[
                    (
                        "text",
                        json!(text.chars().take(CLIPBOARD_TEXT_LIMIT).collect::<String>()),
                    ),
                    ("chars", json!(chars)),
                ]))
            }
        }
    }

    fn open_system_surface(&mut self, parsed: &Parsed) -> Res<Value> {
        let raw = parsed.text("surface");
        let surface = match raw.as_str() {
            "dock" => "taskbar",
            "menu-bar-extras" => "tray",
            other => other,
        };
        if surface != "taskbar" && surface != "tray" {
            return Err(Fail::new("--surface must be taskbar or tray"));
        }
        let find = |class: PCWSTR| {
            // SAFETY: a static wide class name.
            unsafe { FindWindowW(class, PCWSTR::null()) }
                .ok()
                .filter(|h| !h.0.is_null())
        };
        let mut hwnd = None;
        if surface == "tray" {
            for class in [
                w!("TopLevelWindowForOverflowXamlIsland"),
                w!("NotifyIconOverflowWindow"),
            ] {
                // SAFETY: plain Win32 call.
                if let Some(h) = find(class).filter(|h| unsafe { IsWindowVisible(*h) }.as_bool()) {
                    hwnd = Some(h);
                    break;
                }
            }
        }
        let Some(hwnd) = hwnd.or_else(|| find(w!("Shell_TrayWnd"))) else {
            return Err(Fail::new("the taskbar isn't available"));
        };
        let mut data = self.snapshot_hwnd(hwnd)?;
        if surface == "tray" && super::super::winlist::window_class(hwnd) == "Shell_TrayWnd" {
            data["note"] = json!(
                "Hidden tray icons are behind the taskbar's 'Show hidden icons' button: click it, then run \
                 open-system-surface --surface tray again."
            );
        }
        Ok(data)
    }

    /// `_snapshot_hwnd`: the interactive elements of one window, at most 400, twelve levels deep.
    fn snapshot_hwnd(&mut self, hwnd: HWND) -> Res<Value> {
        let sid = self.new_snapshot();
        let cr = self.cache_request()?;
        // SAFETY: plain UIA call.
        let root = Self::build_cached(&unsafe { self.auto.ElementFromHandle(hwnd) }?, &cr)?;
        let mut lines = Vec::new();
        let mut stack = vec![(root, 0usize)];
        let mut count = 0usize;
        while count < 400 {
            let Some((el, depth)) = stack.pop() else { break };
            let info = info_of(&el);
            if info.interactive {
                count += 1;
                self.table_mut(&sid).push(el.clone());
                lines.push(format!(
                    "{}{}",
                    "  ".repeat(depth),
                    line(&format!("@{sid}:e{count}"), &info, true)
                ));
            }
            if depth < 12 {
                for kid in children_of(&el).into_iter().rev() {
                    stack.push((kid, depth + 1));
                }
            }
        }
        Ok(json!({"snapshot": sid, "elements": count, "tree": lines.join("\n")}))
    }
}

fn clipboard_failure(e: MethodError) -> Fail {
    match e.code {
        ErrorCode::Busy => Fail::safe("UI Automation failed: the clipboard is held by another window"),
        _ => Fail::new(format!("UI Automation failed: {}", short(&e.message, 300))),
    }
}

fn show(hwnd: u64, command: SHOW_WINDOW_CMD) -> Res<()> {
    // SAFETY: plain Win32 call; a stale handle just fails.
    let _ = unsafe { ShowWindow(hwnd_of(hwnd), command) };
    Ok(())
}

/// Expanded or partly expanded (`ExpandCollapseState` 1 or 2).
fn is_open(p: &IUIAutomationExpandCollapsePattern) -> bool {
    // SAFETY: plain UIA read.
    unsafe { p.CurrentExpandCollapseState() }.is_ok_and(|s| s.0 == 1 || s.0 == 2)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_halt_after_the_request_arrived_stops_its_keys() {
        let arrived = crate::input::halts();
        crate::input::halt(); // while the window was still being brought to the front
        let refused = Guard::new(0, Some(0), arrived).check().unwrap_err();
        assert!(refused.message.contains("took the PC back"), "{}", refused.message);
        // a request that arrives after the halt is not stopped by it (its own window checks still apply)
        let later = Guard::new(0, Some(0), crate::input::halts()).check().err();
        assert!(later.is_none_or(|f| !f.message.contains("took the PC back")));
    }

    #[test]
    fn text_comes_from_stdin_then_the_text_flag_then_the_words() {
        let mut p = Parsed {
            positional: vec!["@s1234567:e1".into(), "hello".into(), "world".into()],
            flags: Map::new(),
        };
        assert_eq!(State::text_arg(&p, None), "hello world");
        p.flags.insert("text".into(), json!("from flag"));
        assert_eq!(State::text_arg(&p, None), "from flag");
        assert_eq!(State::text_arg(&p, Some("from stdin")), "from stdin");
        assert_eq!(State::text_arg(&p, Some("")), "");
    }

    #[test]
    fn a_missing_ref_has_the_python_message() {
        let p = Parsed::default();
        assert_eq!(
            State::one_ref(&p).unwrap_err().message,
            "pass a ref from the latest snapshot, e.g. @s1a2b3c4:e12"
        );
    }

    #[test]
    fn every_act_command_but_launch_is_listed() {
        assert!(!COMMANDS.contains(&"launch"));
        assert!(COMMANDS.contains(&"press") && COMMANDS.contains(&"clipboard-get"));
    }
}
