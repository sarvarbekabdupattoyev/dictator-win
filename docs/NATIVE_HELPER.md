# dictator-native — the Rust helper process

Status: released in 0.7.0; `native.enabled` is off by default (see "Rollout and fallback"). Owner area: `dictator.native` (Python side) + `native/` (Rust crate).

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
  executable, another protocol major or an exe Windows cannot load (exit 0xC0000135 "DLL not found" and its kin,
  `helper.LOAD_FAILURES`) is `failed` at once (restarting the same exe cannot help). The helper starts with an
  error mode that shows no Windows dialogs (missing DLL, crash): without it a missing DLL kept a modal "System
  error" box open over the app and the process alive until someone clicked it.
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
- Times (`at`, `from_time`, …) are nanoseconds on the QueryPerformanceCounter clock, computed exactly like Python's
  `time.perf_counter_ns()` (`dictation.clock.now`), so hook and audio times compare directly with Python's.
  `time.monotonic_ns()` is that clock only from Python 3.13; on 3.12 it is `GetTickCount64`, so compare with
  `perf_counter_ns`. `sys.clock` → `{"now": ns}` reads the helper's clock (a test proves the two agree).
- Shared test vectors: `tests/native/protocol_cases.jsonl` — requests, expected responses and malformed lines.
  Both `cargo test` and pytest read it, so the two sides cannot drift.

### Methods (v1)

| Namespace | Methods | Events |
|---|---|---|
| `sys` | `ping`, `clock`, `shutdown`, `features` | `hello`, `log` (warnings worth journaling) |
| `hook` | `start`, `stop`, `reinstall`, `set_policy` (binding, cancel, cancel_active, passthrough), `modifiers`, `drop_stale_modifiers` (settle_ns), `status` | `hook.input` (`kind`: flags, key, mouse, tapDisabled, foreground — same fields as `RawInput`), `hook.stopped` |
| `audio` | `devices`, `start` (device, avoid_bluetooth), `stop`, `status`, `reset`, `clip_begin` (id, from_time), `clip_finish` (id, released_at, through, deadline), `clip_expire` (now), `clip_cancel`, `clip_release`, `clip_save` (id, path, last_samples → WAV) | `audio.level` (~20 Hz), `audio.clip`, `audio.device_lost` |
| `whisper` | `load` (model_path, device cpu\|auto\|gpu, threads, vad_model_path, flash_attn), `status`, `devices`, `transcribe` (clip id + last_samples, or WAV path; languages, preview), `cancel` (id) | `whisper.status` |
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
`window.input_revision` counts the helper's own hook input (0 while the hook runs in Python); the paster reads
it through the hook adapter's `input_revision`, whichever hook runs. `window.target` has no focused-element data
(UI Automation).
Python: `dictation.paste_native.NativePastePlatform` (per-operation fallback) and `winctl.uia.send_chord/send_text`.

The hook decides swallowing **inside the callback** from the last `hook.set_policy` (it cannot wait for Python);
events go to a bounded channel that never makes the hook wait (when it fills, mouse events are dropped first).

Keyboard hook (T04): a port of `dictation/win/hook.py`. One `hook` thread installs `WH_KEYBOARD_LL`,
`WH_MOUSE_LL`, the `EVENT_SYSTEM_FOREGROUND` WinEvent hook and a hidden window for `WM_WTSSESSION_CHANGE`, and runs
its own message loop; the tracker (held modifiers, swallow memo) lives on that thread and is never locked: Python's
`modifiers` / `drop_stale_modifiers` / `reinstall` / `stop` are jobs posted to it, answered through a `hook-replies`
thread so a client that stops reading never stalls the callbacks. Policy wire form:
`{"binding": B|null, "cancel": B|null, "cancel_active": bool, "passthrough": bool}` with
`B = {"key": 1..255|null, "control"|"alt"|"shift"|"win": "left"|"right"|"either"|"both"|null}`; the callback copies a
new policy without waiting (`try_lock`; it allocates nothing and never waits, though the channel's send takes a
short internal lock to wake the forwarder). Swallow rules, markers (`VOICE` passes unseen, `AGENT` only bumps
`window.input_revision`), AltGr's fake LCtrl and modifier auto-repeat are as in Python; routing events to the
settings page's shortcut recorder stays in Python (the helper only needs `passthrough`). The event channel holds
4096 events; mouse events are dropped from half full, everything when full; a drop is logged and, when a key,
modifier or window event was lost, a `tapDisabled` "hook events dropped" is sent right where the hole is (before
the first event queued after it). Every 5 s the thread compares
`GetLastInputInfo` with its last callback (`LowLevelHooksTimeout` drops a slow hook silently): input more than 1 s
newer means the hook was dropped → reinstall, forget tracked keys, `tapDisabled` "hook re-installed" — except while
an elevated window is in front of a non-elevated helper (UIPI keeps that input from the hook by design). A named
mutex (`Local\DictatorNativeHook`) keeps two helpers from hooking at once (`hook.start` → `busy` after 1 s; a
killed helper's abandoned mutex is taken over). `hook.status` reports the callback latency (p50 / p99 / max, 1 µs
buckets) and the drop and reinstall counts. `hook.stopped` means the hook thread ended without `hook.stop`.

