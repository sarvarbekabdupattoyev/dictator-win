//! The `whisper` namespace against the built `dictator-native.exe`.
//!
//! The contract tests need no model. The real ones load `ggml-tiny.bin` and the Silero VAD model from the official
//! Hugging Face repositories (downloaded once into `DICTATOR_WHISPER_TEST_MODELS`, default `target/tmp/whisper-models`,
//! checked against pinned SHA-256 values) and transcribe `tests/native/fixtures/speech-en.wav` (Windows SAPI,
//! "The quick brown fox jumps over the lazy dog."). Offline, they print "skipped" and pass. A GPU build
//! (`--features gpu-vulkan`) also runs the fixture on the GPU when the PC has one (T09).
#![cfg(feature = "whisper")]

use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, Receiver};
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use sha2::{Digest, Sha256};

const EXE: &str = env!("CARGO_BIN_EXE_dictator-native");
const FIXTURE: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/../../tests/native/fixtures/speech-en.wav");

/// (file, repository, SHA-256) — the same pins as `dictation/ggml_models.py`.
const TINY: (&str, &str, &str) = (
    "ggml-tiny.bin",
    "ggerganov/whisper.cpp",
    "be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21",
);
const VAD: (&str, &str, &str) = (
    "ggml-silero-v5.1.2.bin",
    "ggml-org/whisper-vad",
    "29940d98d42b91fbd05ce489f3ecf7c72f0a42f027e4875919a28fb4c04ea2cf",
);

struct Helper {
    child: Child,
    stdin: Option<ChildStdin>,
    lines: Receiver<Value>,
    pending: Vec<Value>,
    next: u64,
}

impl Helper {
    fn start() -> Self {
        // DICTATOR_NATIVE_TEST_LOG=1 (CI sets it): the helper's log goes to the test run's stderr, so a test that
        // times out shows what the helper was doing (it logs no user content).
        let log = if std::env::var_os("DICTATOR_NATIVE_TEST_LOG").is_some() {
            Stdio::inherit()
        } else {
            Stdio::null()
        };
        let mut child = Command::new(EXE)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(log)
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
        assert!(features.contains(&json!("whisper")), "{features:?}");
        Self {
            child,
            stdin,
            lines,
            pending: Vec::new(),
            next: 0,
        }
    }

    fn send(&mut self, method: &str, params: &Value) -> u64 {
        self.next += 1;
        let line = json!({"id": self.next, "method": method, "params": params});
        let stdin = self.stdin.as_mut().expect("stdin");
        writeln!(stdin, "{line}").expect("write");
        stdin.flush().expect("flush");
        self.next
    }

    fn wait(&mut self, id: u64, within: Duration) -> Value {
        if let Some(i) = self.pending.iter().position(|v| v["id"] == id) {
            return self.pending.remove(i);
        }
        let deadline = Instant::now() + within;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            let value = self.lines.recv_timeout(left).expect("an answer in time");
            if value["id"] == id {
                return value;
            }
            self.pending.push(value);
        }
    }

    fn call(&mut self, method: &str, params: &Value, within: Duration) -> Value {
        let id = self.send(method, params);
        self.wait(id, within)
    }

    fn ok(&mut self, method: &str, params: &Value) -> Value {
        let response = self.call(method, params, Duration::from_secs(120));
        assert_eq!(response["ok"], true, "{method} {params}: {response}");
        response["result"].clone()
    }

    fn error(&mut self, method: &str, params: &Value) -> (String, String) {
        let response = self.call(method, params, Duration::from_secs(120));
        assert_eq!(response["ok"], false, "{method} {params}: {response}");
        let e = &response["error"];
        (
            e["code"].as_str().unwrap_or("").to_owned(),
            e["message"].as_str().unwrap_or("").to_owned(),
        )
    }

    fn events(&self, name: &str) -> Vec<Value> {
        self.pending.iter().filter(|v| v["event"] == name).cloned().collect()
    }
}

