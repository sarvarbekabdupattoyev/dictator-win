//! The `hook` namespace (and `sys.clock`) against the built `dictator-native.exe`.
//!
//! The plain tests install and remove the hooks but send no input. The `#[ignore]` test needs an unlocked desktop:
//! it injects F24 (a key nobody binds) with SendInput and checks the hook saw it, swallowed it by policy, ignored
//! our own marked input, and answered fast. Run it by hand:
//! `cargo test --release --test hook -- --ignored --nocapture`.

use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, Receiver};
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use serde_json::{Value, json};

const EXE: &str = env!("CARGO_BIN_EXE_dictator-native");
const F24: u64 = 0x87;

/// Only one helper of this machine may hook at a time (a named mutex): tests that start the hook take turns.
static HOOKING: Mutex<()> = Mutex::new(());

fn hooking() -> MutexGuard<'static, ()> {
    HOOKING.lock().unwrap_or_else(PoisonError::into_inner)
}

struct Helper {
    child: Child,
    stdin: Option<ChildStdin>,
    lines: Receiver<Value>,
    events: Vec<Value>,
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
        let stdout = BufReader::new(child.stdout.take().expect("stdout"));
        let (tx, lines) = mpsc::channel::<Value>();
        std::thread::spawn(move || {
            for line in stdout.lines() {
                let Ok(line) = line else { return };
                if tx.send(serde_json::from_str(&line).expect("json line")).is_err() {
                    return;
                }
            }
        });
        let hello = lines.recv_timeout(Duration::from_secs(5)).expect("hello");
        assert_eq!(hello["event"], "hello");
        let features = hello["data"]["features"].as_array().expect("features").clone();
        assert!(features.contains(&json!("hook")), "{features:?}");
        Self {
            child,
            stdin,
            lines,
            events: Vec::new(),
            next: 0,
        }
    }

    fn call(&mut self, method: &str, params: &Value) -> Value {
        self.next += 1;
        let id = self.next;
        let line = json!({"id": id, "method": method, "params": params});
        let stdin = self.stdin.as_mut().expect("stdin");
        writeln!(stdin, "{line}").expect("write");
        stdin.flush().expect("flush");
        loop {
            let value = self
                .lines
                .recv_timeout(Duration::from_secs(5))
                .expect("an answer within 5 s");
            if value["id"] == id {
                return value;
            }
            if value.get("event").is_some() {
                self.events.push(value);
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

    /// `hook.input` events received so far (and for `wait` longer), oldest first.
    fn hook_events(&mut self, wait: Duration) -> Vec<Value> {
        let deadline = Instant::now() + wait;
        while let Some(left) = deadline.checked_duration_since(Instant::now()) {
            match self.lines.recv_timeout(left) {
                Ok(value) if value.get("event").is_some() => self.events.push(value),
                Ok(_) => {}
                Err(_) => break,
            }
        }
        self.events
            .iter()
            .filter(|e| e["event"] == "hook.input")
            .map(|e| e["data"].clone())
            .collect()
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
fn the_hook_methods_are_registered() {
    let mut helper = Helper::start();
    let info = helper.ok("sys.features", &json!({}));
    let methods = info["methods"].as_array().unwrap().clone();
    for m in [
        "hook.start",
        "hook.stop",
        "hook.reinstall",
        "hook.set_policy",
        "hook.modifiers",
        "hook.drop_stale_modifiers",
        "hook.status",
        "sys.clock",
    ] {
        assert!(methods.contains(&json!(m)), "{m} is registered");
    }
}

#[test]
fn the_helper_clock_is_this_process_clock() {
    let mut helper = Helper::start();
    for _ in 0..5 {
        let before = dictator_native::clock::now_ns();
        let now = helper.ok("sys.clock", &json!({}))["now"].as_u64().expect("now");
        let after = dictator_native::clock::now_ns();
        assert!(before <= now && now <= after, "{before} <= {now} <= {after}");
    }
}

#[test]
fn bad_policies_are_refused_and_good_ones_kept() {
    let mut helper = Helper::start();
    for bad in [
        json!({"binding": {"key": 0}}),
        json!({"binding": {"key": 300}}),
        json!({"binding": {"control": "middle"}}),
        json!({"binding": {"keyCode": 65}}),
        json!({"recorder": true}),
        json!({"passthrough": 1}),
        json!([1, 2]),
    ] {
        assert_eq!(helper.error_code("hook.set_policy", &bad), "bad_request", "{bad}");
    }
    let policy = json!({
        "binding": {"key": F24, "control": null, "alt": null, "shift": null, "win": null},
        "cancel": {"key": 0x1B},
        "cancel_active": false,
        "passthrough": false,
    });
    assert_eq!(helper.ok("hook.set_policy", &policy), json!({}));
    assert_eq!(helper.ok("hook.set_policy", &json!({})), json!({}));
    assert_eq!(
        helper.error_code("hook.drop_stale_modifiers", &json!({"settle_ns": -1})),
        "bad_request"
    );
    assert_eq!(helper.error_code("hook.start", &json!({"x": 1})), "bad_request");
}

#[test]
fn every_job_has_an_answer_while_the_hook_is_stopped() {
    let mut helper = Helper::start();
    assert_eq!(helper.ok("hook.status", &json!({}))["running"], false);
    assert_eq!(helper.ok("hook.modifiers", &json!({})), json!({"flags": 0}));
    assert_eq!(
        helper.ok("hook.drop_stale_modifiers", &json!({})),
        json!({"flags": null})
    );
    assert_eq!(helper.ok("hook.reinstall", &json!({})), json!({"running": false}));
    assert_eq!(helper.ok("hook.stop", &json!({})), json!({}));
}

#[test]
fn the_hook_starts_answers_jobs_and_stops_again() {
    let _turn = hooking();
    let mut helper = Helper::start();
    let started = helper.ok("hook.start", &json!({}));
    assert_eq!(started["already"], false, "{started}");
    assert!(started["mouse"].is_boolean());
    assert_eq!(helper.ok("hook.start", &json!({}))["already"], true);
    let status = helper.ok("hook.status", &json!({}));
    assert_eq!(status["running"], true, "{status}");
    assert_eq!(helper.ok("hook.modifiers", &json!({}))["flags"].as_u64(), Some(0));
    assert_eq!(
        helper.ok("hook.drop_stale_modifiers", &json!({"settle_ns": 0})),
        json!({"flags": null})
    );
    assert_eq!(helper.ok("hook.reinstall", &json!({}))["running"], true);
    assert_eq!(helper.ok("hook.stop", &json!({})), json!({}));
    assert_eq!(helper.ok("hook.status", &json!({}))["running"], false);
    // A stopped hook can start again in the same process.
    assert_eq!(helper.ok("hook.start", &json!({}))["already"], false);
    assert_eq!(helper.ok("hook.stop", &json!({})), json!({}));
    // Nothing went wrong on the way: no unexpected stop.
    let stopped = helper.events.iter().any(|e| e["event"] == "hook.stopped");
    assert!(!stopped, "{:?}", helper.events);
}

#[test]
fn two_helpers_never_hook_at_once() {
    let _turn = hooking();
    let mut first = Helper::start();
    let mut second = Helper::start();
    assert_eq!(first.ok("hook.start", &json!({}))["already"], false);
    let begun = Instant::now();
    assert_eq!(second.error_code("hook.start", &json!({})), "busy");
    assert!(begun.elapsed() < Duration::from_secs(3));
    // Once the first lets go, the second may hook.
    first.ok("hook.stop", &json!({}));
    assert_eq!(second.ok("hook.start", &json!({}))["already"], false);
    second.ok("hook.stop", &json!({}));
}

#[test]
fn a_killed_helper_does_not_keep_the_hook_from_the_next_one() {
    let _turn = hooking();
    let mut first = Helper::start();
    first.ok("hook.start", &json!({}));
    first.child.kill().expect("kill");
    first.child.wait().expect("wait");
    let mut second = Helper::start();
    assert_eq!(second.ok("hook.start", &json!({}))["already"], false); // abandoned mutex taken over
    second.ok("hook.stop", &json!({}));
}

// ---- interactive -----------------------------------------------------------------------------------------------

mod inject {
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        INPUT, INPUT_0, INPUT_KEYBOARD, KEYBD_EVENT_FLAGS, KEYBDINPUT, KEYEVENTF_KEYUP, SendInput, VIRTUAL_KEY,
    };

    pub const VOICE: usize = 0x0056_4F49_4345;
    pub const AGENT: usize = 0x41_4745_4E54;

    /// Sends one key down or up as if typed (extra = 0) or with one of Dictator's markers.
    pub fn key(code: u16, down: bool, extra: usize) -> bool {
        let input = INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VIRTUAL_KEY(code),
                    wScan: 0,
                    dwFlags: if down { KEYBD_EVENT_FLAGS(0) } else { KEYEVENTF_KEYUP },
                    time: 0,
                    dwExtraInfo: extra,
                },
            },
        };
        // SAFETY: one INPUT, with its size.
        let sent = unsafe { SendInput(&[input], i32::try_from(size_of::<INPUT>()).unwrap()) };
        sent == 1
    }
}