Python: `dictation.hook_native.NativeKeyboardHook` has `KeyboardHook`'s surface; `make_keyboard_hook` picks it at
dictation start unless the `hook` switch is `off` (then the plain `KeyboardHook`, as before). It pushes the policy
on every change (worker thread, latest wins) and runs the Python `KeyboardHook` in-process whenever the helper
cannot be used (starting, restarting, failed, off) or sent `hook.stopped` (until the helper process changes): on
every `native.state` event, on a dropped one, and every 5 s it re-selects, always stopping the old hook before
starting the new one, so the two never hook together; a native start that fails asks the helper to stop its hook
first (a start that timed out may have installed it). After a switch it sends the gesture machine a `tapDisabled`
"dictation hook switched" (the new hook knows nothing of keys held before). A restart is
replayed that way (stop Python, `hook.set_policy`, `hook.start`) rather than from `on_restart`, which runs while the
Python fallback still hooks. Its `input_revision` is the helper's `window.input_revision` tagged with the native
start count (never equal across helper restarts or to a Python value).

Microphone (T05): a port of `dictation/audio.py` + `audio_core.py`. One `audio` thread reads WASAPI in shared mode
(crate `wasapi`, event driven, the device's own mix format as `f32`; the default device or one picked like Python's
`pick_device`: name, endpoint id, substring, "avoid the Bluetooth headset"), downmixes the first two channels and
resamples to 16 kHz mono with rubato's FFT resampler (a band-limited sinc, the quality class of soxr HQ; its delay is
trimmed so output stays aligned in time), then stamps each block on the `perf_counter_ns` clock like
`Microphone._callback` (the newest sample's time is "now" minus what the resampler still holds; a block within 20 ms
of the previous end is made contiguous). The ring (10 s), the clip recorder (pre-roll, 2 s gap filling, tail gap,
deadline expiry) and the levels are the same algorithms with the same rounding as `audio_core.py`;
`tests/native/audio_cases.json` is computed by Python and replayed by `cargo test`, so the numbers cannot drift.
`audio.level` carries `rms`, `peak`, `rms_dbfs`, `peak_dbfs`, `start`, `at` (one per 50 ms of audio, the last 10 ms
block like `Meter.ingest`); `audio.clip` is sent when a clip finishes on its own (`kind` finished: `id`, `start`,
`samples`, `tail_samples`, `duration_ns`, `loudest_dbfs`, `voiced_seconds`) or fails (`kind` failed); `clip_finish` and
`clip_expire` return the same payloads in their answers instead. `audio.device_lost` means a read failed or no packet
came for 3 s: the stream is gone and `audio.start` opens it again (Python's session machine retries once, as before).
Audio never crosses the pipe: clips stay in the helper (at most 8 finished clips / 256 MiB, oldest dropped; `clip_release`
frees one) and `clip_save` writes a 16-bit WAV at an absolute `.wav` path Python chose (never overwrites; `last_samples`
for a live preview). Python: `dictation.audio_native.AudioBackend` gives service.py/driver.py `microphone` and `recorder`
with the surfaces of `Microphone` and `ClipRecorder`; every `open` asks `helper.use("audio")` and falls back to PortAudio
on any error; a clip belongs to the implementation that began it.

Whisper (T06): whisper.cpp 1.8.3 through `whisper-rs` 0.16 (cargo feature `whisper`, on by default; GPU builds:
T09, below). One `whisper` thread owns the model; `whisper.load` answers once the model (and the optional
Silero VAD model) is loaded and warmed up, and is a no-op for the options already loaded; `whisper.status` events
say `loading`, `ready` or `failed`. `whisper.transcribe` follows `whisper_engine.py`: speech only through the VAD
with faster-whisper's `vad_filter` options (threshold 0.5, min silence 2 s, pad 400 ms; each speech chunk starts
800 ms earlier still (`onset_lead_ms`, 0-2000, for measuring), because whisper.cpp's Silero port rises 0.6-0.9 s
later than faster-whisper's at some speech onsets and cut first words off (T09; checked on all nine benchmark
clips, `docs/benchmarks/`; the same port also misses whole stretches of some voices, which the lead cannot fix);
segment times are mapped back onto the clip), the language rule (none: Whisper detects; one: forced; several: `whisper_lang_auto_detect`
once, the best of the candidates wins, ties in the given order), `no_context` (=
`condition_on_previous_text=False`), no timestamp tokens, greedy on the CPU and for previews, beam 5 on the GPU (as
faster-whisper: beam 5 on CUDA, 1 on the CPU). The answer has `text`,
`language`, `confidence` (exp of the mean token log-probability), `segments` (start_ms, end_ms, text, no_speech),
`candidates` (their probabilities), `beam` and `timings`. Audio: a clip of the `audio` namespace by id (kept or
still recording, `last_samples` for a preview) or a 16 kHz mono/stereo 16-bit or float WAV at an absolute local
path, a regular file (UNC and device paths are refused; at most 15 minutes, else `bad_request` "The dictation is too
long."). Jobs run one at a time; a preview still waiting is dropped when a newer transcription arrives, and a final
one aborts a running preview (both answer `busy` "superseded by a newer transcription"); `whisper.cancel` answers
the cancelled ones `busy` "cancelled"; at most 8 jobs (loads included) wait. Flash attention is off on the CPU (it
halves the speed there) and on on the GPU (large-v3-turbo on Vulkan: 0.24 s instead of 0.44 s for a 3 s clip);
`flash_attn` in `whisper.load` overrides it, for benchmarks. The build targets the portable x86-64 baseline (`GGML_NATIVE=OFF`: AVX2, FMA, F16C, BMI2;
`native/.cargo/config.toml`); on an older CPU the helper offers no `whisper` feature. whisper.cpp's own log lines
are demoted (info → debug) and its debug lines dropped. Python: `dictation.whisper_native` — engine kind `native`
(chosen, or picked by `automatic`: see "Whisper engine choice"), `NativeWhisper` (model from `dictation.ggml_models`: GGML
files from the official whisper.cpp repository with pinned SHA-256, downloaded in the background next to the
faster-whisper models, loaded lazily and again after a helper restart), the dictation recognizer and
`NativeTranscriber`, both falling back to faster-whisper per transcription on `unavailable`, `not_running`,
`timeout` (after `whisper.cancel`), `internal` or `bad_request`, and whenever the helper is not ready, its GPUs are
not known yet, the GPU is asked for and the helper has none, or the model is missing or failed to load (not tried
again until the helper or the settings change); never on `busy`. While dictation runs with `native` chosen, faster-whisper is started as soon as it may be
needed. Python sends the samples as a float WAV (DICTATOR_HOME\tmp, deleted after the call; leftovers older than 10
minutes are swept on first use).

Whisper on the GPU (T09): cargo feature `gpu-vulkan` (whisper.cpp's Vulkan backend: any recent NVIDIA, AMD or Intel
driver) or `gpu-cuda` (NVIDIA only; needs the CUDA toolkit and MSVC to build and its runtime DLLs beside the exe:
built by nobody yet). A GPU build keeps the CPU backend. `whisper.devices` (answered on the `whisper` thread, because
looking at the GPUs starts the driver: never on the reader thread; whisper.cpp's `system_info` for the same reason)
lists the GPU backends built in, whether their runtime is there, and the GPU devices (`name`, `backend`,
`description`, `memory_mb`, `integrated`). `whisper.load` `device`: `cpu`; `auto` = the GPU when there is one, else
the CPU; `gpu` (also `cuda`, `vulkan`) = a GPU or `unavailable` "no GPU this Whisper build can use". The first
discrete GPU wins over an integrated one (whisper.cpp's `gpu_device`). On the GPU the warm-up also runs language
detection and a beam-5 decode, so the first dictation does not wait for Vulkan to compile its pipelines (2.3 s
before, 0.24 s after); `whisper.status` reports `device` (cpu/gpu), `gpu` (its name), `flash_attn` and `gpus`. A
Vulkan build imports `vulkan-1.dll`, which comes with the GPU driver, not with Windows: MSVC builds delay-load it
(`build.rs`) and the helper keeps its `whisper` feature off without it (`gpu::runtime_present`), because any use of
ggml — even on the CPU — would start the Vulkan backend. The local GNU build cannot delay-load: it needs the DLL to
start. Python: `NativeWhisper` asks `whisper.devices` once per helper process (off the events thread); the dictation
setting `whisper_device` `cpu` sends `cpu`, `cuda` sends `gpu` and `auto` sends `gpu` when the helper has a GPU, else
`cpu`; `whisper_model` `auto` is large-v3-turbo on the GPU and small on the CPU, like faster-whisper.

Whisper engine choice (T09): `automatic` prefers `native` only where a stored measurement says so, never by guess
(`dictation.engine_bench`). A measurement is `scripts/bench_whisper.py` run on this PC: the same nine clips (Uzbek,
Russian, English; 5, 15, 60 s; FLEURS, CC BY 4.0, committed in `tests/dictation/fixtures/whisper-bench`) through
both engines with the app's own settings (`whisper_model`/`whisper_device` pairs), cold start and warm, scored by
word error rate against the reference (Uzbek transcripts transliterated to Latin first: Whisper writes Uzbek in
Cyrillic). Rule: native is preferred when both engines were measured on the whole clip set, its WER is not worse
than faster-whisper's by more than 2 points in **every** language, and it is faster on the median clip (the median of
the per-clip warm-time ratios: every length counts alike, one slow 60 s outlier does not decide). The rule errs
towards faster-whisper, the engine everybody has today. The measurement is stored in `state/dictation-engine-benchmark.json`
keyed by the settings pair, a machine id (a hash of the CPU and display adapter names) and the app version, read
when the dictation service is made and when it starts (`reload_benchmark()` is there for a Settings action; none
calls it yet, and the app cannot measure by itself: the clips are test fixtures); no measurement,
or one for other settings, another machine or another version, leaves `automatic` on faster-whisper. Even when
preferred, native runs only when it can (`NativeWhisper.usable`), else faster-whisper, and its recognizer still falls
back per transcription. Results on the development PC: `docs/benchmarks/`.

UI Automation, read side (T07): one `uia` thread (COM MTA, per-monitor DPI aware so rectangles are physical pixels like
the Qt app's) owns the UI Automation client (connection timeout 2 s, transaction 5 s) and the table of snapshot refs (the
last 6, as in Python). `uia.windows` (optionally `hwnds` to describe exactly those), `uia.running`, `uia.preceding_text`
(`FocusProbe.preceding_text`), `uia.ref_info` (a ref's pid, top-level hwnd and password flag, for `target()`) and `uia.run`
(`command`, `positional`, `flags`, `target` = the pinned `hwnds` + `owners`, `screenshot_dir`, `timeout_ms`) are deferred:
they queue a job (64 at most, else `busy`) and answer from the thread, so a frozen app never stalls the reader. `uia.run`
takes the `OBSERVE_COMMANDS` and (T08) every `ACT_COMMAND` but `launch` (`bad_request` for `launch`); a command's own failure (Python's
`DesktopError`) is an *ok* response `{"error": {"message", "retry"}}`, a success `{"data": ...}`. Output is the Python
driver's, line for line (`_short`, `_line`, role names, key order); a snapshot's tree text is cut at 64 000 characters
(Python cuts the answer at 60 000). Tree walks use a cache request (`ControlView`, subtree, Full mode). Python:
`winctl.uia_native.NativeUIADriver(UIADriver)` is the desktop driver; observe commands go to the helper when `use("uia")`,
any helper error falls back to Python for that command (a helper `timeout` is a `DesktopError`: asking again could
repeat a wait). Refs belong to whoever made the snapshot, and a helper snapshot's elements cannot be used by Python's
ACT commands, so `snapshot` and `find` stayed Python (`native_refs=False`) until T08 moved the act side; `get`, `is`
and `screenshot` go native only for refs the helper made. `screenshot` (both sides, 0.8.0) blacks out the window's
UIA `IsPassword` fields before the PNG is encoded: looked up before and after the capture, both answers masked with a
3 px pad (`capture::capture_masked`, `capture.capture_window(hide=...)`); a failed lookup, a window that moved, or
password fields in a window Windows scales (`capture::scaled_by_windows`) mean no picture, and the answer carries
`masked` (fields). `input.halt` (quick, answered on the reader thread) bumps a counter that the act side's send
guard checks before every `SendInput` batch: Python calls it when the user stops (Esc twice) or takes over, so an
agent `type`/`press` running in the helper stops at its next batch.

UI Automation, act side (T08): `uia.run` also takes `stdin` and runs click, right-click, type, set-value, clear, focus,
select, toggle/check/uncheck, expand/collapse, scroll, scroll-to, press, the window commands (focus/minimize/maximize/
restore/move/resize/close-app), clipboard-get/set/clear, the notification commands (the same "not supported" refusal) and
open-system-surface (`uia/commands/act.rs`). Same answers, messages and `retry` as `winctl/uia.py`. Keys go out through
`input` (`press_chord_guarded`, `type_text_guarded`) with the pinned-window guard run before every batch: the window is
still in front, same process, no secure screen. A locked desktop refuses `press`, `right-click`, `focus-window` and
keyboard `type` with the same message as Python; the UI Automation patterns keep working. The clipboard commands run on
the `clipboard` thread (`clipboard::read_for_agent`/`set_for_agent`/`clear_for_agent`) and still refuse a concealed
clipboard. `launch` stays in Python: it is path policy (`launch_refusal`, `resolve_launch_target`) plus `ShellExecute`,
and its approval is keyed on the path Python resolved, so moving it would only duplicate that policy. `NativeUIADriver`
now runs with `native_refs=True`: a command that takes refs goes to the helper only when all its refs are the helper's,
else to Python. An ACT command falls back to Python only when the helper says it did not start (`not_running`, `busy`,
`unavailable`, `unknown_method`); after a timeout or any other error it never repeats (keys or a value may already be
sent). `type`, `press` and `right-click` need `use("input")` as well as `use("uia")`. `press` still validates the chord
in Python (the key policy and its messages stay there) before the helper is asked.

## Fewer round trips (the agent's Windows tools)

Measured on a real session (the journal, 2026-12-17, model `gpt-6.2-sol`): "which windows are open" took 4 model
requests and ~12 s, of which the tool ran 7 ms; "minimize, maximize, restore and move Notepad" took 25 requests and
~70 s, of which the tools ran ~0.8 s. A request costs 2-4 s whatever it carries, so the helper's speed is not what
the user waits for: the number of requests is. Four changes cut them, all in the Python policy layer
(`winctl/desktop.py`), so every step keeps the checks of a single call:

- **Called without a search.** Hermes defers every MCP tool behind `tool_search` / `tool_describe` / `tool_call` and
  has no switch to keep one loaded. The SOUL and handbook (`guest/soul.py`, `WINDOWS_APPS`) now spell out the two
  tool names and their argument shape, so the model goes straight to `tool_call`: three requests fewer per message
  (search, describe, guide). The guide is a reference now, not a first step.
- **Steps.** `operate_windows_apps {steps: [{command, args, stdin}, ...]}`: up to 12 commands (ACT and OBSERVE) in
  one call, run in order. Every step is a whole `_call_on` (its own tool's rule, refusals, approval, pinned
  windows); all steps are validated before the first runs; the batch stops at the first failure and answers with
  the steps that ran, `failed` (`step`, `command`, `message`, `retry`) and `not_run` (the outcome comes first in
  the answer, so the output cap can only cut a long snapshot). A first step that fails is a plain error. No step
  starts after 120 s of work (the time the user takes to answer an approval is not counted), nor after 480 s
  in all, so the batch always ends with its own answer before the service's 800 s timeout cancels the call. File grants come only
  from the steps that completed, never from a failed step's message.
- **Elements by name.** A command that takes a ref also takes `--app/--window` with `--name [--role] [--id]`: the
  control layer runs `find` (under the inspect rule) and goes on only with exactly one match (the exact name wins
  over longer ones, the one on screen over scrolled-away twins); none or several is a `retry: safe` error that
  lists the candidates, and 20 or more matches is always "too many", since the search stopped there. It saves the
  snapshot round trip when the model knows what the button says. `find` keeps its matches in a table of their own
  (16 lookups, beside the 6 snapshots, in both drivers), so a batch of named elements or a long `wait` never makes
  the refs of the model's snapshot go stale.
- **`after`.** An action's answer says what it changed, so the model does not look again: `windows` (the pinned
  windows: `state` normal|minimized|maximized, `rect`, `foreground`), `opened` / `closed` (top-level windows of
  the same program that came or went: a dialog, a menu), `element` (role, name, enabled, focused, checked,
  expanded, selected, and the value), `windows_changed` (about windows only; what happened inside one is in
  `element`), `settled_ms`. When the text came through stdin, the value, the element's name and all window titles
  stay out. When the user's rule for `inspect_windows_apps` is Never there is no `after` at all. It is read after
  a settle wait (`winctl/settle.py`): at least 150 ms for commands that can open a window (30 ms for the rest),
  then until two looks 40 ms apart agree, 800 ms at most. A failure of this extra look never fails the action.
  Not for `launch` (it reports its new windows itself), the clipboard and notification commands.

Smaller things: `snapshot --visible` leaves out elements that are scrolled off screen and counts them in
`offscreen_left_out` (Python and helper, same output); `wait --app ...` looks again after 50, 100, 100 and then
every 250 ms instead of always 250; `launch` looks for its window every 100 ms instead of 300.

Not measured yet: the same two tasks after the change (it needs the model in the loop). Expected from the request
counts: 4 → 2 and 25 → 3-4.

## Rollout and fallback

Switches in `state/native.json` (owned by `dictator.native`; not a `config.json` block, which belongs to `core`, so
the area edits only its own file — like `state/dictation.json`): `enabled` (off by default: see below) and
one switch per capability — `hook`, `audio`, `whisper`, `paste`, `input`, `uia` — each `auto | on | off`. `auto` and
`on` = native when the helper is ready and lists the capability's features in `hello`, else the existing Python
code; `auto` leaves room for a capability's own extra rule (Whisper: the benchmark), `on` asks for the helper
whenever it can be used. Features per capability: `hook` → `hook`, `audio` → `audio`, `whisper` → `whisper`,
`paste` → `clipboard` + `input` + `window`, `input` → `input`, `uia` → `uia` (`dictator.native.CAPABILITY_FEATURES`).
The Python implementations stay as the fallback; nothing is deleted in this project.

**Default (T10 decision): `native.enabled` stays `false`.** The hook, microphone, paste and UIA-act paths were
only tested with fake helpers and on a locked desktop (T03–T05, T08 "needs a manual run"); a default that can lose a
user's shortcut is not worth it before a person has run them once. Turning it on is one checkbox (Settings →
Dictation → Native engine, with the per-capability modes under "Advanced"); making `true` the default for new
configs is a one-line change in `dictator.native.settings.NativeSettings.enabled` plus its test, after the manual
runs listed in the T10/T11 handoffs.

