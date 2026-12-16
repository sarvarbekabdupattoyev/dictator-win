# dictator-native — the Rust helper process

Status: design (feature/native-helper). Owner area: `dictator.native` (Python side) + `native/` (Rust crate).

## Why

The time-critical parts of Dictator run in Python today and share one GIL with the UI, the asyncio loop and
comtypes calls:

- Windows drops a low-level keyboard hook that answers too slowly (`LowLevelHooksTimeout`, ~1 s, and silently on
  repeated slowness). A GIL stall in the app is a missed or stuck shortcut.
- UI Automation through the `uiautomation` package (comtypes) is slow on big trees and blocks its thread.
- faster-whisper already runs in its own process for this reason (see `dictation/whisper_engine.py`).

So the parts where speed matters move into one native helper, `dictator-native.exe`, a child process of the app.
Policy, UI and everything that talks to people or networks stay in Python.

| Moves to Rust (speed) | Stays in Python (policy and people) |
|---|---|
| low-level keyboard/mouse hook + foreground WinEvent | Allow/Ask/Never, approvals, AppGate, launch/shell refusals |
| microphone capture (WASAPI), 16 kHz ring, levels | Lockdown, seals, injection guard, journal |
| Whisper (whisper.cpp via `whisper-rs`) | UI (PySide6), HUD, settings, l10n |
| paste primitives: clipboard, SendInput Ctrl+V, reactivate | Paster logic and paste rules (`paste.py`, `paste_rules.py`) |
| UI Automation read and act (the `DesktopDriver` commands) | Telegram, bot, proxy, agent, automations |
| `SendInput` (chords, text) | gesture/session state machines (`gesture.py`, `session.py`) |

The helper is a **hand, not a brain**: it does exactly what Python asks, after Python has made every policy
decision. It never reads config, secrets or the journal, opens no socket, listens on no port and makes no network
request. Python is the only client; the agent never talks to it.

## Process model

```
dictator-app (Python)                                   dictator-native.exe (Rust)
 dictator.native.NativeHelper  --stdin  JSON lines -->   reader thread -> dispatcher
   futures by id, event bus   <--stdout JSON lines --    writer thread (the only stdout writer)
   journal (redacted)         <--stderr text logs ---    hook thread | audio thread | whisper thread | uia (COM) thread
```

- One helper per app. Started by the supervisor in `dictator.native` at app start when it is switched on (and a
  capability is not `off`), or by the first `use()` of a capability that wants it.
- The child is put in a Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, so it dies with the app. It also
  exits within 1 s when stdin reaches EOF and on `sys.shutdown`.
- Executable lookup (never `PATH`): `DICTATOR_NATIVE_EXE` (absolute path, dev only), then `{app}\bin\
  dictator-native.exe` next to the installed runtime, then `native/target/release/dictator-native.exe` in a
  source checkout.
- Health: `hello` within 5 s of start; `sys.ping` every 5 s; two missed pongs (3 s each) = hung → kill, restart.
- Restart: backoff 0.5, 1, 2, 4 … 30 s (doubling with each crash in the window). An exit, a hang, no `hello` in
  5 s or a malformed `hello` is a crash; 5 crashes within 2 minutes → state `failed`: every capability falls back
  to its Python implementation, Settings shows it, the user can retry; the next app start retries too. A missing
  executable or another protocol major is `failed` at once (restarting the same exe cannot help).
- After an automatic restart the supervisor replays state (hook policy, audio device, loaded model) through the
  `on_restart` callbacks capabilities registered: they run after the new helper's `hello` and before it is
  reported `ready`, so `use()` says no until the replay is done. All callbacks together get 10 s; a replay that
  does not finish counts as a hung helper. A failing callback is journaled and the helper still becomes ready (the
  capability falls back by itself). The first start, `retry()` and switching off and on again are no replay:
  capabilities see them as a `native.state` event with state `ready`.

## Protocol v1 (JSON Lines)

