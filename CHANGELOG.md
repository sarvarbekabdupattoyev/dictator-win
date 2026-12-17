# Changelog

## 0.8.0 — 2026-12-17

0.7.0 was tagged but never published; this release carries it.

- **Esc twice stops the agent; your own input pauses it** (`winctl/interrupt.py`). While a desktop-control or
  `run_powershell` call runs (and for 20 s after), a low-level keyboard hook and a mouse poll watch for the user. Keys
  marked with the agent's or dictation's `dwExtraInfo` never count, nor does a held key's auto-repeat. Esc twice
  within a second cancels the runs that used the PC (`TurnService.cancel_session`), kills a running PowerShell script
  and refuses further PC calls of those runs. Any other key, a mouse button or 24 px of travel within a second pauses
  the runs that used desktop control (not a background script) until the next run (switch `pauseOnInput`, on by
  default; the mouse on its way to an approval doesn't count): their next call, an approved one or an approved script
  included, is refused with a message telling the model to stop and report, and typing in progress stops before its
  next batch of keys, in Python and in the helper (new `input.halt`; the helper compares with the count when the
  request arrived). Input in Dictator's own windows (the chat, an approval) is never a takeover. The hook is
  re-installed every 10 s (Windows drops a slow one silently) and only queues; decisions run on the event loop. A call
  that lost its run id never lifts a halt. A toast says what happened. `ToolContext.run_started` tells one run from
  the next.
- **Password fields blacked out of screenshots.** Python and the native helper look up the window's UIA
  `IsPassword` fields before and after the pixels are taken and paint them black (3 px pad) before the PNG is
  encoded; when UI Automation can't answer there is no picture, nor when the window has password fields and Windows
  scales it (its DPI differs from the monitor's), and a window that moves during the shot is refused. Chromium and
  Firefox windows with no field found are asked once more (their trees are built lazily). The result carries
  `masked`, the number of fields.
- **Instant commands without the model** (`winctl/instant.py`). A whole message in Uzbek, English or Russian such as
  "scroll down", "keyingi tab", "открой блокнот" or "press ctrl+s" runs through `DesktopControl` on the window behind
  Dictator's own (tool windows and small always-on-top ones skipped, and Telegram Desktop for a message from Telegram), in
  milliseconds. Phrases are commands with an object; bare words that also answer the agent ("вперёд", "yangila",
  "вниз") are not, and a reply within 30 min to an agent message that asks something near its end always goes to
  the model. Only the
  user's own words count: the app's chat and the owner's bot chat pass `message(instant=True)`; automations, side
  chats and the API go to the model. Allow / Ask / Never,
  app approvals and every refusal apply; off with Windows control off, the operate rule on Never, Lockdown on, or
  the `instantCommands` switch off. An "open X" that names no app falls back to the model. New key names `plus`,
  `equals` and `minus` (Python and the helper).
- Settings → Windows → **While the agent works** holds the two switches.

The three ideas come from Freefall (github.com/walidboulanouar/freefall, MIT): its kill switch, its macOS secure-field
masking and its instant command grammar. No code was copied.

## 0.7.0 — 2026-12-17 (not published on its own; shipped in 0.8.0)

- **Native helper (`dictator-native.exe`)**, off by default. A small Rust program next to the app does the
  time-critical work: the shortcut hook, microphone capture, pasting, keys and mouse, UI Automation and Whisper
  (whisper.cpp, CPU; a Vulkan GPU build exists but is not shipped yet). If it fails or is switched off, the existing
  Python code takes over, so nothing is lost. Settings → Dictation → **Native engine** shows its state (with a Retry
  button) and an *Advanced* fold with an Automatic / On / Off switch for each part. Setup installs it to
  `{app}\bin`. Design and protocol: `docs/NATIVE_HELPER.md`.
  Measured on a test PC: the hook answers a key press in 2–7 µs (p50), a large UI Automation tree (270 elements)
  is read in 48 ms instead of 73. Whisper stays on faster-whisper in *Automatic*: the native engine was slower
  there (0.66x on the CPU).

- **Faster work in Windows apps.** The agent spent almost all its time on round trips to the model, not on the
  actions (measured: 25 requests and ~70 s to arrange one window, under a second of it in the tools). Now it calls
  the Windows app tools without searching for them first, does a whole task in one call (`steps`, up to 12
  commands, stopping at the first failure), names a control by what it says (`--name Save --role Button`) instead
  of taking a snapshot for a ref, and reads what an action changed from the action's own answer (`after`: the
  window's state, dialogs that opened or closed, the element's state). `snapshot --visible` leaves out what is
  scrolled off screen. Every step keeps the same Allow / Ask / Never rule, refusals and approval as before.

## 0.6.1 — 2026-12-07

- **No daily request limit.** Dictator no longer refuses model requests after a number per day (the HTTP 429
  "Dictator daily limit of 100 AI requests is used up"). Settings → Model still shows how many requests went through
  today. The agent's `set_daily_limit` tool is gone; an old `dailyRequestLimit` in config.json, or in a seal written
  by 0.6.0, is ignored and dropped.
- **Lockdown switch** in Settings → Agent computer. When the sealed settings can't be trusted (for example after an
  older Dictator ran on the same data), Dictator applies the strictest settings, which turn Lockdown on; until now
  nothing in the app could turn it off again, so bypass permissions jumped back off and the 100-request limit stayed.
  Lockdown off brings internet and auto-approve back to how they were. Turning bypass on (in settings or in a chat's
  ⚡ menu) while Lockdown is on says so and turns Lockdown off with it; Windows control's "work while locked" check
  names Lockdown as the reason.
