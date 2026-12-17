//! The `input`, `clipboard` and `window` namespaces against the built `dictator-native.exe`.
//!
//! The plain tests touch no window and no clipboard. The `#[ignore]` test needs an unlocked desktop: it creates its
//! own edit window, pastes and types into it, and puts the clipboard back as it found it. Run it by hand:
//! `cargo test --test paste_primitives -- --ignored --nocapture`.

use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::mpsc;
use std::time::{Duration, Instant};

use serde_json::{Value, json};

const EXE: &str = env!("CARGO_BIN_EXE_dictator-native");

struct Helper {
    child: Child,
    stdin: Option<ChildStdin>,
    stdout: BufReader<ChildStdout>,
    next: u64,
}

impl Helper {
    fn start() -> Self {
        let mut child = Command::new(EXE)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .expect("spawn helper");
        let stdin = child.stdin.take();
        let mut stdout = BufReader::new(child.stdout.take().expect("stdout"));
        let mut hello = String::new();
        stdout.read_line(&mut hello).expect("hello");
        let hello: Value = serde_json::from_str(&hello).expect("hello is json");
        assert_eq!(hello["event"], "hello");
        Self {
            child,
            stdin,
            stdout,
            next: 0,
        }
        .with_features(&hello)
    }

    fn with_features(self, hello: &Value) -> Self {
        let features: Vec<&str> = hello["data"]["features"]
            .as_array()
            .expect("features")
            .iter()
            .filter_map(Value::as_str)
            .collect();
        for needed in ["clipboard", "input", "window"] {
            assert!(features.contains(&needed), "hello lists {needed}: {features:?}");
        }
        self
    }

    /// The raw response object for one request.
    fn call(&mut self, method: &str, params: &Value) -> Value {
        self.next += 1;
        let id = self.next;
        let line = json!({"id": id, "method": method, "params": params});
        let stdin = self.stdin.as_mut().expect("stdin");
        writeln!(stdin, "{line}").expect("write");
        stdin.flush().expect("flush");
        loop {
            let mut out = String::new();
            let n = self.stdout.read_line(&mut out).expect("read");
            assert!(n > 0, "helper closed stdout");
            let value: Value = serde_json::from_str(&out).expect("json");
            if value["id"] == id {
                return value;
            }
        }
    }

    fn ok(&mut self, method: &str, params: &Value) -> Value {
        let response = self.call(method, params);
        assert_eq!(response["ok"], true, "{method} {params}: {response}");
        response["result"].clone()
    }

    fn error_code(&mut self, method: &str, params: &Value) -> String {
        let response = self.call(method, params);
        assert_eq!(response["ok"], false, "{method} {params}: {response}");
        response["error"]["code"].as_str().expect("code").to_owned()
    }
}