One UTF-8 JSON object per line, `\n`-terminated, at most 4 MiB per line. Binary data (audio) never goes through
the pipe: clips stay inside the helper or are exchanged as WAV files in `DICTATOR_HOME\tmp` (random names, deleted
after use).

```jsonc
{"id": 17, "method": "paste.press", "params": {"app": "notepad.exe"}}          // request (Python -> helper)
{"id": 17, "ok": true, "result": {}}                                             // response
{"id": 17, "ok": false, "error": {"code": "timeout", "message": "..."}}          // error response
{"event": "hook.input", "data": {"kind": "key", "at": 123, "code": 65, "down": true}}  // event (helper -> Python)
```

- `id`: positive integer chosen by Python, unique per helper lifetime. Responses may come out of order.
- Error codes: `bad_request`, `unknown_method`, `unavailable` (feature not built or device missing), `timeout`,
  `busy`, `denied` (Windows refused, e.g. UIPI / elevated target), `locked` (desktop locked), `internal`.
- First line from the helper: `{"event":"hello","data":{"protocol":1,"version":"x.y.z","features":[...]}}`.
  Python refuses a different protocol major and falls back.
- Bad lines: a line the helper cannot read as a request (over 4 MiB, not UTF-8, not JSON, not an object, no positive
  integer `id`) gets `bad_request` with `"id": null`; a readable `id` with a bad `method` or `params` gets
  `bad_request` with that id. Python sends only lines it built itself and never one over 4 MiB, so a null-id
  `bad_request` means a client bug: the supervisor logs it (it cannot fail one particular call). Blank lines are
  ignored; `\r\n` is accepted. `params` may be omitted or `null`; a method refuses params it does not know.
- `sys.ping` → `{"pong": true}`, answered on the reader thread, so a pong proves the reader is not stuck.
  `sys.features` → the `hello` data plus `methods`. `sys.shutdown` → `{}`, then the helper stops reading, flushes
  stdout and exits within 1 s (also on stdin EOF). Exit code 0 after EOF or `sys.shutdown`, 1 when stdin or stdout
  broke, 2 for bad command-line arguments (`--version` and `--help` are the only ones).
- Inside the helper a method is either *sync* (answers on the reader thread; must be quick) or *deferred* (answers
  later from its own worker thread through a `Responder`; a responder dropped unanswered answers `internal`). A panic
  in a method answers `internal` and the helper keeps serving; a panic in the reader or writer thread ends it.
- stderr: one line per log message (`LEVEL [thread] target: message`, panics included), level from
  `DICTATOR_NATIVE_LOG` (`off`…`trace`, default `info`). The supervisor must drain stderr continuously: a full stderr
  pipe would stall the helper. Logs never carry user content (params, clipboard, dictated text, window titles).
- Times (`at`, `from_time`, …) are nanoseconds on the QueryPerformanceCounter clock, the same clock as Python's
  `time.monotonic_ns()` on Windows, so hook and audio times compare directly with Python's.
- Shared test vectors: `tests/native/protocol_cases.jsonl` — requests, expected responses and malformed lines.
  Both `cargo test` and pytest read it, so the two sides cannot drift.

### Methods (v1)