impl Drop for Helper {
    fn drop(&mut self) {
        drop(self.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(2);
        while Instant::now() < deadline {
            if let Ok(Some(_)) = self.child.try_wait() {
                return;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        let _ = self.child.kill();
    }
}

fn sha256_of(path: &Path) -> std::io::Result<String> {
    let mut file = std::fs::File::open(path)?;
    let mut hasher = Sha256::new();
    let mut buffer = vec![0_u8; 1 << 20];
    loop {
        let n = file.read(&mut buffer)?;
        if n == 0 {
            break;
        }
        hasher.update(&buffer[..n]);
    }
    Ok(hasher.finalize().iter().map(|b| format!("{b:02x}")).collect())
}

/// The model file, downloaded and checked on first use; `None` when it cannot be had (offline).
fn model((file, repo, sha): (&str, &str, &str)) -> Option<PathBuf> {
    // One download at a time: the tests of this file run in parallel, and on a cold machine each of them would
    // fetch the same file (and lose the rename to the first one, which reads as "offline" and skips the test).
    static ONE_AT_A_TIME: std::sync::Mutex<()> = std::sync::Mutex::new(());
    let _guard = ONE_AT_A_TIME.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    let dir = std::env::var_os("DICTATOR_WHISPER_TEST_MODELS").map_or_else(
        || Path::new(env!("CARGO_TARGET_TMPDIR")).join("whisper-models"),
        PathBuf::from,
    );
    let path = dir.join(file);
    if path.is_file() {
        return Some(path);
    }
    std::fs::create_dir_all(&dir).ok()?;
    let part = dir.join(format!("{file}.{}.part", std::process::id())); // another test binary may fetch it too
    let url = format!("https://huggingface.co/{repo}/resolve/main/{file}");
    // Windows' own curl (Schannel); --ssl-no-revoke for TLS-inspecting networks whose CRL is unreachable.
    let curl =
        Path::new(&std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into())).join(r"System32\curl.exe");
    let status = Command::new(curl)
        .args(["-sSfL", "--ssl-no-revoke", "--retry", "2", "-o"])
        .arg(&part)
        .arg(&url)
        .status()
        .ok()?;
    if !status.success() || sha256_of(&part).ok()? != sha {
        let _ = std::fs::remove_file(&part);
        return None;
    }
    if std::fs::rename(&part, &path).is_err() {
        let _ = std::fs::remove_file(&part);
        return path.is_file().then_some(path); // another process put the same checked file there first
    }
    Some(path)
}

/// The test models, and the turn to use them: a test that loads a model runs alone. whisper.cpp's worker threads
/// spin while they wait, so three helpers with four threads each on a four-core machine (a CI runner) take 25 s
/// and more to load the tiny model instead of under one, and the tests time out.
fn models() -> Option<(PathBuf, PathBuf, std::sync::MutexGuard<'static, ()>)> {
    static ALONE: std::sync::Mutex<()> = std::sync::Mutex::new(());
    let alone = ALONE.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    let found = model(TINY).zip(model(VAD)).map(|(tiny, vad)| (tiny, vad, alone));
    if found.is_none() {
        eprintln!("skipped: the Whisper test models could not be downloaded (offline?)");
    }
    found
}

fn words(text: &str) -> String {
    text.to_lowercase()
        .chars()
        .map(|c| if c.is_alphanumeric() { c } else { ' ' })
        .collect::<String>()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

fn load(helper: &mut Helper, model: &Path, vad: &Path) -> Value {
    helper.ok(
        "whisper.load",
        &json!({"model_path": model, "vad_model_path": vad, "threads": 4, "device": "cpu"}),
    )
}

#[test]
fn the_whisper_methods_are_registered() {
    let mut helper = Helper::start();
    let features = helper.ok("sys.features", &json!({}));
    let methods: Vec<&str> = features["methods"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(Value::as_str)
        .collect();
    for method in [
        "whisper.load",
        "whisper.status",
        "whisper.devices",
        "whisper.transcribe",
        "whisper.cancel",
    ] {
        assert!(methods.contains(&method), "{method} missing: {methods:?}");
    }
    let status = helper.ok("whisper.status", &json!({}));
    assert_eq!(status["state"], "empty");
    assert_eq!(status["busy"], false);
    assert_eq!(status["cpu_supported"], true);
    assert!(status["whisper_cpp"].as_str().is_some_and(|v| v.starts_with("1.")));
}

#[test]
fn bad_params_are_refused() {
    let mut helper = Helper::start();
    let wav = FIXTURE.replace('/', "\\");
    let bad = [
        ("whisper.load", json!({})),
        ("whisper.load", json!({"model_path": "ggml-tiny.bin"})),
        ("whisper.load", json!({"model_path": "C:\\m\\model.onnx"})),
        (
            "whisper.load",
            json!({"model_path": "C:\\m\\ggml-tiny.bin", "threads": 1000}),
        ),
        (
            "whisper.load",
            json!({"model_path": "C:\\m\\ggml-tiny.bin", "device": "tpu"}),
        ),
        (
            "whisper.load",
            json!({"model_path": "C:\\m\\ggml-tiny.bin", "extra": 1}),
        ),
        (
            "whisper.load",
            json!({"model_path": "C:\\m\\ggml-tiny.bin", "onset_lead_ms": 2001}),
        ),
        ("whisper.load", json!({"model_path": "\\\\server\\m\\ggml-tiny.bin"})),
        ("whisper.transcribe", json!({"wav": "\\\\.\\pipe\\x.wav"})),
        ("whisper.transcribe", json!({"wav": "//server/share/x.wav"})),
        ("whisper.transcribe", json!({})),
        ("whisper.transcribe", json!({"clip": 1, "wav": wav})),
        ("whisper.transcribe", json!({"clip": 0})),
        ("whisper.transcribe", json!({"wav": "speech.wav"})),
        ("whisper.transcribe", json!({"wav": wav, "last_samples": 10})),
        ("whisper.transcribe", json!({"clip": 1, "last_samples": 0})),
        ("whisper.transcribe", json!({"wav": wav, "languages": vec!["en"; 17]})),
        ("whisper.transcribe", json!({"wav": wav, "languages": ["x".repeat(17)]})),
        ("whisper.cancel", json!({"id": "x"})),
        ("whisper.status", json!({"x": 1})),
    ];
    for (method, params) in bad {
        let (code, _) = helper.error(method, &params);
        assert_eq!(code, "bad_request", "{method} {params}");
    }
    // The GPU asked for: refused without one (a CPU build has none); with one, the missing model is the problem.
    let gpus = helper.ok("whisper.devices", &json!({}))["devices"]
        .as_array()
        .unwrap()
        .len();
    let (code, message) = helper.error(
        "whisper.load",
        &json!({"model_path": "C:\\m\\ggml-tiny.bin", "device": "cuda"}),
    );
    assert_eq!(code, "unavailable");
    if gpus == 0 {
        assert_eq!(message, "no GPU this Whisper build can use");
    }
}

#[test]
fn runs_on_the_gpu_when_the_build_and_the_pc_have_one() {
    let mut helper = Helper::start();
    let devices = helper.ok("whisper.devices", &json!({}));
    let backends = devices["backends"].as_array().unwrap();
    let gpus = devices["devices"].as_array().unwrap();
    if backends.is_empty() {
        assert!(gpus.is_empty(), "a CPU build has no GPU: {devices}");
        return;
    }
    if gpus.is_empty() {
        eprintln!("skipped: this GPU build sees no GPU here");
        return;
    }
    assert!(
        gpus[0]["description"].as_str().is_some_and(|d| !d.is_empty()),
        "{devices}"
    );
    let Some((tiny, vad, _alone)) = models() else { return };
    let loaded = helper.ok(
        "whisper.load",
        &json!({"model_path": tiny, "vad_model_path": vad, "threads": 4, "device": "auto"}),
    );
    let status = &loaded["status"];
    assert_eq!(status["device"], "gpu", "{loaded}");
    assert_eq!(status["flash_attn"], true, "{loaded}");
    assert!(status["gpu"].as_str().is_some_and(|g| !g.is_empty()), "{loaded}");
    let wav = FIXTURE.replace('/', "\\");
    let forced = helper.ok("whisper.transcribe", &json!({"wav": wav, "languages": ["en"]}));
    assert!(
        words(forced["text"].as_str().unwrap()).contains("quick brown fox"),
        "{forced}"
    );
    assert_eq!(forced["beam"], 5, "{forced}");
    let preview = helper.ok(
        "whisper.transcribe",
        &json!({"wav": wav, "languages": ["en"], "preview": true}),
    );
    assert_eq!(preview["beam"], 1, "{preview}");
    // The CPU, asked for explicitly, in the same build.
    let cpu = helper.ok(
        "whisper.load",
        &json!({"model_path": tiny, "vad_model_path": vad, "threads": 4, "device": "cpu"}),
    );
    assert_eq!(cpu["status"]["device"], "cpu", "{cpu}");
    assert_eq!(cpu["status"]["flash_attn"], false, "{cpu}");
}

#[test]
fn without_a_model_transcriptions_are_unavailable_and_a_missing_model_fails_to_load() {
    let mut helper = Helper::start();
    let (code, _) = helper.error(
        "whisper.transcribe",
        &json!({"wav": FIXTURE.replace('/', "\\"), "languages": ["en"]}),
    );
    assert_eq!(code, "unavailable");
    let missing = std::env::temp_dir().join("dictator-no-such-model.bin");
    let (code, _) = helper.error("whisper.load", &json!({"model_path": missing}));
    assert_eq!(code, "unavailable");
    let status = helper.ok("whisper.status", &json!({}));
    assert_eq!(status["state"], "failed");
    assert!(!helper.events("whisper.status").is_empty());
    assert_eq!(helper.ok("whisper.cancel", &json!({}))["cancelled"], 0);
}

#[test]
fn transcribes_the_fixture_with_the_language_rules() {
    let Some((tiny, vad, _alone)) = models() else { return };
    let mut helper = Helper::start();
    let loaded = load(&mut helper, &tiny, &vad);
    assert_eq!(loaded["already_loaded"], false);
    assert_eq!(loaded["status"]["state"], "ready");
    assert_eq!(loaded["status"]["model"], "tiny");
    assert_eq!(loaded["status"]["vad"], true);
    assert_eq!(loaded["status"]["device"], "cpu");
    assert_eq!(load(&mut helper, &tiny, &vad)["already_loaded"], true);
    let states: Vec<Value> = helper
        .events("whisper.status")
        .iter()
        .map(|e| e["data"]["state"].clone())
        .collect();
    assert_eq!(states, vec![json!("loading"), json!("ready")]);

    let wav = FIXTURE.replace('/', "\\");
    // One candidate: forced.
    let forced = helper.ok("whisper.transcribe", &json!({"wav": wav, "languages": ["en"]}));
    let text = words(forced["text"].as_str().unwrap());
    assert!(text.contains("quick brown fox"), "{forced}");
    assert!(text.contains("lazy dog"), "{forced}");
    assert_eq!(forced["language"], "en");
    assert_eq!(forced["beam"], 1);
    assert!(forced["candidates"].as_object().unwrap().is_empty());
    let confidence = forced["confidence"].as_f64().unwrap();
    assert!((0.3..=1.0).contains(&confidence), "{confidence}");
    let segments = forced["segments"].as_array().unwrap();
    assert!(!segments.is_empty());
    let end = segments.last().unwrap()["end_ms"].as_u64().unwrap();
    let timings = &forced["timings"];
    assert!(end <= timings["audio_ms"].as_u64().unwrap() + 50, "{forced}");
    assert!(timings["speech_ms"].as_u64().unwrap() <= timings["audio_ms"].as_u64().unwrap());

    // Several: restricted detection picks English among German and English, and reports both probabilities.
    let among = helper.ok("whisper.transcribe", &json!({"wav": wav, "languages": ["de", "en"]}));
    assert_eq!(among["language"], "en", "{among}");
    let p = among["candidates"].as_object().unwrap();
    assert!(p["en"].as_f64().unwrap() > p["de"].as_f64().unwrap(), "{among}");
    assert!(words(among["text"].as_str().unwrap()).contains("brown fox"));

    // Unknown codes are dropped; none left means Whisper's own detection.
    let free = helper.ok(
        "whisper.transcribe",
        &json!({"wav": wav, "languages": ["xx"], "preview": true}),
    );
    assert_eq!(free["language"], "en", "{free}");
    assert!(free["candidates"].as_object().unwrap().is_empty());

    // Silence: no speech, no words (the VAD keeps Whisper from inventing any).
    let silence = std::env::temp_dir().join(format!("dictator-whisper-silence-{}.wav", std::process::id()));
    let mut bytes = Vec::new();
    let data = vec![0_u8; 16_000 * 2 * 2];
    bytes.extend_from_slice(b"RIFF");
    bytes.extend_from_slice(&(36 + data.len() as u32).to_le_bytes());
    bytes.extend_from_slice(b"WAVEfmt ");
    bytes.extend_from_slice(&[16, 0, 0, 0, 1, 0, 1, 0]);
    bytes.extend_from_slice(&16_000_u32.to_le_bytes());
    bytes.extend_from_slice(&32_000_u32.to_le_bytes());
    bytes.extend_from_slice(&[2, 0, 16, 0]);
    bytes.extend_from_slice(b"data");
    bytes.extend_from_slice(&(data.len() as u32).to_le_bytes());
    bytes.extend_from_slice(&data);
    std::fs::write(&silence, &bytes).unwrap();
    let quiet = helper.ok("whisper.transcribe", &json!({"wav": silence, "languages": ["uz"]}));
    let _ = std::fs::remove_file(&silence);
    assert_eq!(quiet["text"], "", "{quiet}");
    assert_eq!(quiet["language"], "uz");
    assert_eq!(quiet["timings"]["speech_ms"], 0);

    // A directory is not a WAV file (and nothing but a regular file is read).
    let folder = std::env::temp_dir().join(format!("dictator-whisper-dir-{}.wav", std::process::id()));
    std::fs::create_dir_all(&folder).unwrap();
    let (code, message) = helper.error("whisper.transcribe", &json!({"wav": folder}));
    let _ = std::fs::remove_dir(&folder);
    assert_eq!(code, "bad_request", "{message}");

    // A clip the audio namespace does not have.
    let (code, message) = helper.error("whisper.transcribe", &json!({"clip": 424_242}));
    assert_eq!((code.as_str(), message.as_str()), ("bad_request", "no such clip"));
}

#[test]
fn a_final_supersedes_previews_and_cancel_aborts() {
    let Some((tiny, vad, _alone)) = models() else { return };
    let mut helper = Helper::start();
    load(&mut helper, &tiny, &vad);
    let wav = FIXTURE.replace('/', "\\");
    let preview = json!({"wav": wav, "languages": ["en"], "preview": true});
    let p1 = helper.send("whisper.transcribe", &preview);
    let p2 = helper.send("whisper.transcribe", &preview);
    let p3 = helper.send("whisper.transcribe", &preview);
    let last = helper.send("whisper.transcribe", &json!({"wav": wav, "languages": ["en"]}));
    let within = Duration::from_secs(60);
    let (r1, r2, r3, rf) = (
        helper.wait(p1, within),
        helper.wait(p2, within),
        helper.wait(p3, within),
        helper.wait(last, within),
    );
    for waiting in [&r2, &r3] {
        assert_eq!(waiting["ok"], false, "{waiting}");
        assert_eq!(waiting["error"]["code"], "busy");
        assert_eq!(waiting["error"]["message"], "superseded by a newer transcription");
    }
    assert!(r1["ok"] == true || r1["error"]["code"] == "busy", "{r1}");
    assert_eq!(rf["ok"], true, "{rf}");
    assert!(words(rf["result"]["text"].as_str().unwrap()).contains("brown fox"));

    // Cancel by id: the running transcription answers busy "cancelled", and so does a waiting one.
    let running = helper.send("whisper.transcribe", &json!({"wav": wav, "languages": ["en"]}));
    let waiting = helper.send("whisper.transcribe", &json!({"wav": wav, "languages": ["en"]}));
    let cancelled = helper.call("whisper.cancel", &json!({"id": waiting}), within);
    assert_eq!(cancelled["result"]["cancelled"], 1, "{cancelled}");
    let cancelled = helper.call("whisper.cancel", &json!({}), within);
    let answer_running = helper.wait(running, within);
    let answer_waiting = helper.wait(waiting, within);
    assert_eq!(answer_waiting["error"]["message"], "cancelled", "{answer_waiting}");
    if cancelled["result"]["cancelled"] == 1 {
        assert_eq!(answer_running["error"]["code"], "busy", "{answer_running}");
        assert_eq!(answer_running["error"]["message"], "cancelled");
    } else {
        assert_eq!(
            answer_running["ok"], true,
            "finished before the cancel: {answer_running}"
        );
    }
    // The model is still warm afterwards.
    let again = helper.ok("whisper.transcribe", &json!({"wav": wav, "languages": ["en"]}));
    assert!(words(again["text"].as_str().unwrap()).contains("lazy dog"));
    assert_eq!(helper.ok("whisper.status", &json!({}))["busy"], false);
}

#[test]
fn at_most_eight_jobs_wait() {
    let Some((tiny, vad, _alone)) = models() else { return };
    let mut helper = Helper::start();
    load(&mut helper, &tiny, &vad);
    let wav = FIXTURE.replace('/', "\\");
    let job = json!({"wav": wav, "languages": ["en"]});
    let ids: Vec<u64> = (0..11).map(|_| helper.send("whisper.transcribe", &job)).collect();
    let within = Duration::from_secs(60);
    let first_refusal = (0..ids.len())
        .find_map(|i| {
            let answer = helper.wait(ids[i], within);
            (answer["ok"] == false).then_some((i, answer))
        })
        .expect("a refusal");
    let (i, answer) = first_refusal;
    assert_eq!(answer["error"]["code"], "busy", "{answer}");
    assert_eq!(answer["error"]["message"], "too many Whisper jobs are waiting");
    // One running (or about to be) + eight waiting were accepted ahead of it.
    assert!((8..=9).contains(&i), "first refusal at {i}");
    helper.ok("whisper.cancel", &json!({}));
    for id in &ids[i + 1..] {
        let answer = helper.wait(*id, within);
        assert!(answer["ok"] == true || answer["error"]["code"] == "busy", "{answer}");
    }
}
