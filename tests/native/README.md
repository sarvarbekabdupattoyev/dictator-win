# Native helper tests

`protocol_cases.jsonl` holds the shared test vectors of protocol v1 (`docs/NATIVE_HELPER.md`). The Rust side
(`native/dictator-native/tests/protocol_cases.rs`, run by `cargo test`) replays them against the built
`dictator-native.exe`; the Python side reads the same file, so the two sides cannot drift. Change a vector only
together with the protocol, and keep both runners passing.

## Format

One JSON object per line.

- The record with a `hello` key gives the shape of the first line every helper run prints.
- Every other record is a case: `name` (unique), `send`, `expect`, and optionally `ends`.

Each case runs in a **fresh helper process**:

1. Check that the first output line matches the `hello` shape.
2. Write every `send` item to stdin, in order.
3. `ends` = `"eof"` (default): close stdin. `"self"`: keep stdin open; the helper must exit by itself
   (e.g. after `sys.shutdown`).
4. The helper must exit within 1 s of step 3, with exit code 0.
5. The output lines after `hello` must match `expect`, in order, with nothing extra.

`send` items:

| Item | Bytes written |
|---|---|
| `{"json": v}` | `v` as compact JSON, then `\n` |
| `{"text": s}` | `s` as UTF-8, then `\n` (any text, valid JSON or not) |
| `{"hex": h}` | the bytes of hex string `h`, exactly (no `\n` added) |
| `{"pad": {"prefix": p, "fill": f, "suffix": s, "length": n}}` | `p`, then the one-byte string `f` repeated, then `s`, so the line is exactly `n` bytes; then `\n` |

`expect` matching, value by value:

- `"$string"`, `"$int"` (a non-negative integer), `"$array"`, `"$object"`, `"$any"` match any value of that kind;
- an object matches an object with exactly the same keys, each value matching;
- an array matches an array of the same length, element by element;
- anything else must be equal.

Responses to deferred methods may come out of order; cases here only use methods that answer in order.

## Fixtures

- `fixtures/speech-en.wav`: "The quick brown fox jumps over the lazy dog." spoken by Windows' own SAPI voice
  (Microsoft Zira, en-US), 16 kHz 16-bit mono, 3.3 s. Made offline with `System.Speech.Synthesis.SpeechSynthesizer`
  (`SetOutputToWaveFile` with a 16 kHz / 16-bit / mono `SpeechAudioFormatInfo`). Used by `native/.../tests/whisper.rs`
  and `test_native_whisper_real.py`.