/// Events that count as input besides ours: the user's key downs (F24 is the swallowed binding), clicks, window
/// switches. Interactive runs happen while someone may be using the PC.
fn user_bumps(events: &[Value]) -> u64 {
    events
        .iter()
        .filter(|e| {
            (e["kind"] == "key" && e["down"] == true && e["code"] != F24)
                || e["kind"] == "mouse"
                || e["kind"] == "foreground"
        })
        .count() as u64
}

#[test]
#[ignore = "needs an unlocked desktop; injects F24 (bound by nobody) with SendInput"]
fn interactive_f24_is_seen_swallowed_by_policy_and_fast() {
    let _turn = hooking();
    let mut helper = Helper::start();
    if helper.ok("window.locked", &json!({}))["locked"] == json!(true) {
        eprintln!("the desktop is locked: needs a manual run");
        return;
    }
    helper.ok("hook.set_policy", &json!({"binding": {"key": F24}}));
    helper.ok("hook.start", &json!({}));
    let revision = helper.ok("window.input_revision", &json!({}))["revision"]
        .as_u64()
        .unwrap();

    // Our own marked input: VOICE passes unseen, AGENT only counts as input.
    assert!(inject::key(F24 as u16, true, inject::VOICE) && inject::key(F24 as u16, false, inject::VOICE));
    assert!(inject::key(F24 as u16, true, inject::AGENT) && inject::key(F24 as u16, false, inject::AGENT));
    let seen = helper.hook_events(Duration::from_millis(300));
    assert!(
        seen.iter().all(|e| e["code"] != F24),
        "marked input reached Python: {seen:?}"
    );
    let at_read = seen.len();
    let after_marked = helper.ok("window.input_revision", &json!({}))["revision"]
        .as_u64()
        .unwrap();
    // events counted before the read may still be on their way: look a little longer (and count them in both
    // windows below: an upper bound, generous on purpose)
    let seen = helper.hook_events(Duration::from_millis(150));
    let user = user_bumps(&seen);
    if after_marked == revision {
        eprintln!(
            "no injected key reached the hook (focus on an elevated window or a secure desktop?): needs a manual run"
        );
        helper.ok("hook.stop", &json!({}));
        return;
    }
    // The person at the desk may type, click or switch windows meanwhile: each of those counts too.
    assert!(
        (revision + 1..=revision + 1 + user).contains(&after_marked),
        "one AGENT down counts as input ({revision} -> {after_marked}, {user} by the user)"
    );

    // The user's F24, 200 times: every down and up is reported (and swallowed: it is the binding).
    let presses = 200;
    for _ in 0..presses {
        assert!(inject::key(F24 as u16, true, 0));
        assert!(inject::key(F24 as u16, false, 0));
    }
    let all = helper.hook_events(Duration::from_millis(1500));
    let keys: Vec<Value> = all
        .iter()
        .filter(|e| e["kind"] == "key" && e["code"] == F24)
        .cloned()
        .collect();
    assert_eq!(keys.len(), presses * 2, "every F24 down and up was reported");
    let at: Vec<u64> = keys.iter().map(|e| e["at"].as_u64().unwrap()).collect();
    assert!(at.windows(2).all(|w| w[0] <= w[1]), "times are in order");
    assert!(
        dictator_native::clock::now_ns() >= *at.last().unwrap(),
        "times are on this clock"
    );
    // Swallowed downs do not count as typing.
    let revision_now = helper.ok("window.input_revision", &json!({}))["revision"]
        .as_u64()
        .unwrap();
    let late = helper.hook_events(Duration::from_millis(150));
    let user = user_bumps(&late[at_read.min(late.len())..]);
    assert!(
        (after_marked..=after_marked + user).contains(&revision_now),
        "swallowed keys are not input ({after_marked} -> {revision_now}, {user} by the user)"
    );

    let status = helper.ok("hook.status", &json!({}));
    let latency = &status["latency"];
    eprintln!("hook callback latency: {latency}");
    assert!(latency["count"].as_u64().unwrap() >= (presses * 2) as u64);
    let p99 = latency["p99_us"].as_u64().unwrap();
    assert!(p99 < 1000, "p99 {p99} µs");
    helper.ok("hook.stop", &json!({}));
}