| Namespace | Methods | Events |
|---|---|---|
| `sys` | `ping`, `shutdown`, `features` | `hello`, `log` (warnings worth journaling) |
| `hook` | `start`, `stop`, `reinstall`, `set_policy` (binding, cancel, cancel_active, passthrough, recorder), `modifiers`, `drop_stale_modifiers` | `hook.input` (`kind`: flags, key, mouse, tapDisabled, foreground — same fields as `RawInput`) |
| `audio` | `devices`, `start` (device), `stop`, `clip_begin` (id, from_time), `clip_finish` (id, released_at, through, deadline), `clip_cancel`, `clip_save` (id → WAV path) | `audio.level` (~20 Hz), `audio.clip`, `audio.device_lost` |
| `whisper` | `load` (model_path, device, threads), `status`, `transcribe` (clip id or WAV path, languages, preview), `cancel` | `whisper.status` |
| `input` | `chord` (chord, `source` voice\|agent), `text` (text, `source`; batched like `uia.text_batches` / `paste_rules.typing_chunks`), `modifiers` (held, risky), `wait_modifiers` (limit_ms, poll_ms) | — |
| `clipboard` | `sequence`, `capture` (→ `handle`, `concealed`, `slow`), `write` (text, transient), `restore` (handle), `release` (handle), `text` | — |
| `window` | `target` (hwnd, pid, exe, elevated, class, title), `reactivate` (hwnd), `input_revision`, `locked` | — |
| `uia` | `windows`, `running` (exe), `preceding_text`, `run` (command, args, stdin, target) — the `DesktopDriver` commands of `winctl/desktop.py` (OBSERVE + ACT) | — |

Paste primitives (T03): `input.*` events carry a marker in `dwExtraInfo` chosen by `source` (`voice` = dictation's
`VOICE`, `agent` = desktop control's `AGENT`, the default); `voice` text is dictation's typing (20 UTF-16 units per
batch, a line break is Shift+Enter) and `agent` text is winctl's (200 events per batch, a line break is Enter). The
helper refuses chords Python refuses (Windows key, Ctrl+Esc, Ctrl+Alt+Del, ...) with `bad_request` and types nothing
while the session is locked (`locked`); the pinned-window guard stays in Python, which sends agent text one
200-event piece per call. The clipboard lives on its own thread with a message-only window; a `capture` stays in the
helper (at most 8 captures / 256 MiB, oldest dropped, `release` frees one) and a `concealed` one is never restored.
`window.input_revision` counts the helper's own hook input and stays 0 until the hook (T04) runs there: the paster
keeps using the Python hook's counter until then. `window.target` has no focused-element data (UI Automation).
Python: `dictation.paste_native.NativePastePlatform` (per-operation fallback) and `winctl.uia.send_chord/send_text`.

The hook decides swallowing **inside the callback** from the last `hook.set_policy` (it cannot wait for Python);
events go to a bounded channel that never blocks the hook (when full, mouse events are dropped first, then the
drop is reported in `sys.log`).

## Rollout and fallback

Switches in `state/native.json` (owned by `dictator.native`; not a `config.json` block, which belongs to `core`, so
the area edits only its own file — like `state/dictation.json`): `enabled` (off until the last task turns it on) and
one switch per capability — `hook`, `audio`, `whisper`, `paste`, `input`, `uia` — each `auto | on | off`. `auto` and
`on` = native when the helper is ready and lists the capability's features in `hello`, else the existing Python
code; `auto` leaves room for a capability's own extra rule (Whisper: the benchmark), `on` asks for the helper
whenever it can be used. Features per capability: `hook` → `hook`, `audio` → `audio`, `whisper` → `whisper`,
`paste` → `clipboard` + `input` + `window`, `input` → `input`, `uia` → `uia` (`dictator.native.CAPABILITY_FEATURES`).
The Python implementations stay as the fallback; nothing is deleted in this project.

Whisper: new engine kind `native` in `engine_plan.py`. faster-whisper stays. `automatic` picks the engine the
benchmark (task T09) shows faster at equal quality on this device; the result is stored, not guessed.

## Python side (`dictator.native`)

`install(harness)` puts a `NativeHelper` at `harness.components["native"]`; other areas use it only through
`contracts.NativeHelperLike` (no imports of `dictator.native`):

- `use(capability, wait=0)` → bool, asked each time a capability chooses; starts a wanted helper that is `off`.
- `mode(capability)` → `auto | on | off` (`off` everywhere while `enabled` is off).
- `call(method, params, timeout)` (any thread) / `acall(...)` (asyncio, never blocks the loop) → `result`, or
  `contracts.NativeError(code, message)`: the helper's codes, plus local `not_running` (no process, or it exited
  while the call waited), `timeout`, `busy` (1024 requests queued), `bad_request` (a request that cannot be sent:
  not JSON, params not an object, over 4 MiB). Any error = fall back for this one operation.
