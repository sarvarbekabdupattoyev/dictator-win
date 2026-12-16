//! The microphone numbers equal the Python implementation's: `tests/native/audio_cases.json` is computed by
//! `dictation/audio_core.py` (see `tests/native/test_native_audio_cases.py`); this test runs the same signals and
//! clip scenarios through the Rust port and compares everything: counts and times exactly, levels to 1e-6.

use std::fmt::Write as _;
use std::path::PathBuf;

use dictator_native::audio::core::{ClipEvent, ClipRecorder, Levels, meter_block, wav_bytes};
use serde_json::{Value, json};

const MS: u64 = 1_000_000;

fn cases() -> Value {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../tests/native/audio_cases.json");
    let text = std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
    serde_json::from_str(&text).expect("audio_cases.json")
}

fn noise(seconds: f64, level: f64, seed: u64) -> Vec<f32> {
    let mut state = seed;
    (0..(seconds * 16_000.0) as usize)
        .map(|_| {
            state = state
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1_442_695_040_888_963_407);
            (((state >> 40) as f64 / f64::from(1u32 << 24) - 0.5) * 2.0 * level) as f32
        })
        .collect()
}

fn signal(parts: &Value) -> Vec<f32> {
    let mut out = Vec::new();
    for part in parts.as_array().expect("parts") {
        let kind = part[0].as_str().expect("kind");
        match kind {
            "tone" => {
                let amplitude = part[1].as_f64().unwrap();
                out.extend(
                    (0..part[2].as_u64().unwrap())
                        .map(|n| (amplitude * (2.0 * std::f64::consts::PI * 220.0 * n as f64 / 16_000.0).sin()) as f32),
                );
            }
            "zeros" => out.resize(out.len() + part[1].as_u64().unwrap() as usize, 0.0),
            "full" => out.resize(
                out.len() + part[1].as_u64().unwrap() as usize,
                part[2].as_f64().unwrap() as f32,
            ),
            "noise" => out.extend(noise(
                part[1].as_f64().unwrap(),
                part[2].as_f64().unwrap(),
                part[3].as_u64().unwrap(),
            )),
            other => panic!("unknown part {other}"),
        }
    }
    out
}

/// SHA-256 (no crate for it in the helper's dependencies): the WAV bytes are compared by their digest.
#[allow(clippy::chunks_exact_to_as_chunks)] // plain digest code over runtime-sized slices
fn sha256_hex(data: &[u8]) -> String {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98,
        0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
        0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8,
        0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
        0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819,
        0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
        0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
    ];
    let mut message = data.to_vec();
    message.push(0x80);
    while message.len() % 64 != 56 {
        message.push(0);
    }
    message.extend_from_slice(&((data.len() as u64) * 8).to_be_bytes());
    for chunk in message.chunks_exact(64) {
        let mut w = [0u32; 64];
        for (i, word) in chunk.chunks_exact(4).enumerate() {
            w[i] = u32::from_be_bytes([word[0], word[1], word[2], word[3]]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16].wrapping_add(s0).wrapping_add(w[i - 7]).wrapping_add(s1);
        }
        let mut v = h;
        for i in 0..64 {
            let s1 = v[4].rotate_right(6) ^ v[4].rotate_right(11) ^ v[4].rotate_right(25);
            let ch = (v[4] & v[5]) ^ (!v[4] & v[6]);
            let t1 = v[7]
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = v[0].rotate_right(2) ^ v[0].rotate_right(13) ^ v[0].rotate_right(22);
            let maj = (v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]);
            let t2 = s0.wrapping_add(maj);
            v = [
                t1.wrapping_add(t2),
                v[0],
                v[1],
                v[2],
                v[3].wrapping_add(t1),
                v[4],
                v[5],
                v[6],
            ];
        }
        for (a, b) in h.iter_mut().zip(v) {
            *a = a.wrapping_add(b);
        }
    }
    h.iter().fold(String::new(), |mut s, word| {
        let _ = write!(s, "{word:08x}");
        s
    })
}

