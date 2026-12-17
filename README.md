**English** | [O'zbekcha](README.uz.md) | [Русский](README.ru.md)

# Dictator for Windows

![Dictator for Windows, an AI agent for your PC with Telegram and Deep Memory](site/assets/og.png)

Dictator is a free, open-source AI agent for Windows. Ask it to work with desktop apps, Chrome and files, summarize a Telegram chat, or run a task on a schedule. [Hermes Agent](https://github.com/NousResearch/hermes-agent) runs directly on your PC or in an isolated Docker environment. You can give it tasks from the desktop chat or your own Telegram bot.

[Download for Windows](../../releases/latest) · [Product tour](https://diktator.uz/) · [Guide for AI assistants](site/llms.txt) · [Privacy](PRIVACY.md)

## What Dictator can do

| Capability | What you can do |
|---|---|
| **Windows and Chrome control** | Work with files, interact with apps using Windows UI Automation, and search the web in Chrome. You can also check your Outlook calendar and manage reminders and notifications. |
| **Fast app control** | The agent does a whole task in one call (up to 12 steps, stopping at the first failure), finds a button by its name and reads what changed from the action's own answer, so it asks the model far less often. An optional native engine written in Rust handles the dictation shortcut, the microphone and UI Automation. |
| **Isolated execution** | Run Hermes in a Debian container through Docker Desktop, with a separate workspace and configurable network access. Native mode runs with your Windows user's access. |
| **Telegram account and bot** | Connect your account to search, summarize and respond in chats under Allow, Ask or Never rules. Use a paired personal bot to give the agent tasks from your phone while the PC is running. |
| **Deep Memory** | When enabled, Hindsight and PostgreSQL store extracted facts and the memory graph on your PC. If you choose a cloud model, fact extraction can send conversation excerpts to that provider. |
| **Background work** | Set timers, schedule recurring tasks and watch selected Telegram chats for updates. Review agent actions in the activity log. |
| **Models and extensions** | Use cloud or local models, add MCP tools and enable individual items from scanned skill packs in native mode. Local Whisper dictation is also available. |

The project is an independent Windows port of [Telegram's Dictator for macOS](https://github.com/TelegramMessenger/Dictator).
Send feedback through [GitHub Issues](../../issues), [email](mailto:abdupattoyevsarvar@gmail.com) or [Telegram](https://t.me/sarvarbekabdupattoyev).

## Installation

Download `Dictator-Setup-<version>.exe` from the [**Releases**](../../releases/latest) page and run it
(Windows 10 1809+ or Windows 11, 64-bit). The setup is small (~6 MB) and downloads everything else by itself.
It speaks Uzbek, English and Russian.

What the installer asks, in order:

1. **Access** — "for all users" (UAC prompt, recommended) or "only for me".
2. **Permissions** — microphone (dictation), start with Windows, keep the PC awake while the agent works, and how the
   agent controls the computer: full control (native) or isolation (Docker).
3. **AI model** — ChatGPT plan, Claude, OpenAI, OpenRouter, Grok, Ollama Cloud, local Ollama (you pick the model),
   LM Studio, or "later".
4. **Speech model** — Whisper (`large-v3-turbo` automatically with an NVIDIA GPU, otherwise `small`).
5. **Required components** — Hermes agent, NVIDIA GPU acceleration (if you have a GPU), deep memory on this PC,
   Docker Desktop (isolated mode), the `dictator` commands on PATH, a desktop shortcut.

After that the installer downloads and verifies everything without asking again:

| What | From | Check |
|---|---|---|
| uv 0.13.5 | github.com/astral-sh/uv | pinned SHA-256 |
| Python 3.12.15 | github.com/astral-sh/python-build-standalone | pinned SHA-256 |
| Python libraries | PyPI | hashes from `uv.lock` |
| Visual C++ runtime (if missing or older than 14.40) | Microsoft (aka.ms) | Authenticode signature (Microsoft) |
| Hermes Agent | github.com/NousResearch/hermes-agent | official installer, pinned commit |
| Whisper model | huggingface.co (Systran / mobiuslabs) | — |
| Deep memory (Hindsight + PostgreSQL) | PyPI (`hindsight-api-slim` 1.1.0) | pinned version |
| Ollama + model (if chosen) | github.com/ollama/ollama, ollama.com | pinned SHA-256 |
| Docker Desktop (if chosen) | winget | winget manifest hash |

Depending on your connection this takes 5–20 minutes. If Python or the libraries can't be installed, Setup stops
before copying anything, so you never end up with a Dictator that can't start.

The program goes to `C:\Program Files\Dictator`, your data to `%LOCALAPPDATA%\Dictator`. Installing over an existing
Dictator keeps your settings (provider, language, mode); only what is missing is filled in. When you uninstall
(Settings → Apps), you are asked whether to delete your data too.

**SmartScreen:** the installer is not code-signed yet, so Windows may say "Windows protected your PC" — choose
*More info → Run anyway*. You can compare the file with `SHA256SUMS.txt` from the release:

```powershell
Get-FileHash .\Dictator-Setup-*.exe -Algorithm SHA256
```

Silent install (for IT): `Dictator-Setup-<version>.exe /VERYSILENT /PROVIDER=chatgpt /WHISPER=auto /MODE=native` —
all options are listed at the top of [installer/dictator.iss](installer/dictator.iss).

On the first start Dictator shows a setup guide:
1. On the **Model** page choose the provider:
   - **ChatGPT plan (sign-in through Codex)**: click *Sign in with ChatGPT*. The app shows a code and opens
     `auth.openai.com/codex/device`; enter the code and allow access. No API key is needed; your ChatGPT
     Plus/Pro/Business limits are used. Your sign-in in the Codex app or CLI is not affected (Dictator gets its own
     session).
   - Other providers: enter the API key (it is stored encrypted with DPAPI).
2. **Home** → *Start*. Once the agent is ready, you can write on the **Chat** page.
3. On the **Telegram** page connect your account (you enter the api_id/api_hash from my.telegram.org, your phone
   number and the code yourself).
4. Optional: on the **Telegram bot** page save the token from @BotFather and enable the bot. Choose **Get a pairing code** and send `/pair <code>` in the bot's private chat.

## Run modes

| | Native (default) | Docker |
|---|---|---|
| Where the agent runs | On Windows, `%LOCALAPPDATA%\Dictator\hermes` | In the `dictator-agent` container |
| Control of the PC | Full: terminal, files, apps + UI Automation | Only through Dictator's tools (UI Automation, PowerShell — on request) |
| Model key | Added by the proxy, but the agent runs as the same user as you | Never enters the container |
| Direct agent network access | Uses the Windows network | Can be disabled for the container (`--network none`) |

In both modes every model request of the agent goes through Dictator's proxy (with a new token on every start).
Choose a local model for local inference. The Windows proxy can contact a configured cloud provider regardless of the container's network switch.
When a session that has read messages from strangers wants to do something risky, you are asked first (injection
guard). Telegram actions follow the Allow/Ask/Never rules.

## Command line

```powershell
agent-harness status | start | stop | restart | reset | journal
agent-harness ask local-1 "hello"
agent-harness config show
dictator doctor          # setup steps (also for other AI agents)
dictator mcp             # MCP server for Claude Code / Claude Desktop: claude mcp add dictator -- dictator mcp
```

## Differences from the macOS version

- Telegram Desktop has no built-in "AI Assistant" chat. The app's chat window and a Telegram bot take its place.
  Telethon carries out the agent's Telegram actions in your account.
- Loom widgets and the add-ons that change Telegram's screens exist only in Telegram for macOS. On Windows the agent
  answers with text, tables, images or files.
- PowerShell/COM scripts and UI Automation replace the AppleScripts.

## For developers

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — structure; `docs/study/` — a detailed study of the original project.

```powershell
uv sync --extra all --extra dev          # with an NVIDIA GPU also: --extra cuda
uv run ruff check src tests scripts
uv run pytest -q
powershell -ExecutionPolicy Bypass -File install.ps1   # install from source (with a Start menu shortcut)
```

Smoke tests (no API key, with a fake model): `scripts/smoke_native.py`, `scripts/smoke_docker.py`.

### Release (Windows installer)

```powershell
winget install JRSoftware.InnoSetup                          # once
powershell -ExecutionPolicy Bypass -File installer\build.ps1   # -> dist\Dictator-Setup-<version>.exe
```

On GitHub: raise the version in `pyproject.toml` (and add it to `CHANGELOG.md`), then
`git tag v<version> && git push origin v<version>`. The [Release workflow](.github/workflows/release.yml) runs the
tests, builds Setup.exe, installs and uninstalls it on a clean Windows runner, and publishes
`Dictator-Setup-<version>.exe` and `SHA256SUMS.txt` as a GitHub Release. The installer is not code-signed yet; signing through
the SignPath Foundation is prepared and waits for an application ([docs/signing.md](docs/signing.md)). A
`signtool sign ... $f` command in the `SIGNTOOL` repository secret also works.

The [Website workflow](.github/workflows/pages.yml) publishes to [diktator.uz](https://diktator.uz). It inserts the latest installer link with `scripts/site_release.py` and generates static English, Uzbek and Russian pages from `site/index.html` and `site/i18n.json` with `scripts/site_localize.py`. To preview the build, run both scripts in that order against a copy of `site/` and serve the copy with `python -m http.server --directory <copy>`.

Installer layout: [installer/dictator.iss](installer/dictator.iss) (pages and steps),
[src/dictator/cli/installer.py](src/dictator/cli/installer.py) (the steps run as the signed-in user: settings,
Whisper, Hermes, deep memory, Ollama), [installer/lang/](installer/lang) (Uzbek, English and Russian texts).
