//! Replays the shared protocol vectors (`tests/native/protocol_cases.jsonl`, format in `tests/native/README.md`)
//! against the built `dictator-native.exe`, one fresh process per case.

use std::io::{BufRead, BufReader, Read, Write};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{Value, json};

const EXE: &str = env!("CARGO_BIN_EXE_dictator-native");
/// The helper must be gone this soon after stdin closes or it decides to stop.
const EXIT_WITHIN: Duration = Duration::from_secs(1);

fn vectors_path() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../tests/native/protocol_cases.jsonl")
}

fn load() -> (Value, Vec<Value>) {
    let text = std::fs::read_to_string(vectors_path()).expect("read protocol_cases.jsonl");
    let mut hello = None;
    let mut cases = Vec::new();
    for (n, line) in text
        .lines()
        .enumerate()
        .filter(|(_, l)| !l.trim().is_empty())
    {
        let record: Value =
            serde_json::from_str(line).unwrap_or_else(|e| panic!("line {}: {e}", n + 1));
        if let Some(shape) = record.get("hello") {
            hello = Some(shape.clone());
        } else {
            assert!(
                record["name"].is_string(),
                "line {}: a case needs a name",
                n + 1
            );
            cases.push(record);
        }
    }
    (hello.expect("a hello record"), cases)
}

/// The bytes one `send` item writes.
fn bytes_of(item: &Value) -> Vec<u8> {
    if let Some(v) = item.get("json") {
        let mut b = serde_json::to_vec(v).unwrap();
        b.push(b'\n');
        b
    } else if let Some(s) = item.get("text").and_then(Value::as_str) {
        format!("{s}\n").into_bytes()
    } else if let Some(h) = item.get("hex").and_then(Value::as_str) {
        (0..h.len())
            .step_by(2)
            .map(|i| u8::from_str_radix(&h[i..i + 2], 16).expect("hex"))
            .collect()
    } else if let Some(p) = item.get("pad") {
        let prefix = p["prefix"].as_str().unwrap().as_bytes();
        let suffix = p["suffix"].as_str().unwrap().as_bytes();
        let fill = p["fill"].as_str().unwrap().as_bytes();
        assert_eq!(fill.len(), 1, "pad fill must be one byte");
        let length = usize::try_from(p["length"].as_u64().unwrap()).unwrap();
        let mut b = prefix.to_vec();
        b.resize(length - suffix.len(), fill[0]);
        b.extend_from_slice(suffix);
        b.push(b'\n');
        b
    } else {
        panic!("unknown send item {item}")
    }
}

/// `actual` matches `expected` (README rules)? On a mismatch, the path to the first difference.
fn matches(expected: &Value, actual: &Value, path: &str) -> Result<(), String> {
    let fail = || Err(format!("at {path}: expected {expected}, got {actual}"));
    match expected {
        Value::String(p) if p == "$any" => Ok(()),
        Value::String(p) if p == "$string" => {
            if actual.is_string() {
                Ok(())
            } else {
                fail()
            }
        }
        Value::String(p) if p == "$int" => {
            if actual.is_u64() {
                Ok(())
            } else {
                fail()
            }
        }
        Value::String(p) if p == "$array" => {
            if actual.is_array() {
                Ok(())
            } else {
                fail()
            }
        }
        Value::String(p) if p == "$object" => {
            if actual.is_object() {
                Ok(())
            } else {
                fail()
            }
        }
        Value::Object(e) => {
            let Some(a) = actual.as_object() else {
                return fail();
            };
            if e.keys().ne(a.keys()) {
                return fail();
            }
            e.iter()
                .try_for_each(|(k, v)| matches(v, &a[k], &format!("{path}.{k}")))
        }
        Value::Array(e) => {
            let Some(a) = actual.as_array() else {
                return fail();
            };
            if e.len() != a.len() {
                return fail();
            }
            e.iter()
                .zip(a)
                .enumerate()
                .try_for_each(|(i, (e, a))| matches(e, a, &format!("{path}[{i}]")))
        }
        _ => {
            if expected == actual {
                Ok(())
            } else {
                fail()
            }
        }
    }
}

fn spawn() -> Child {
    Command::new(EXE)
        .env("DICTATOR_NATIVE_LOG", "warn")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("start dictator-native")
}

/// Waits up to `limit` for the child to exit; kills it and returns `None` if it does not.
fn wait_exit(child: &mut Child, limit: Duration) -> Option<(i32, Duration)> {
    let start = Instant::now();
    loop {
        if let Some(status) = child.try_wait().unwrap() {
            return Some((status.code().unwrap_or(-1), start.elapsed()));
        }
        if start.elapsed() > limit {
            let _ = child.kill();
            let _ = child.wait();
            return None;
        }
        thread::sleep(Duration::from_millis(2));
    }
}