- Internet and auto-approve saved in Settings → Agent computer, or by the agent's `set_internet` /
  `set_auto_approve`, are sealed now; before, the seal's next check could take a newly turned-on value back. Under
  Lockdown the agent can't turn either on.

## 0.6.0 — 2026-12-04

- **Skill packs** (`dictator.packs`, Settings → Skills, `/skills`, the agent's `packs` tools). A pack is a GitHub
  repository of agent skills, fetched as one tarball at a pinned commit (`codeload`, system certificates), unpacked
  as text only (no binaries, links, device names or paths over 240 characters) and indexed: skills, slash commands,
  agents, rules, contexts, MCP server entries and the repository's own install groups. Nothing reaches the agent until
  an item is turned on; each one is then written into Hermes' `skills/<pack>/<item>/` (commands keep `$ARGUMENTS`,
  agents become roles for `delegate_task`, rule sets become one skill per language). Dictator removes only the
  folders it wrote (`.dictator-pack.json` digests) and skips a name another skill already has. At most 150 items,
  with the prompt cost shown (~25 tokens each).
  - **ECC** (affaan-m/ECC, MIT, v2.2.3) is built in: 328 skills, 99 commands, 72 agents, 22 rule sets, 37 MCP
    entries, 32 groups. Its two Hermes hooks are offered as items: `config-protection` blocks edits that weaken an
    existing lint/format config, `check-console-log` warns about `console.log` left in edited files. A hook goes into
    `hooks:` in config.yaml, its script under `hooks/dictator/` (agent-protected) and on Hermes' consent allowlist.
    Any other repository can be added (`owner/repo`, a URL, `/tree/<ref>`, `@ref`); anthropic-skills and superpowers
    are suggested.
  - **Scanner** (`packs/shield.py`, after ECC's AgentShield): hidden prompt instructions, remote code execution
    (`curl | sh`, `iwr | iex`, encoded PowerShell), credential and browser-data access, exfiltration endpoints,
    reverse shells, turning safety off, destructive commands, persistence, inline shell, obfuscation, hidden Unicode
    and real-looking secrets. A pattern inside quotes or code (an example of an attack) counts as a note. Blocked
    items can't be turned on; risky items and every hook need a confirmation; MCP entries are added with
    `harness.add_vm_server`, which asks the user itself.
  - **Security check** (`packs/audit.py`): Dictator's switches (bypass, auto-approve, lockdown), hooks Dictator
    didn't add, `hooks_auto_accept`, `skills.inline_shell`, outside skill folders, unknown MCP servers and Hermes
    plugins, and every skill on disk (Hermes' own, Dictator's, packs', and the ones the agent saved — those rate
    one level higher). Read-only.
  - Updating an added pack turns off the items whose new text the scan finds risky or blocked (the user agreed to the
    old text); a pack id that is already a Hermes skill category (Hermes' own `research`, say) writes nothing into
    it; turning on a hook keeps the user's own hooks in `hooks:`; applying runs one at a time.
  - The agent may search and read packs freely; turning items on or adding a repository always asks the user and is
    refused under Lockdown. Native mode only for now (docker mode shows a note).
- **Native mode: `~/.harness` is the agent's own** (`core.paths.agent_home`). Hermes keeps the user's real home for
  its terminal and file tools, so ASSISTANT.md, PLUGINS.md and secrets.env (empty under Lockdown) are written to
  that home's `.harness`, where SOUL and the handbook send the agent; `harness_mcp.py` follows `HARNESS_DIR`, and
  `uninstall --remove-data` removes those files.
- **Secret file names can't collide on NTFS** (`core.secrets`). Names are lowercase base32 + `.secret`; the old
  mixed-case base64 names let two secrets (`env:AE`, `env:A_`) share one file on Windows. Old files move on open,
  safely if interrupted, and a name that lost its value to such a clash is logged (never the value).
- **Website:** a Skills section in English, Russian and Uzbek.

## 0.5.0 — 2026-12-04

- **Linked memory, like an Obsidian vault** (`memory/graph.py`). A person, place or project that comes up again is
  written as a `[[link]]` (also `[[Name|shown text]]`), by the user, the agent (its tools and the daily review are
  told to) or one click on an unlinked mention. Every name has a page: the notes that link to it, the notes that only
  name it (Uzbek and Russian endings count: "Jasurning", "Olimga", "Анной"; "Olimjon" is someone else), the names
  that come up with it, and what deep memory learned about it. Recall follows the links one step, so a note about
  the same person can come along without sharing a word with the message (`LINKED_LINES`, only in the room the
  direct hits leave). The agent can open a page (`memory_page`).
- **Memory graph and "How it works"** (`app/graph_view.py`, `app/pages/memory.py`). Notes, pages, tags and
  deep-memory findings on one force-directed map: zoom, pan, drag, search, hide tags/related/deep/lone notes, double
  click to open, a window of its own. It settles and stops (no timer at rest) and ticks in slices with reduced
  motion. "How it works": the path chats → notes → index → deep memory → recall with live numbers, and a feed of
  what was recalled for which message, saved, synced or forgotten. The ☰ drawer has a Memory row.
- **Pin any chat** (`pinned-chats.json`). Right-click a chat or its header's ⋯ menu → "Pin to top"; pinned chats stay
  above the others in pin order, new activity doesn't move them, unpinning puts a chat back by its last message.
- **Focus rings only from the keyboard** (`app/focus.py`). A click no longer leaves a border on buttons, rows and
  tabs; Tab, Shift+Tab and the arrows show it (`focusVisible`), as browsers do with `:focus-visible`.
- **Smoother interface.** The drawer slides (200 ms out, 150 ms in, nothing with reduced motion). Chat bubbles keep
  their laid-out text, the wallpaper is drawn once per size and only the damaged part is painted, icons are cached
  at the screen's scale (sharp at 125 % and 150 %), and the memory page builds the graph off the UI thread and only
  when it changed. Theme listeners go away with their widgets (`theme.on_change`).

- **Settings of each chat** (`core.chat_settings`, `chat-settings.json`). The header of every desktop chat has a
  model pill and a ⚡ button:
  - Model: "Default — <model>" (the Model page's), a model from the provider's catalog, or any id ("Another
    model…"). The chat's model is kept with the provider it was picked for and used only while that provider is
    configured. Hermes gets it per request (`model` + `provider: "custom"`); the proxy lets the models chats picked
    through like the default (`LLMPolicy.chat_models`). In any chat, also the bot chat: `/model`, `/model <id or
    part of it>`, `/model default`; `/status` shows the chat's model.
  - Bypass per chat: follow the global switch, on or off for this chat alone (a chat's own choice wins). It is kept
    in the sealed snapshot (extra `chat-bypass`), so a hand edit can't turn it on and a snapshot that fails its
    check loses every "on"; Lockdown still turns it off everywhere. Turning it on asks first in the app, and from a
    chat (`/bypass on|off|default`) only the desktop chats can turn it on; `/bypass all on|off` is the global
    switch. Approvals check the bypass of the chat that asks (`ConfirmRequest.chat`).
  - Deleting a chat forgets its settings.
- **Chrome: the user's own Chrome, in its own tab group** (`winctl/chrome.py`). With the Playwright Extension
  installed in the user's Chrome (Chrome Web Store), the agent works in that Chrome, where the user is signed in:
  Playwright MCP `--extension --profile-dir-name <profile> --session-name Dictator --session-color blue`, so its
  tabs go into one "Dictator" tab group, open in the background, and the extension lets it reach only those tabs —
  the user's other tabs are never touched. The profile with the extension is found from the folder names (the last
  used one first). The extension's token (optional: no "Allow" click per connection) is kept with DPAPI as an
  internal secret the agent never sees, and is passed only in the process environment, never in `mcp.json`.
  - Without the extension, or when the user's Chrome can't be reached during a call ("extension did not connect",
    no browser), the call is retried once in the fallback window, with a note to the agent, and auto mode stays on
    the fallback until the user changes something or Dictator restarts. Modes (Windows page → Chrome): my own
    Chrome, else Dictator's profile (default) · my own Chrome, else an incognito-like window (`--isolated`) ·
    always Dictator's profile · always incognito. Without Google Chrome, Microsoft Edge (`--browser msedge`).
  - Acting watch runs never use the user's own Chrome: they run in a separate process (`chrome~acting`) with
    Dictator's profile, whose downloads land in `~/.dictator-chrome-files` as the Telegram gate expects.
  - `MCPServers.adapters`: a server can pick the configuration each call runs with, switch to a fallback and
    describe itself in `list_mac_tools` (`note`); a changed launch restarts the process.
- **Big files from the PC on Telegram, up to Telegram's own limit.** `send_file` takes a file on the user's PC by
  its Windows path (`C:\Users\…\film.mp4`), of any size up to 2000 MB (4000 MB with Telegram Premium), with no copy
  into the agent first: Telethon streams it from the PC in parts. Before, every file went through the agent as
  base64 and stopped at 40 MB.
  - The agent's bridge (`harness_mcp.py`) passes such a path on: from the Docker agent, a `C:\…` path it doesn't have;
    from the native agent, any file of its own over 40 MB. Smaller files of the agent's own still go inline.
  - A file over 40 MB uploads in the background: the call answers `uploading=true` at once, the same file to the same
    place isn't sent twice meanwhile, and the chat that asked gets "✅ sent" or "⚠️ couldn't send … : why" (and the
    agent a note for its next turn). The time limit grows with the size; Dictator's log shows each quarter.
  - What a path may be (Telegram gate): the agent's own folders (the native agent's workspace, Chrome's download
    folder) as before; anything else only through the PC file gate (`contracts.PCFiles`, winctl's `FileGate` without
    its size limit: no Windows, Program Files, AppData, .ssh, Dictator's data…). A PC file no tool showed the agent
    asks the user even with Full Access, showing the path and size, and "Always" then covers only that file. This also
    closes an old gap: a call that gave only a path could make Dictator read any file on the PC.
  - `get_mac_file` (copy into the agent) keeps its 40 MB limit; its description and error now point to `send_file`
    with the Windows path. Downloading from Telegram into the agent (`download_media`) and the user's attachments are
    unchanged (40 MB).

- **Fixes from a review of the whole codebase** (each with a regression test):
  - Security: `open_in_app`/`open_url` accept only rebuilt `tg://` and `https://t.me|telegram.me|telegram.dog`
    links (a crafted `t.me/s/..\..\x.js` ran a local file); nested `stickers[].path` go through the PC file gate
    and file reads are capped per action and run off the loop; chat names resolve exact title → username → contact,
    writes refuse a partial match, and approvals show and key "Always" on the resolved peer id; comma-separated ids
    count toward the mass-action guard; winctl's file gate no longer grants folders from mere mentions (no `~` or
    `%VAR%` expansion, tainted sessions always ask); Windows-key chords, the Run dialog, terminals and shells are
    refused as desktop targets and `launch` never starts shells; the target window is pinned and re-checked before
    every input batch; `clipboard-get` honours the password-manager marker; the ChatGPT path is redacted; the
    shared `llm` key is moved to the provider it was saved for and never sent elsewhere (setup and the CLI save
    `llm-<provider>`); the installer's per-user step runs from `{app}` with `python -P` and `{sys}\chcp.com`;
    `\\?\` and 8.3 path forms are normalized by the guard; update signing runs for release tags only; SOUL and the
    handbook say plainly in native mode that commands run on the real PC; unattended runs (hooks, watches,
    schedules, missions, the review) get no memory context, and the daily review sees transcripts as untrusted
    data with removals capped.
  - Reliability: Telegram keeps its session on transient errors and reconnects with backoff (only Telegram's own
    401/AUTH_KEY_DUPLICATED ends it); the vector index is a compact `memory-vectors.bin` written off the loop, query
    vectors are never saved, similarity is sliced; a new note is never the eviction victim (least recently used
    goes); review operations save once; automations rescheduled while running keep the new time/chat and an
    interrupted acting run is retried as interrupted; one hook batch at a time per chat; one-run session keys stay
    off disk; plan turns set `ToolContext.plan`; dictation re-checks the paste target right before pasting and
    copies on any doubt, skips clean-up unless the field is known not to be a password, submits to Whisper off the
    loop, and no longer leaves other apps muted; agent input carries a marker dictation ignores.
  - App: a chat that goes on in the bot adds the new bubbles instead of rebuilding the view (was ~0.8 s and a scroll
    jump per message); a view keeps at most 300 bubbles; deleted chat pages drop their bridge connection; dialogs are
    freed after use (a typed secret no longer stays in a hidden field); a cancelled approval closes its dialog;
    deleting a busy chat waits for the stopped turn; the Claude Code status shows on the Model page again; the setup
    doctor sees a paired bot.

## 0.4.0 — 2026-12-04

- **Watches that act.** A Telegram watch can now carry out the user's instructions on each new message by itself,
  not only report: "when someone posts a link in the Docs group, open it in Chrome, download the file and send it back
  as a reply to their message". The agent sets it up with `watch_chat` / `update_automation` and `act=true`; Dictator
  shows the user the full instructions and asks once (also answerable from the phone), and again when an acting
  watch's chat or instructions change (re-checked after the answer, so a change made meanwhile is refused).
  Instructions must be the user's own steps (not the default text), at most 2000 characters. Each run gets the
  message ids, sender ids and links (in the text, text links, URL buttons — `message_json` now returns the hidden
  ones as `links`) and reports what it did. Works with the native agent (the Docker agent can't read Chrome's
  downloads on the PC).
  - What a run may do is scoped to that run (`contracts.ActingScope`: the watched chat, the new messages' ids, the
    links posted in them, when it started); between runs nothing extra is allowed.
  - Chrome (proxy guard): on top of a message-started session's read tools, a run may call the Chrome MCP server
    with an allow-list — `browser_navigate` only to a link posted in its messages (scheme, trailing slash and
    %-escapes aside; never localhost or loopback/link-local addresses; intranet addresses are fine), click, wait,
    snapshot, go back, list/select/close tabs, accept a dialog — and no other arguments (no file names, paths,
    typed text or scripts). No web tools, PC tools, other MCP servers, secrets, plugins, mail, phone, memory writes
    or new automations. Those Chrome steps don't ask each time (the user approved them with acting).
  - Telegram (gate): without asking, only `send_file` into the watched chat, as a reply to one of the run's
    messages, without a caption, whose bytes equal a file Chrome saved in its output folder during the run; it is
    sent with exactly those bytes, under the downloaded file's name. Text messages, reactions and any other file
    still ask, so nothing the model writes leaves unasked; Never rules, Lockdown and blocked chats still win.
  - Chrome now saves downloads and other output files in `~/.dictator-chrome-files`
    (`contracts.browser_download_dir`) and names them by absolute paths (`PLAYWRIGHT_MCP_OUTPUT_DIR`,
    `PLAYWRIGHT_MCP_FILE_PATHS=absolute`, unless the server's own env sets them), so the agent can attach what
    Chrome downloaded — before, the relative `.playwright-mcp\…` path pointed into the agent's workspace.
  - When several message-started sessions run at once, calls without a session header go to the acting run.
    Acting runs go one at a time. The duplicate-file guard now tells replies to different messages apart.
  - A run that fails halfway is not repeated (it may already have sent something); the user gets the error. A run
    that couldn't reach the agent is tried once more, with a note to skip messages it already answered.
  - Scheduled tasks page: acting watches show ⚡ and an "Only report" button turns acting off.
- `contracts.ActingWatches` (`harness.components["automation"].acting_watch(session_key)`).

## 0.3.0 — 2026-12-03

- **In-app updates from GitHub Releases** (`dictator.update`). Dictator checks
  `api.github.com/repos/<repo>/releases/latest` a minute and a half after it starts and every 6 hours (Settings →
  About → Updates: check now, turn automatic checks off). A newer stable release shows an "Update Dictator to x.y.z"
  button under the chat list and a tray message once per version. Updating downloads the release's installer, checks
  its size and SHA-256 against `SHA256SUMS.txt` and the Ed25519 signature of that file (`SHA256SUMS.txt.sig`, by
  the release key in `update/keys.py`; CI signs with the `UPDATE_SIGNING_KEY` secret), then runs Setup in its new update mode: no questions, the data folder and the first install's
  choices are kept, files are replaced only after Dictator has exited, and Dictator is started again — also when the
  update fails (the previous version then keeps running). A declined UAC prompt leaves Dictator running.
- Setup: `/UPDATE=1 /WAITPID= /SIGNAL=` (see the top of `installer/dictator.iss`). Every upgrade now keeps a way
  back: uv and Python are moved aside (and not even downloaded when they are current), the runtime is copied to
  `runtime.old` before uv changes it, and a failed install puts everything back. Setup refuses to go on if Dictator
  is opened again meanwhile, and Dictator (`dictator.app.launch`) doesn't start while Setup runs, except the copy
  Setup starts at the end. The verified installer stays locked against changes until Setup runs, and an elevated
  Setup logs into the program folder. The release workflow updates the test install in place and checks that the
  data folder is untouched; `scripts/release_sign.py` signs the checksums.
- About shows the real version (from `pyproject.toml`; it said 0.1.0).
- **Model page: a model list per provider.** The model field is a searchable list filled from the provider's own
  listing (ChatGPT plan, Anthropic, OpenAI, OpenRouter, xAI, Ollama, LM Studio, custom), with display names,
  reasoning levels, context window and price where the provider gives them; any id can still be typed, and the
  recommended models show when the listing can't be reached.
- **Usage and limits card.** ChatGPT plan: the 5-hour and weekly limits, credits and plan, from the endpoint the
  Codex CLI's `/status` reads (`/wham/usage`) and the `x-codex-*` headers of every answer. API keys: the rate limits
  of the last answer (`anthropic-ratelimit-*`, `x-ratelimit-*`); OpenRouter: the key's credit. Plus Dictator's own
  requests today against the daily limit.
- **Claude Code in the provider list.** Anthropic doesn't allow the Claude plan login in other apps, so it is never
  Dictator's model source; the entry shows Claude Code's models (saving writes Claude Code's default model, as
  `/model` does), its 5-hour and weekly limits through an opt-in status line bridge (restorable, never replaces an
  existing status line silently), and token use per model from its session logs with an API-price estimate. A
  button moves Dictator's agent to Claude with an API key.

## 0.2.0 — 2026-12-03

First release with a Windows installer.

- **Dictator-Setup.exe** (Inno Setup, ~4 MB, Uzbek / English / Russian): asks for install rights (UAC) and then, in
  order, **Permissions** (microphone, start with Windows, keep awake, full control or Docker isolation), **AI model**
  (ChatGPT plan, Claude, OpenAI, OpenRouter, Grok, Ollama Cloud, local Ollama with a model, LM Studio) and
  **Speech model** (Whisper, GPU-aware), then **Required components** (Hermes agent, NVIDIA CUDA acceleration,
  Docker Desktop, PATH, shortcuts). Everything else is downloaded and verified without further questions: uv and
  CPython (SHA-256 pinned), every library from `uv.lock` (hash-checked), the Visual C++ runtime (Microsoft
  signature checked), Hermes Agent (official installer, pinned commit), the Whisper model, Ollama (SHA-256 pinned)
  and the chosen local model. If Python or the libraries can't be installed, Setup stops before copying anything.
- Unattended install (`/VERYSILENT /PROVIDER= /WHISPER= /MODE= ...`) and uninstall that can keep or remove the
  user's data.
- GitHub Actions: CI (lint, tests, installer compile) and a tag-triggered release that installs the built Setup on a
  clean runner before publishing it.
- The CUDA libraries (~1.5 GB) moved to their own `cuda` extra, installed only on PCs with an NVIDIA GPU.
- Docker (isolated) mode now builds from an installed copy: the Dockerfiles ship in the wheel and the build context
  gets this PC's root CAs (TLS-inspecting networks).
- Dictator holds a named mutex so Setup/Uninstall ask to quit it instead of replacing files in use.
- Telegram-style chat list and chat view, one Settings page with a first-run guide, day/night themes, a local deep
  memory server, Chrome and power control.

## 0.1.0

Port of the macOS app's areas: proxy, Hermes runtime (native and Docker), Telegram user client and bot, dictation,
Windows control, memory, automation, tools, desktop UI and CLIs.