Whisper: new engine kind `native` in `engine_plan.py`. faster-whisper stays. `automatic` picks the engine the
benchmark (task T09) shows faster at equal quality on this device; the result is stored, not guessed ("Whisper engine
choice" above).

## Python side (`dictator.native`)

`install(harness)` puts a `NativeHelper` at `harness.components["native"]`; other areas use it only through
`contracts.NativeHelperLike` (no imports of `dictator.native`):

- `use(capability, wait=0)` → bool, asked each time a capability chooses; starts a wanted helper that is `off`.
- `mode(capability)` → `auto | on | off` (`off` everywhere while `enabled` is off).
- `call(method, params, timeout)` (any thread) / `acall(...)` (asyncio, never blocks the loop) → `result`, or
  `contracts.NativeError(code, message)`: the helper's codes, plus local `not_running` (no process: the call was
  not sent), `lost` (the helper exited while the call waited: it may have done it, so input and ACT calls never
  repeat it in Python; Whisper and observe calls do), `timeout`, `busy` (1024 requests queued), `bad_request` (a request that cannot be sent:
  not JSON, params not an object, over 4 MiB). An error = fall back for this one operation, except where it may
  already have acted (input, paste, ACT commands: only `not_running`, `busy`, `unavailable`, `unknown_method`).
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
  `wasapi`, `rubato`, `png`, `log`. `cargo audit` in CI.
