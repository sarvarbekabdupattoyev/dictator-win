//! The `audio` namespace against the built `dictator-native.exe`.
//!
//! The plain tests never open a microphone: they check the methods' contracts (params, errors, clip bookkeeping
//! without a stream). The `#[ignore]` test records one second from the default microphone and checks the length,
//! the clip and the events; it needs a microphone and Windows' permission for desktop apps to use it:
//! `cargo test --release --test audio -- --ignored --nocapture` (it prints "needs a manual run" and passes when
//! no microphone can be opened).

use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, Receiver};
use std::time::{Duration, Instant};

use serde_json::{Value, json};

const EXE: &str = env!("CARGO_BIN_EXE_dictator-native");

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
        assert!(features.contains(&json!("audio")), "{features:?}");
        Self {
            child,
            stdin,
            lines,
            events: Vec::new(),
            next: 0,
        }
    }

    fn call(&mut self, method: &str, params: &Value, within: Duration) -> Value {
        self.next += 1;
        let id = self.next;
        let line = json!({"id": id, "method": method, "params": params});
        let stdin = self.stdin.as_mut().expect("stdin");
        writeln!(stdin, "{line}").expect("write");
        stdin.flush().expect("flush");
        let deadline = Instant::now() + within;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            let value = self.lines.recv_timeout(left).expect("an answer in time");
            if value["id"] == id {
                return value;
            }
            if value.get("event").is_some() {
                self.events.push(value);
            }
        }
    }

    fn ok(&mut self, method: &str, params: &Value) -> Value {
        let response = self.call(method, params, Duration::from_secs(10));
        assert_eq!(response["ok"], true, "{method} {params}: {response}");
        response["result"].clone()
    }

    fn error_code(&mut self, method: &str, params: &Value) -> String {
        let response = self.call(method, params, Duration::from_secs(10));
        assert_eq!(response["ok"], false, "{method} {params}: {response}");
        response["error"]["code"].as_str().expect("code").to_owned()
    }

    /// Reads events for `wait` and returns those named `name`.
    fn events_named(&mut self, name: &str, wait: Duration) -> Vec<Value> {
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
            .filter(|e| e["event"] == name)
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

fn temp_wav(tag: &str) -> std::path::PathBuf {
    std::env::temp_dir().join(format!("dictator-native-test-{}-{tag}.wav", std::process::id()))
}

#[test]
fn the_audio_methods_are_registered() {
    let mut helper = Helper::start();
    let features = helper.ok("sys.features", &json!({}));
    let methods: Vec<String> = features["methods"]
        .as_array()
        .unwrap()
        .iter()
        .map(|m| m.as_str().unwrap().to_owned())
        .collect();
    for name in [
        "audio.devices",
        "audio.start",
        "audio.stop",
        "audio.status",
        "audio.reset",
        "audio.clip_begin",
        "audio.clip_finish",
        "audio.clip_expire",
        "audio.clip_cancel",
        "audio.clip_release",
        "audio.clip_save",
    ] {
        assert!(methods.iter().any(|m| m == name), "{name} is missing");
    }
}

#[test]
fn a_stopped_microphone_reports_idle_and_stop_is_harmless() {
    let mut helper = Helper::start();
    let status = helper.ok("audio.status", &json!({}));
    assert_eq!(status["running"], false);
    assert_eq!(status["blocks"], 0);
    assert_eq!(status["active_clips"], json!([]));
    assert_eq!(helper.ok("audio.stop", &json!({})), json!({}));
    assert_eq!(helper.ok("audio.stop", &json!({})), json!({}));
}

#[test]
fn bad_params_are_refused() {
    let mut helper = Helper::start();
    assert_eq!(helper.error_code("audio.start", &json!({"device": 5})), "bad_request");
    assert_eq!(
        helper.error_code("audio.start", &json!({"surprise": true})),
        "bad_request"
    );
    assert_eq!(
        helper.error_code("audio.clip_begin", &json!({"id": 0, "from_time": 1})),
        "bad_request"
    );
    assert_eq!(helper.error_code("audio.clip_begin", &json!({"id": 1})), "bad_request");
    assert_eq!(
        helper.error_code("audio.clip_finish", &json!({"id": 1, "released_at": 1})),
        "bad_request"
    );
    assert_eq!(helper.error_code("audio.clip_expire", &json!({})), "bad_request");
    assert_eq!(
        helper.error_code("audio.clip_cancel", &json!({"id": -1})),
        "bad_request"
    );
    assert_eq!(helper.error_code("audio.clip_save", &json!({"id": 1})), "bad_request");
    assert_eq!(helper.error_code("audio.devices", &json!({"x": 1})), "bad_request");
}

#[test]
fn clips_without_a_stream_follow_the_recorder_rules() {
    let mut helper = Helper::start();
    let begun = helper.ok("audio.clip_begin", &json!({"id": 4, "from_time": 5_000_000_000_u64}));
    assert_eq!(begun, json!({"start": 5_000_000_000_u64, "samples": 0}));
    assert_eq!(helper.ok("audio.status", &json!({}))["active_clips"], json!([4]));
    // A clip with no audio yet is not finished by a release; it waits for its tail.
    let finish = helper.ok(
        "audio.clip_finish",
        &json!({"id": 4, "released_at": 5_100_000_000_u64, "through": 5_300_000_000_u64, "deadline": 5_400_000_000_u64}),
    );
    assert_eq!(finish, json!({"event": null}));
    // ... and expires at its deadline.
    assert_eq!(
        helper.ok("audio.clip_expire", &json!({"now": 5_399_000_000_u64})),
        json!({"events": []})
    );
    let expired = helper.ok("audio.clip_expire", &json!({"now": 5_400_000_000_u64}));
    let event = &expired["events"][0];
    assert_eq!(
        (event["kind"].as_str(), event["id"].as_u64()),
        (Some("finished"), Some(4))
    );
    assert_eq!(event["samples"], 0);
    assert_eq!(event["loudest_dbfs"], -120.0);
    assert_eq!(helper.ok("audio.status", &json!({}))["kept_clips"], json!([4]));
    helper.ok("audio.clip_release", &json!({"id": 4}));
    assert_eq!(helper.ok("audio.status", &json!({}))["kept_clips"], json!([]));
    // Cancelling and releasing an unknown clip is fine.
    helper.ok("audio.clip_cancel", &json!({"id": 99}));
    helper.ok("audio.clip_release", &json!({"id": 99}));
    helper.ok("audio.reset", &json!({}));
}

#[test]
fn clip_save_checks_its_path_and_writes_a_wav() {
    let mut helper = Helper::start();
    assert_eq!(
        helper.error_code("audio.clip_save", &json!({"id": 1, "path": "relative.wav"})),
        "bad_request"
    );
    assert_eq!(
        helper.error_code(
            "audio.clip_save",
            &json!({"id": 1, "path": temp_wav("x").with_extension("txt")})
        ),
        "bad_request"
    );
    assert_eq!(
        helper.error_code("audio.clip_save", &json!({"id": 1, "path": temp_wav("unknown")})),
        "bad_request",
        "an unknown clip"
    );
    // A (empty) kept clip is a valid 44-byte WAV; an existing file is never overwritten.
    helper.ok("audio.clip_begin", &json!({"id": 6, "from_time": 1_000_000_000_u64}));
    helper.ok(
        "audio.clip_finish",
        &json!({"id": 6, "released_at": 1, "through": 1, "deadline": 2}),
    );
    let path = temp_wav("empty");
    let _ = std::fs::remove_file(&path);
    let saved = helper.ok("audio.clip_save", &json!({"id": 6, "path": path}));
    assert_eq!(saved, json!({"samples": 0, "bytes": 44}));
    let bytes = std::fs::read(&path).expect("the WAV");
    assert_eq!(&bytes[..4], b"RIFF");
    assert_eq!(bytes.len(), 44);
    assert_eq!(
        helper.error_code("audio.clip_save", &json!({"id": 6, "path": path})),
        "unavailable",
        "never overwrites"
    );
    let _ = std::fs::remove_file(&path);
}

#[test]
fn devices_answer_with_a_list_or_a_clean_error() {
    let mut helper = Helper::start();
    let response = helper.call("audio.devices", &json!({}), Duration::from_secs(10));
    if response["ok"] == true {
        for device in response["result"]["devices"].as_array().unwrap() {
            assert!(device["name"].is_string() && device["id"].is_string());
            assert!(device["rate"].as_u64().unwrap() >= 8000);
        }
    } else {
        assert_eq!(response["error"]["code"], "unavailable", "{response}");
    }
}

#[test]
#[ignore = "needs a microphone and Windows' permission for desktop apps to use it; opens the default one for 1 s"]
fn interactive_one_second_from_the_default_microphone() {
    let mut helper = Helper::start();
    let begin = Instant::now();
    let started = helper.call("audio.start", &json!({}), Duration::from_secs(10));
    if started["ok"] != true {
        eprintln!("needs a manual run: audio.start failed: {started}");
        return;
    }
    eprintln!("device: {}", started["result"]["device"]);
    let opened_at = started["result"]["at"].as_u64().expect("at");
    let from = helper.ok("sys.clock", &json!({}))["now"].as_u64().unwrap();
    helper.ok("audio.reset", &json!({}));
    helper.ok("audio.clip_begin", &json!({"id": 1, "from_time": from}));
    let levels = helper.events_named("audio.level", Duration::from_millis(1000));
    let now = helper.ok("sys.clock", &json!({}))["now"].as_u64().unwrap();
    let finished = helper.ok(
        "audio.clip_finish",
        &json!({"id": 1, "released_at": now, "through": now, "deadline": now + 500_000_000}),
    );
    // The clip completes when the stream has delivered up to `through`.
    let mut event = finished["event"].clone();
    if event.is_null() {
        event = helper
            .events_named("audio.clip", Duration::from_millis(600))
            .into_iter()
            .find(|e| e["kind"] == "finished")
            .expect("a finished clip");
    }
    let status = helper.ok("audio.status", &json!({}));
    eprintln!("status: {status}");
    eprintln!("clip: {event}");
    eprintln!(
        "levels: {} events in 1 s, opened in {:?}",
        levels.len(),
        begin.elapsed()
    );
    helper.ok("audio.stop", &json!({}));
    assert!((15..=25).contains(&levels.len()), "{} level events", levels.len());
    let samples = event["samples"].as_u64().expect("samples");
    assert!(
        (15_000..=17_500).contains(&samples),
        "{samples} samples in about 1 s of 16 kHz audio"
    );
    let start = event["start"].as_u64().unwrap();
    assert!(
        start >= opened_at.saturating_sub(100_000_000),
        "the clip starts after the open"
    );
    let path = temp_wav("mic");
    let _ = std::fs::remove_file(&path);
    let saved = helper.ok("audio.clip_save", &json!({"id": 1, "path": path}));
    assert_eq!(saved["samples"].as_u64(), Some(samples));
    let bytes = std::fs::read(&path).expect("the WAV");
    assert_eq!(bytes.len() as u64, 44 + samples * 2);
    let _ = std::fs::remove_file(&path);
}
