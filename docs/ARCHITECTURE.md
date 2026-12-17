# Dictator for Windows — architecture

Port of [TelegramMessenger/Dictator](https://github.com/TelegramMessenger/Dictator) (macOS, Swift, ~113k lines) to
Windows 11. The upstream study is in `docs/study/01..08-*.md`; every module below names the study section it ports.
Read the relevant study file before working on a module: it has the exact constants, routes and rules.

## What changes and what stays

| macOS upstream | Windows port |
|---|---|
| Debian 13 VM (Virtualization.framework), vsock | Docker container `dictator-agent` (Debian 13 / trixie-slim, amd64) + relay sidecar `dictator-relay`, Unix sockets on a shared volume (study 01 §5) |
| Hermes Agent + opencode in the VM | same, inside the container (study 08) |
| Host proxy on vsock 8080, key from Keychain | `dictator.proxy` (aiohttp) on 127.0.0.1:<random>, requests must carry the relay token; key from DPAPI (study 02) |
| Keychain | `core.secrets` (DPAPI blobs per user) |
| Telegram for macOS AI Assistant chat + action service polling `agent.sock` | **Telethon user client** executes the agent's Telegram actions in the user's own account under the same Allow/Ask/Never policy (`dictator.telegram`); the conversation happens in the **desktop chat window** and the **remote-control bot** (study 03, 04) |
| Loom widgets, Telegram add-ons/screen edits, App Intents | not possible in Telegram Desktop: widgets become HTML/PNG cards in the desktop chat and images/notes in the bot; add-ons are dropped (study 03 §5.2) |
| AppleScript Mac scripts, agent-desktop | fixed PowerShell/COM scripts and UI Automation (`dictator.winctl`, study 07 §3, §5) |
| System dictation (Apple Speech, Whisper in VM) | `dictator.dictation`: low-level keyboard hook, WASAPI capture, faster-whisper on the host (+ Whisper in the container as fallback), Qt HUD, clipboard + SendInput paste (study 05) |
| AppKit menu bar app + settings window | PySide6: tray icon, settings window, chat window, approval dialogs, dictation HUD (`dictator.app`) |
| `agent.sock` HTTP API | same HTTP+NDJSON API on 127.0.0.1 with DPAPI-protected bearer tokens (full / setup scope) (`dictator.api`) |
| `agent-harness`, `dictator` CLIs + `dictator mcp` | same commands (`dictator.cli`) |
| UI languages en, es, fa, it, ru, uk | uz (default), en, ru |

## Run modes

- **native (default)**: Hermes Agent runs natively on Windows (official `install.ps1`, pinned version) with
  `HERMES_HOME=%LOCALAPPDATA%\Dictator\hermes`, so it never touches a Hermes the user installed themselves. Its terminal
  and file tools act directly on the PC (full control, as the user asked). The gateway listens on 127.0.0.1:<random> with
  a per-boot bearer key. `harness_mcp.py` and the Hermes plugins reach the proxy at `HARNESS_URL` with the per-boot token
  in `HARNESS_TOKEN` (sent as `X-Harness-Relay`); the model `api_key` is that same token, which the proxy accepts as
  `Authorization: Bearer <token>` on `/llm/*` and replaces with the real key. No isolation: the agent runs as the user,
  so protection is policy-level (injection guard, Allow/Ask/Never, command approvals), and it could in principle read
  Dictator's DPAPI secrets. The UI says so.
- **docker (optional, "isolated")**: the container layout below; the model key and Telegram session are out of the
  agent's reach.

## Process and network layout (docker mode)

```
 Windows (one process: dictator-app, Qt main thread + asyncio "harness-loop" thread)
 ┌───────────────────────────────────────────────────────────────────────────────────────┐
 │ app (PySide6): tray, settings, chat window, approvals, dictation HUD                  │
 │ api: 127.0.0.1:<api>  /v1/status /v1/message (NDJSON) /v1/command ... (bearer token)  │
 │ turns: per-chat sessions -> AgentLink (Hermes API)                                    │
 │ proxy: 127.0.0.1:<proxy>  /llm/v1/* (adds real key)  /harness/* (tools, bootstrap)    │
 │ telegram: Telethon executor + policy;  bot: Bot API long-poll runner                  │
 │ dictation: hook + mic + faster-whisper + paste     winctl: scripts + UI Automation     │
 └───────▲───────────────────────────────────────────────────────┬───────────────────────┘
         │ host.docker.internal:<proxy>  (+ X-Harness-Relay token)│ 127.0.0.1:<hermes> (published by relay)
 ┌───────┴───────────────────────────────────────────────────────▼───────────────────────┐
 │ dictator-relay (python:3.12-slim): holds per-boot tokens, never the model key          │
 │   /run/harness/proxy.sock       -> host proxy, adds X-Harness-Relay: <token>           │
 │   /run/harness/root/proxy.sock  -> host proxy, adds X-Harness-Relay: <root token>      │
 │   0.0.0.0:8642 (published 127.0.0.1 only) -> /run/harness/agent.sock                   │
 └───────────────────────────────────────▲───────────────────────────────────────────────┘
                     shared volume dictator-run:/run/harness (AF_UNIX)
 ┌───────────────────────────────────────┴───────────────────────────────────────────────┐
 │ dictator-agent: --network none (internet off) | bridge + NET_ADMIN egress guard (on)   │
 │   socat 127.0.0.1:8080 -> /run/harness/proxy.sock ;  /run/harness/agent.sock -> :8642  │
 │   hermes gateway (API server :8642, bearer key per boot), harness_mcp.py x13 services  │
 └───────────────────────────────────────────────────────────────────────────────────────┘
```

Guest URLs stay exactly as upstream (`http://127.0.0.1:8080/llm/v1`, `/harness/...`), so `bootstrap.sh`,
`harness_mcp.py`, `request_context.py` and the skills port with minimal changes.

## Package layout and ownership

| Package | Owns | Study |
|---|---|---|
| `dictator.contracts` | interfaces between areas — change only additively | — |
| `dictator.core` | paths, config, journal, secrets (DPAPI), approvals, seals, harness composition root | 01 §4, 02 §3 |
| `dictator.proxy` | proxy server, `/llm/*` policy, providers, ChatGPT sign-in + Responses bridge, `/harness/*` routes, injection guard, tool learning | 02 |
| `dictator.agent` | Docker runtime (build, create, start/stop, reset, snapshots via `docker commit`, health, crash marker), bootstrap.sh generation, AgentLink (Hermes API + SSE), sessions | 01, 08 |
| `dictator.guest` | files served to the guest: `harness_mcp.py`, `request_context.py`, SOUL/guides, skills | 01 §1.5–1.6 |
| `docker/agent`, `docker/relay` | images | 01 §5, 08 |
| `dictator.tools` | tool service registry + services: tasks, memory, secrets, web, media, plugins, harness | 06 |
| `dictator.telegram` | action catalog, permissions (Allow/Ask/Never, Full Access, hard rules), Telethon executor, fast path | 03 |
| `dictator.telegram.bot` | remote-control bot (raw httpx Bot API) | 04 |
| `dictator.memory` | memory.json, embeddings index, recall, Deep Memory sync | 06 §4 |
| `dictator.automation` | automations, timers, loops, goals, background tasks, custom agents, groups, missions, hooks | 06 §5 |
| `dictator.api` | client API server, turns (LiveTurns, chat locks, NDJSON), chat commands | 03 §1–2, §4 |
| `dictator.dictation` | gestures, session state machine, audio, engines, cleanup, paste, settings | 05 |
| `dictator.native` | supervisor of the Rust helper `dictator-native.exe` (`native/` crate): spawn, health, restart, fallback, switches in `state/native.json`; adapters live in the areas that use it (`dictation/hook_native.py`, `winctl/uia_native.py`, …) | `docs/NATIVE_HELPER.md` |
| `dictator.winctl` | fixed Windows scripts, UI Automation control, file grants, keep-awake, login item | 07 §3, §5 |
| `dictator.app` | PySide6 UI | 07 §1–2 |
| `dictator.cli` | `agent-harness`, `dictator`, `dictator mcp` | 07 §4 |
| `dictator.update` | in-app updates: GitHub Releases check, verified download, Setup's update mode | — |
| `dictator.packs` | skill packs: GitHub skill repos (ECC built in) fetched at a pinned commit, indexed, scanned (`shield`), items turned on one by one and written into Hermes' `skills/<pack>/`; ECC's Hermes guard hooks; the agent-setup security check (`audit`); `/skills`, the `packs` tool service, Settings → Skills | — |

Rules for parallel work: each area edits only its own package (and its own `tests/<area>/`), adds dependencies only
to its own optional group in `pyproject.toml`, and talks to other areas only through `dictator.contracts` or the
`Harness` registry. Every area exposes `install(harness: Harness) -> None` in its `__init__.py`.

## Security model on Windows (what is kept, what is weaker)

- The model key never enters the container: only the host proxy adds it (unchanged).
- vsock was unreachable from other Mac processes; Windows localhost is reachable by every local process, so: the
  proxy rejects any request without the per-boot relay token; root-only routes need the root token; the Hermes API
  keeps its per-boot bearer key and is published on 127.0.0.1 only; the client API needs a DPAPI-protected token.
- Code-signature peer checks: Windows has no audit-token equivalent over TCP. Tokens are per user (DPAPI), so another
  user can't read them; a process running as the same user could. This is weaker than upstream and documented in the
  Settings → About page.
- Seals: security settings (pairing, permissions, Lockdown, internet, auto-approve, bypass) are HMAC-sealed with
  a DPAPI-held key; an outside edit that loosens is ignored and reported, one that tightens is kept (study 02 §3.3).
  App-side changes of these go through `Harness.save_guarded` (re-seals); a plain `config_store.set` of them is
  taken back by the seal's next check. A seal that can't be trusted puts Lockdown on (the strictest settings); the
  user turns it off in Settings → Agent computer → Lockdown. Unlike upstream there is no daily request limit
  (removed in 0.6.1): the proxy only counts requests.
- Telethon session string is a full account credential: DPAPI only, never in config, journal or the container.
- The user can always take the PC back (`winctl/interrupt.py`): Esc twice stops every run that used the PC, and
  their own mouse or keys pause those runs until the next one. Window screenshots black out UIA password fields
  before encoding and are refused when the fields can't be told. Instant commands (`winctl/instant.py`) run only
  for the user's own words (`TurnService.message(instant=True)`) and through the same `DesktopControl` checks.

## Packaging (Windows installer)

`installer/dictator.iss` (Inno Setup 6.7) builds a ~4 MB `Dictator-Setup-<version>.exe` that carries only the wheel,
`pyproject.toml` and `uv.lock`. Elevated, before any file is copied (so a failure leaves nothing behind), it downloads
uv and python-build-standalone CPython (both SHA-256 pinned), installs the Visual C++ runtime when it is older than
14.40 (Authenticode-checked), and builds `{app}\runtime` with `uv sync --frozen --no-install-project --extra all
[--extra cuda]` plus the wheel. Then, as the signed-in user (not elevated), it runs
`python -m dictator.cli.installer configure|fetch` (config, dictation settings, Whisper model, Hermes, Ollama),
polling a `key=value` status file for progress. Uninstall runs `dictator.cli.installer uninstall [--remove-data]`.
The CPU build of the Rust helper (`native/`, `cargo build --locked --release`, MSVC, static CRT) is built by `release.yml` (or found/built by `installer/build.ps1`, which passes it as `/DNativeExe=`) and installed to `{app}\bin\dictator-native.exe`; uninstall removes `{app}\bin`, an update replaces it with the rest of `{app}`. It runs as a child process of the app (Job Object, stdin/stdout JSON lines), is switched in Settings → Dictation → Native engine, and every capability falls back to its Python implementation when it is off or failed.
`.github/workflows/release.yml` builds, smoke-installs, updates the install in place and publishes on `v*` tags.

Updates: the desktop app checks GitHub Releases (`dictator.update`), downloads `Dictator-Setup-<v>.exe`, verifies it
against the release's `SHA256SUMS.txt` (+ Ed25519 `.sig` when `update/keys.py` has keys), and starts Setup with
`/SILENT /UPDATE=1 /WAITPID=<pid> /SIGNAL=<mutex>`. Setup signals once it runs (past UAC and the AppMutex check), waits
for the app to exit, rebuilds only `{app}` (an upgrade skips `configure`; `fetch` only adds what is missing) and starts
the app again as the user. The data folder (`%LOCALAPPDATA%\Dictator`) is never touched by an update.

## Running

```powershell
uv sync --all-extras
uv run agent-harness provision     # builds the images (first time ~5-10 min)
uv run dictator-app                # tray app
```