- Release: `release.yml` builds `dictator-native.exe` (CPU, `--locked`, then `tests/runtime_deps.rs`) and `installer/build.ps1` hands it to Inno Setup (`/DNativeExe=`; `DICTATOR_REQUIRE_NATIVE=1` makes a missing exe an error; a local build without Rust warns and ships without it), which installs it in `{app}\bin`; uninstall removes `{app}\bin`; an update replaces it. The workflow's smoke test checks that the installed exe prints its `hello`. The GGML Whisper
  model is downloaded by the installer's `fetch` step with a pinned SHA-256, into the same models folder as today.
  (`python -m dictator.cli.installer fetch --ggml auto`.) Setup does not pass `--ggml`: `automatic` picks the native engine only with a stored benchmark that shows it faster, and nothing measures in-app yet, so the ~0.5 GB model would sit unused. Run the command by hand to try the native engine.
- whisper.cpp is compiled by `whisper-rs-sys` with CMake; its Rust bindings are generated by bindgen, which needs
  libclang (on CI the runner's LLVM). Local GNU builds (no MSVC on the dev machine) also need, in the environment:
  `LIBCLANG_PATH` (a MinGW LLVM's `bin`, which must also be on PATH for its DLLs), `CMAKE_GENERATOR=Ninja`,
  `CMAKE_CXX_FLAGS='-ffunction-sections -fdata-sections -m64'` (replaces the MSVC-only `/utf-8` whisper-rs-sys adds)
  and `CMAKE_PROJECT_INCLUDE=<repo>/native/mingw/whisper-mingw.cmake` (gives ggml's static libraries back the `lib`
  prefix rustc looks for on the GNU target). `dictator-native/build.rs` links libstdc++ and winpthread statically
  on GNU (~+3 MB), so a local GNU exe imports Windows DLLs only and runs on a clean PC too (`tests/runtime_deps.rs`
  fails on any import that is not part of Windows); releases are MSVC with a static CRT.
- GPU build (T09): `cargo build --release --features gpu-vulkan` with `VULKAN_SDK` set (headers, `vulkan-1` import
  library, `glslc`). CI's `native-gpu` job uses the LunarG SDK 1.4.335.0 (`jakoch/install-vulkan-sdk-action`, pinned
  by commit): newer SPIR-V tools (1.4.363) refuse whisper.cpp 1.8.3's `set_rows_*_rte` shaders ("RoundingModeRTE ...
  specified multiple times"). Locally (GNU, no admin) the SDK is assembled from MSYS2's mingw64 packages
  (vulkan-headers and vulkan-loader 1.4.363, shaderc 2025.5, glslang 16.1, spirv-tools 1.4.335; signatures checked)
  and `native/mingw/whisper-mingw.cmake` also gives `ggml-vulkan` its `lib` prefix. The exe grows from ~6 MB to ~45 MB
  (the compiled shaders). T10 decision: the release ships the **CPU build** only (CI runners have no GPU to prove
  the Vulkan path, the Vulkan exe is 8x bigger). The `native-gpu` CI job keeps the Vulkan build compiling; shipping
  it later is a one-line change in `release.yml` (the Vulkan exe is a superset that falls back to the CPU and turns
  Whisper off without a Vulkan driver).

## Tests

- Rust: unit tests (protocol, policy, ring buffer, resampler), an integration test that spawns the exe and speaks
  JSON lines, interactive tests marked `#[ignore]` (they need an unlocked desktop and use only windows they create
  and keys nobody binds, e.g. F24).
- Python: supervisor tests against a fake helper (`tests/native/fake_helper.py`), adapters tested through the
  existing protocols (`PastePlatform`, `DesktopDriver`, `contracts.Transcriber`).

## Tasks

T01 Rust toolchain, crate, protocol core · T02 Python supervisor · T03 input + clipboard + paste primitives ·
T04 keyboard hook · T05 microphone · T06 Whisper · T07 UIA read · T08 UIA act · T09 GPU + benchmark ·
T10 packaging, settings (Settings → Dictation → Native engine, `app/pages/native_engine.py`), docs · T11 final review and report.