fn level_result(x: &[f32]) -> Value {
    let blocks = Levels::blocks(x, Levels::BLOCK_SAMPLES);
    let (rms, peak) = meter_block(x).unwrap();
    json!({
        "samples": x.len(),
        "loudest_dbfs": Levels::loudest_window_dbfs(x),
        "voiced_seconds": Levels::voiced_seconds(x),
        "blocks": blocks.len(),
        "first_block": [blocks[0].0, blocks[0].1],
        "last_block": [blocks[blocks.len() - 1].0, blocks[blocks.len() - 1].1],
        "meter": [rms, peak],
        "wav_sha256": sha256_hex(&wav_bytes(x, 16_000)),
    })
}

fn event_result(event: &ClipEvent) -> Value {
    match event {
        ClipEvent::Samples { id, samples } => json!(["samples", id, samples.len()]),
        ClipEvent::Failed { id } => json!(["failed", id]),
        ClipEvent::Finished { id, clip } => {
            let stats = clip.stats();
            json!([
                "finished",
                id,
                clip.start,
                clip.samples.len(),
                clip.tail_samples,
                stats.loudest_dbfs,
                stats.voiced_seconds
            ])
        }
    }
}

fn clip_result(ops: &Value) -> Value {
    let mut recorder = ClipRecorder::new();
    let mut results = Vec::new();
    for op in ops.as_array().unwrap() {
        let ms = |i: usize| op[i].as_u64().unwrap() * MS;
        let result = match op[0].as_str().unwrap() {
            "ingest" => Value::Array(
                recorder
                    .ingest(&signal(&op[1]), ms(2))
                    .iter()
                    .map(event_result)
                    .collect(),
            ),
            "begin" => json!(recorder.begin(op[1].as_u64().unwrap(), ms(2))),
            "finish" => recorder
                .finish(op[1].as_u64().unwrap(), ms(2), ms(3), ms(4))
                .map_or(Value::Null, |e| event_result(&e)),
            "expire" => Value::Array(recorder.expire(ms(1)).iter().map(event_result).collect()),
            other => panic!("unknown op {other}"),
        };
        results.push(result);
    }
    results.push(json!({"active": recorder.active_ids(), "ring": recorder.ring().count()}));
    Value::Array(results)
}

fn close(a: &Value, b: &Value, path: &str) {
    match (a, b) {
        (Value::Object(x), Value::Object(y)) => {
            assert_eq!(
                x.keys().collect::<Vec<_>>(),
                y.keys().collect::<Vec<_>>(),
                "{path}: keys"
            );
            for (key, value) in x {
                close(value, &y[key], &format!("{path}/{key}"));
            }
        }
        (Value::Array(x), Value::Array(y)) => {
            assert_eq!(x.len(), y.len(), "{path}: length\n{a}\n{b}");
            for (i, (p, q)) in x.iter().zip(y).enumerate() {
                close(p, q, &format!("{path}[{i}]"));
            }
        }
        (Value::Number(x), Value::Number(y)) if x.is_f64() || y.is_f64() => {
            let (x, y) = (x.as_f64().unwrap(), y.as_f64().unwrap());
            assert!((x - y).abs() <= 1e-6 + 1e-6 * y.abs(), "{path}: {x} vs {y}");
        }
        _ => assert_eq!(a, b, "{path}"),
    }
}

#[test]
fn the_rust_port_matches_the_numbers_python_computed() {
    let cases = cases();
    let expect = &cases["expect"];
    assert!(
        expect["levels"].is_object(),
        "audio_cases.json has no expectations: run the Python test with UPDATE_AUDIO_CASES=1"
    );
    for case in cases["levels"].as_array().unwrap() {
        let name = case["name"].as_str().unwrap();
        close(
            &level_result(&signal(&case["signal"])),
            &expect["levels"][name],
            &format!("levels/{name}"),
        );
    }
    for case in cases["clips"].as_array().unwrap() {
        let name = case["name"].as_str().unwrap();
        close(
            &clip_result(&case["ops"]),
            &expect["clips"][name],
            &format!("clips/{name}"),
        );
    }
}

#[test]
fn the_digest_helper_is_sha256() {
    assert_eq!(
        sha256_hex(b"abc"),
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
    assert_eq!(
        sha256_hex(b""),
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    );
}