/// Runs one case; `Err` describes what went wrong.
fn run_case(hello: &Value, case: &Value) -> Result<(), String> {
    let mut child = spawn();
    let stdout = child.stdout.take().unwrap();
    let mut stderr = child.stderr.take().unwrap();
    let (line_tx, line_rx) = mpsc::channel();
    let reader = thread::spawn(move || {
        for line in BufReader::new(stdout).lines() {
            match line {
                Ok(l) => line_tx.send(l).unwrap(),
                Err(e) => panic!("stdout is not UTF-8 lines: {e}"),
            }
        }
    });
    let log = thread::spawn(move || {
        let mut s = String::new();
        let _ = stderr.read_to_string(&mut s);
        s
    });

    let mut stdin = child.stdin.take().unwrap();
    for item in case["send"].as_array().expect("send is a list") {
        // The helper may already be gone (after sys.shutdown); a broken pipe is expected then.
        if stdin.write_all(&bytes_of(item)).is_err() {
            break;
        }
    }
    let _ = stdin.flush();
    let ends_by_itself = case.get("ends").and_then(Value::as_str) == Some("self");
    if !ends_by_itself {
        drop(stdin);
        return finish(child, reader, log, line_rx, hello, case);
    }
    let result = finish(child, reader, log, line_rx, hello, case);
    drop(stdin);
    result
}

fn finish(
    mut child: Child,
    reader: thread::JoinHandle<()>,
    log: thread::JoinHandle<String>,
    lines: mpsc::Receiver<String>,
    hello: &Value,
    case: &Value,
) -> Result<(), String> {
    let exited = wait_exit(&mut child, EXIT_WITHIN);
    reader
        .join()
        .map_err(|_| "stdout reader failed".to_owned())?;
    let stderr = log.join().unwrap_or_default();
    let messages: Vec<Value> = lines
        .try_iter()
        .map(|l| serde_json::from_str(&l).map_err(|e| format!("not JSON: {l:?}: {e}")))
        .collect::<Result<_, _>>()?;
    let context = |what: String| format!("{what}\n  output: {messages:?}\n  stderr: {stderr}");

    let Some((code, took)) = exited else {
        return Err(context(format!("did not exit within {EXIT_WITHIN:?}")));
    };
    if code != 0 {
        return Err(context(format!("exit code {code} (took {took:?})")));
    }
    let Some((first, rest)) = messages.split_first() else {
        return Err(context("no hello".into()));
    };
    matches(hello, first, "hello").map_err(&context)?;
    if first["data"]["version"] != env!("CARGO_PKG_VERSION") {
        return Err(context("hello names another version".into()));
    }
    let expect = case["expect"].as_array().expect("expect is a list");
    if expect.len() != rest.len() {
        return Err(context(format!(
            "expected {} messages after hello, got {}",
            expect.len(),
            rest.len()
        )));
    }
    for (i, (e, a)) in expect.iter().zip(rest).enumerate() {
        matches(e, a, &format!("message {i}")).map_err(&context)?;
    }
    Ok(())
}

#[test]
fn shared_protocol_vectors_pass_against_the_exe() {
    let (hello, cases) = load();
    assert!(cases.len() >= 10, "suspiciously few cases: {}", cases.len());
    let failures: Vec<String> = cases
        .iter()
        .filter_map(|case| {
            run_case(&hello, case)
                .err()
                .map(|e| format!("- {}: {e}", case["name"]))
        })
        .collect();
    assert!(
        failures.is_empty(),
        "{} of {} cases failed:\n{}",
        failures.len(),
        cases.len(),
        failures.join("\n")
    );
}

#[test]
fn the_matcher_follows_the_readme_rules() {
    let shape =
        json!({"id": "$int", "ok": true, "error": {"code": "bad_request", "message": "$string"}});
    assert!(
        matches(
            &shape,
            &json!({"id": 3, "ok": true, "error": {"code": "bad_request", "message": "x"}}),
            ""
        )
        .is_ok()
    );
    // Exact key sets: a missing or an extra key fails.
    assert!(matches(&shape, &json!({"id": 3, "ok": true}), "").is_err());
    assert!(matches(&json!({"a": 1}), &json!({"a": 1, "b": 2}), "").is_err());
    assert!(matches(&json!(["$any", 2]), &json!([null, 2]), "").is_ok());
    assert!(matches(&json!(["$any"]), &json!([1, 2]), "").is_err());
    assert!(matches(&json!("$int"), &json!(-1), "").is_err());
    assert!(matches(&json!("$array"), &json!({}), "").is_err());
}

#[test]
fn version_flag_prints_the_version_and_exits() {
    let out = Command::new(EXE).arg("--version").output().unwrap();
    assert!(out.status.success());
    let text = String::from_utf8(out.stdout).unwrap();
    assert_eq!(
        text.trim(),
        format!("dictator-native {} (protocol 1)", env!("CARGO_PKG_VERSION"))
    );
}

#[test]
fn unknown_arguments_exit_with_code_2() {
    let out = Command::new(EXE).arg("--bogus").output().unwrap();
    assert_eq!(out.status.code(), Some(2));
    assert!(out.stdout.is_empty(), "nothing may reach stdout");
}
