//! The `uia` namespace (read side) against the built `dictator-native.exe`: requests that touch no window, plus the
//! window and app lists, which only read. The parity against Python's driver on a real window is
//! `tests/winctl/test_native_uia_real.py`.

use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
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
        let features = hello["data"]["features"].as_array().expect("features");
        assert!(features.iter().any(|f| f == "uia"), "hello lists uia: {features:?}");
        Self {
            child,
            stdin,
            stdout,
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
fn permissions_and_version_are_answered() {
    let mut helper = Helper::start();
    let permissions = helper.ok("uia.run", &json!({"command": "permissions"}));
    assert!(
        permissions["data"]["accessibility"]
            .as_str()
            .unwrap()
            .starts_with("granted")
    );
    let version = helper.ok("uia.run", &json!({"command": "version"}));
    assert_eq!(version["data"]["name"], "dictator-winctl");
    assert_eq!(version["data"]["version"], "1.0");
}

#[test]
fn status_and_displays_have_their_fields() {
    let mut helper = Helper::start();
    let status = helper.ok("uia.run", &json!({"command": "status"}))["data"].clone();
    for key in [
        "platform",
        "backend",
        "dictator_elevated",
        "secure_desktop",
        "pc_locked",
        "physical_mouse",
    ] {
        assert!(status.get(key).is_some(), "{key}");
    }
    let displays = helper.ok("uia.run", &json!({"command": "list-displays"}));
    assert!(!displays["data"]["displays"].as_array().unwrap().is_empty());
}

#[test]
fn windows_and_apps_list_the_visible_programs() {
    let mut helper = Helper::start();
    let listed = helper.ok("uia.windows", &json!({}));
    for w in listed["windows"].as_array().unwrap() {
        for key in [
            "hwnd",
            "title",
            "pid",
            "owner_pid",
            "exe",
            "app",
            "class",
            "rect",
            "minimized",
        ] {
            assert!(w.get(key).is_some(), "{key}");
        }
        assert!(!w["title"].as_str().unwrap().is_empty());
    }
    let apps = helper.ok("uia.run", &json!({"command": "list-apps"}));
    assert!(apps["data"]["apps"].is_array());
    assert_eq!(
        helper.ok("uia.windows", &json!({"hwnds": [0x7fff_fff0u64]}))["windows"],
        json!([])
    );
}

#[test]
fn running_finds_this_test_process_by_its_own_image_name() {
    let mut helper = Helper::start();
    assert_eq!(
        helper.ok("uia.running", &json!({"exe": "dictator-native.exe"}))["running"],
        true
    );
    assert_eq!(
        helper.ok("uia.running", &json!({"exe": "no-such-program-xyz.exe"}))["running"],
        false
    );
}

#[test]
fn a_command_failure_is_an_ok_response_with_an_error_body() {
    let mut helper = Helper::start();
    let r = helper.ok("uia.run", &json!({"command": "get", "positional": ["@s12345678:e1"]}));
    assert_eq!(r["error"]["retry"], "safe");
    assert!(r["error"]["message"].as_str().unwrap().contains("old snapshot"));
    let r = helper.ok("uia.run", &json!({"command": "get", "positional": ["nope"]}));
    assert!(r["error"]["message"].as_str().unwrap().contains("pass a ref"));
    let r = helper.ok("uia.run", &json!({"command": "snapshot", "flags": {"max_depth": "99"}}));
    assert_eq!(r["error"]["message"], "--max-depth must be from 1 to 40");
}

#[test]
fn act_commands_fail_like_the_python_driver_before_touching_anything() {
    let mut helper = Helper::start();
    let message = |helper: &mut Helper, params: serde_json::Value| {
        helper.ok("uia.run", &params)["error"]["message"]
            .as_str()
            .unwrap()
            .to_owned()
    };
    assert!(message(&mut helper, json!({"command": "click"})).contains("pass a ref"));
    assert!(
        message(
            &mut helper,
            json!({"command": "click", "positional": ["@s12345678:e1"]})
        )
        .contains("old snapshot")
    );
    assert!(message(&mut helper, json!({"command": "list-notifications"})).contains("only packaged apps"));
    assert_eq!(
        message(
            &mut helper,
            json!({"command": "open-system-surface", "flags": {"surface": "nope"}})
        ),
        "--surface must be taskbar or tray"
    );
    assert_eq!(
        message(&mut helper, json!({"command": "close-app"})),
        "close-app needs --app or --window"
    );
    assert!(message(&mut helper, json!({"command": "press", "positional": ["ctrl+s", "x"]})).contains("one key chord"));
}

#[test]
fn broken_requests_are_refused() {
    let mut helper = Helper::start();
    assert_eq!(
        helper.error_code("uia.run", &json!({"command": "launch", "positional": ["notepad"]})),
        "bad_request"
    );
    assert_eq!(
        helper.error_code("uia.run", &json!({"command": "list-apps", "extra": 1})),
        "bad_request"
    );
    assert_eq!(helper.error_code("uia.run", &json!({})), "bad_request");
    assert_eq!(
        helper.error_code(
            "uia.run",
            &json!({"command": "screenshot", "screenshot_dir": "\\\\server\\share"})
        ),
        "bad_request"
    );
    assert_eq!(
        helper.error_code("uia.preceding_text", &json!({"count": 0})),
        "bad_request"
    );
    assert_eq!(helper.error_code("uia.running", &json!({})), "bad_request");
}

#[test]
fn the_ping_is_answered_while_a_wait_runs() {
    let mut helper = Helper::start();
    // `wait 600` holds the uia thread; the reader (and so `sys.ping`) must stay free.
    helper.next += 1;
    let id = helper.next;
    let stdin = helper.stdin.as_mut().unwrap();
    writeln!(
        stdin,
        "{}",
        json!({"id": id, "method": "uia.run", "params": {"command": "wait", "positional": ["600"]}})
    )
    .unwrap();
    stdin.flush().unwrap();
    let started = Instant::now();
    assert_eq!(helper.ok("sys.ping", &json!({}))["pong"], true);
    assert!(started.elapsed() < Duration::from_millis(400));
    loop {
        let mut out = String::new();
        helper.stdout.read_line(&mut out).unwrap();
        let v: Value = serde_json::from_str(&out).unwrap();
        if v["id"] == id {
            assert_eq!(v["result"]["data"]["waited_ms"], 600);
            break;
        }
    }
}