impl Drop for Helper {
    fn drop(&mut self) {
        drop(self.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(2);
        while Instant::now() < deadline {
            if matches!(self.child.try_wait(), Ok(Some(_))) {
                return;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        let _ = self.child.kill();
    }
}

#[test]
fn the_hello_lists_the_paste_features_and_methods() {
    let mut helper = Helper::start();
    let info = helper.ok("sys.features", &json!({}));
    let methods: Vec<&str> = info["methods"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(Value::as_str)
        .collect();
    for m in [
        "input.chord",
        "input.text",
        "input.modifiers",
        "input.wait_modifiers",
        "input.halt",
        "clipboard.sequence",
        "clipboard.capture",
        "clipboard.write",
        "clipboard.restore",
        "clipboard.release",
        "clipboard.text",
        "window.target",
        "window.reactivate",
        "window.input_revision",
        "window.locked",
    ] {
        assert!(methods.contains(&m), "{m} is registered");
    }
}

#[test]
fn refused_input_is_refused_before_anything_is_sent() {
    let mut helper = Helper::start();
    for chord in ["win+r", "ctrl+alt+delete", "ctrl+esc", "", "ctrl+shift", "nonsense"] {
        assert_eq!(
            helper.error_code("input.chord", &json!({"chord": chord})),
            "bad_request",
            "{chord}"
        );
    }
    assert_eq!(
        helper.error_code("input.chord", &json!({"chord": "ctrl+v", "source": "nobody"})),
        "bad_request"
    );
    assert_eq!(
        helper.error_code("input.chord", &json!({"chord": "ctrl+v", "extra": 1})),
        "bad_request"
    );
    assert_eq!(helper.error_code("input.text", &json!({"text": 5})), "bad_request");
    assert_eq!(helper.error_code("input.text", &json!({})), "bad_request");
    let long = "x".repeat(100_001);
    assert_eq!(helper.error_code("input.text", &json!({"text": long})), "bad_request");
}

#[test]
fn clipboard_handles_are_checked() {
    let mut helper = Helper::start();
    assert_eq!(
        helper.error_code("clipboard.restore", &json!({"handle": 999})),
        "bad_request"
    );
    assert_eq!(helper.error_code("clipboard.restore", &json!({})), "bad_request");
    assert_eq!(helper.error_code("clipboard.write", &json!({"text": 1})), "bad_request");
    let released = helper.ok("clipboard.release", &json!({"handle": 999}));
    assert_eq!(released["released"], false);
}

#[test]
fn window_and_clipboard_reads_answer() {
    let mut helper = Helper::start();
    let target = helper.ok("window.target", &json!({}));
    for key in ["hwnd", "pid", "exe", "elevated", "class", "title"] {
        assert!(target.get(key).is_some(), "{key}");
    }
    let locked = helper.ok("window.locked", &json!({}));
    assert!(locked["locked"].is_boolean() || locked["locked"].is_null());
    assert!(helper.ok("window.input_revision", &json!({}))["revision"].is_u64());
    assert!(helper.ok("clipboard.sequence", &json!({}))["sequence"].is_u64());
    let reactivated = helper.ok("window.reactivate", &json!({"hwnd": 0}));
    assert_eq!(reactivated["active"], false);
    let held = helper.ok("input.modifiers", &json!({}));
    assert!(held["held"].is_boolean() && held["risky"].is_boolean());
    let waited = helper.ok("input.wait_modifiers", &json!({"limit_ms": 50}));
    assert!(waited["released"].is_boolean());
    let first = helper.ok("input.halt", &json!({}))["halts"].as_u64().unwrap();
    assert_eq!(helper.ok("input.halt", &json!({}))["halts"].as_u64(), Some(first + 1));
}

#[test]
fn a_ping_is_answered_while_a_paste_wait_runs() {
    let mut helper = Helper::start();
    // wait_modifiers is deferred: sending it and then a ping must give both answers.
    let stdin = helper.stdin.as_mut().unwrap();
    writeln!(
        stdin,
        r#"{{"id":100,"method":"input.wait_modifiers","params":{{"limit_ms":100}}}}"#
    )
    .unwrap();
    writeln!(stdin, r#"{{"id":101,"method":"sys.ping"}}"#).unwrap();
    stdin.flush().unwrap();
    let mut seen = Vec::new();
    while seen.len() < 2 {
        let mut line = String::new();
        helper.stdout.read_line(&mut line).unwrap();
        let v: Value = serde_json::from_str(&line).unwrap();
        seen.push(v["id"].as_u64().unwrap());
    }
    seen.sort_unstable();
    assert_eq!(seen, vec![100, 101]);
}

// ---- interactive -----------------------------------------------------------------------------------------------

mod window {
    use std::sync::mpsc::Sender;

    use windows::Win32::Foundation::{HWND, LPARAM, WPARAM};
    use windows::Win32::UI::WindowsAndMessaging::{
        CreateWindowExW, DestroyWindow, DispatchMessageW, GetMessageW, GetWindowTextW, MSG, PostMessageW, SW_SHOW,
        ShowWindow, TranslateMessage, WINDOW_EX_STYLE, WINDOW_STYLE, WM_CLOSE, WS_OVERLAPPEDWINDOW, WS_VISIBLE,
    };
    use windows::core::w;

    const ES_MULTILINE: u32 = 0x4;
    const ES_AUTOVSCROLL: u32 = 0x40;

    /// An edit control in its own top-level window on its own thread (so it has a message loop while the test
    /// thread talks to the helper). Returns its HWND value; `close` it when done.
    pub fn spawn(ready: Sender<u64>) -> std::thread::JoinHandle<()> {
        std::thread::spawn(move || {
            // SAFETY: a plain window on a thread that pumps its own messages.
            unsafe {
                let style = WINDOW_STYLE(WS_OVERLAPPEDWINDOW.0 | WS_VISIBLE.0 | ES_MULTILINE | ES_AUTOVSCROLL);
                let hwnd = CreateWindowExW(
                    WINDOW_EX_STYLE(0),
                    w!("EDIT"),
                    w!("dictator-native paste test"),
                    style,
                    200,
                    200,
                    600,
                    300,
                    None,
                    None,
                    None,
                    None,
                )
                .expect("create the test window");
                let _ = ShowWindow(hwnd, SW_SHOW);
                ready.send(hwnd.0 as usize as u64).unwrap();
                let mut msg = MSG::default();
                while GetMessageW(&raw mut msg, None, 0, 0).0 > 0 {
                    let _ = TranslateMessage(&raw const msg);
                    DispatchMessageW(&raw const msg);
                }
                let _ = DestroyWindow(hwnd);
            }
        })
    }

    pub fn text(hwnd: u64) -> String {
        let mut buffer = vec![0u16; 4096];
        // SAFETY: the buffer outlives the call; reading another thread's edit control is a cross-thread send.
        let len = unsafe { GetWindowTextW(HWND(hwnd as usize as *mut _), &mut buffer) };
        String::from_utf16_lossy(&buffer[..usize::try_from(len).unwrap_or(0)])
    }

    pub fn close(hwnd: u64) {
        // SAFETY: posting to our own window.
        unsafe {
            let _ = PostMessageW(Some(HWND(hwnd as usize as *mut _)), WM_CLOSE, WPARAM(0), LPARAM(0));
        }
    }
}

fn wait_for(what: &str, mut check: impl FnMut() -> bool) {
    let deadline = Instant::now() + Duration::from_secs(5);
    while Instant::now() < deadline {
        if check() {
            return;
        }
        std::thread::sleep(Duration::from_millis(25));
    }
    panic!("timed out waiting for {what}");
}

#[test]
#[ignore = "needs an unlocked desktop; creates its own window and touches the clipboard (restored at the end)"]
fn pastes_and_types_into_its_own_window() {
    let mut helper = Helper::start();
    if helper.ok("window.locked", &json!({}))["locked"] == json!(true) {
        eprintln!("the desktop is locked: needs a manual run");
        return;
    }
    let (tx, rx) = mpsc::channel();
    let thread = window::spawn(tx);
    let hwnd = rx.recv_timeout(Duration::from_secs(5)).expect("window");

    // Put the window in front through the helper (this is `window.reactivate`).
    let active = helper.ok("window.reactivate", &json!({"hwnd": hwnd}));
    if active["active"] != json!(true) {
        eprintln!("Windows would not let the test window take the foreground: needs a manual run");
        window::close(hwnd);
        let _ = thread.join();
        return;
    }
    assert_eq!(helper.ok("window.target", &json!({}))["hwnd"], json!(hwnd));
    let released = helper.ok("input.wait_modifiers", &json!({"limit_ms": 2000}));
    assert_eq!(
        released["released"], true,
        "no modifier key may be held while the test runs"
    );

    // Clipboard: keep what the user had, write our text, paste it, put the old one back.
    let before_text = helper.ok("clipboard.text", &json!({}))["text"].clone();
    let captured = helper.ok("clipboard.capture", &json!({}));
    let handle = captured["handle"].as_u64().expect("handle");
    let before_sequence = helper.ok("clipboard.sequence", &json!({}))["sequence"]
        .as_u64()
        .unwrap();
    let pasted = "pasted \u{2713} \u{434}\u{435}\u{444} \u{1F600}";
    let written = helper.ok("clipboard.write", &json!({"text": pasted, "transient": true}));
    assert_ne!(
        written["sequence"].as_u64().unwrap(),
        before_sequence,
        "writing changes the sequence number"
    );
    assert_eq!(helper.ok("clipboard.text", &json!({}))["text"], json!(pasted));

    helper.ok("input.chord", &json!({"chord": "ctrl+v", "source": "voice"}));
    wait_for("the pasted text", || window::text(hwnd) == pasted);

    helper.ok("input.text", &json!({"text": "\nx\u{1F600}y", "source": "voice"}));
    let expected = format!("{pasted}\r\nx\u{1F600}y");
    wait_for("the typed text", || window::text(hwnd) == expected);

    if captured["concealed"] == json!(false) {
        helper.ok("clipboard.restore", &json!({"handle": handle}));
        assert_eq!(helper.ok("clipboard.text", &json!({}))["text"], before_text);
    } else {
        eprintln!("the clipboard was concealed (a password manager's): not restored, by design");
    }
    assert_eq!(
        helper.ok("clipboard.release", &json!({"handle": handle}))["released"],
        true
    );
    assert_eq!(
        helper.call("clipboard.restore", &json!({"handle": handle}))["ok"],
        false
    );

    window::close(hwnd);
    let _ = thread.join();
}