- `on(event, fn)` → unsubscribe; callbacks run in order on one `native-events` thread and must be quick. The queue
  holds 10 000 events or 64 MiB of their lines; beyond that events are dropped, journaled, and reported to
  subscribers of `native.dropped` (`contracts.NATIVE_DROPPED_EVENT`, data = {event: count}) so a stateful adapter
  (pressed keys) can resync. `native.state` (`contracts.NATIVE_STATE_EVENT`) is local too: the helper's state
  changed (data = `NativeHelperStatus`); helper events with a `native.` name are dropped. Events keep the helper's
  order among themselves, but a call's answer is resolved on the reader thread, so it may arrive before events the
  helper sent ahead of it.
- `on_restart(fn)` (replay, see above), `status()` → `NativeHelperStatus` (state off | starting | ready |
  restarting | failed, version, features, last error, restarts, exe), `retry()` after `failed`.
- `switches()` and `configure(enabled=..., hook=...)` for the Settings page (T10). Switching off stops the helper
  (and turns `failed` into `off`), switching on starts it. `start()` never blocks; `stop()` waits up to ~6 s (or
  until a `start()` from another thread supersedes it); `close()` at app exit.

Threads: `native-supervisor` (lifecycle, pings), per process `native-reader` (stdout → futures / events),
`native-writer` (the only stdin writer, bounded queue: a helper that stops reading never blocks a caller) and
`native-stderr` (drained all the time → journal category `native`, control characters removed, 400 chars a line,
50 lines a minute). Every line from the helper is parsed as untrusted input (`dictator.native.protocol`); unreadable
lines after `hello` are skipped and journaled (rate-limited), a null-id `bad_request` is journaled as a client bug.
The child is started with `CREATE_NO_WINDOW` and put in its own `KILL_ON_JOB_CLOSE` Job Object (ctypes, one per
process): closing it on a kill or restart also ends anything the helper started, and Windows closes it when Dictator
ends however it ends. Each pipe thread closes its own pipe. Stop is `sys.shutdown`, then stdin EOF, then kill after
1 s.

## Build and ship

- `native/` Cargo workspace, crate `dictator-native` (bin + lib for tests). Toolchain pinned in
  `native/rust-toolchain.toml`. Release builds with MSVC on CI (`windows-latest`), `panic = "abort"` off (a panic
  in a worker thread becomes an `internal` error and an exit the supervisor sees).
- Dependencies pinned with `Cargo.lock`: `windows` (Win32 + UIAutomation), `serde`/`serde_json`, `whisper-rs`,
  `wasapi` or `cpal`, `crossbeam-channel`, `thiserror`. `cargo audit` in CI.
- Release: `release.yml` builds `dictator-native.exe` and the installer puts it in `{app}\bin`. The GGML Whisper
  model is downloaded by the installer's `fetch` step with a pinned SHA-256, into the same models folder as today.

## Tests

- Rust: unit tests (protocol, policy, ring buffer, resampler), an integration test that spawns the exe and speaks
  JSON lines, interactive tests marked `#[ignore]` (they need an unlocked desktop and use only windows they create
  and keys nobody binds, e.g. F24).
- Python: supervisor tests against a fake helper (`tests/native/fake_helper.py`), adapters tested through the
  existing protocols (`PastePlatform`, `DesktopDriver`, `contracts.Transcriber`).

## Tasks

T01 Rust toolchain, crate, protocol core · T02 Python supervisor · T03 input + clipboard + paste primitives ·
T04 keyboard hook · T05 microphone · T06 Whisper · T07 UIA read · T08 UIA act · T09 GPU + benchmark ·
T10 packaging, settings, docs · T11 final review and report.
