"""Interfaces between Dictator's parts.

Every area (proxy, agent runtime, Telegram, bot, dictation, UI, Windows control) is built against
these types only, so the areas can be developed and tested apart. Do not change a signature here
without updating every implementation; add new optional members instead.

Async code runs on one asyncio loop owned by `dictator.core.harness.Harness` (a background thread
when the Qt UI runs). UI code must hop onto that loop with `Harness.submit()`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Literal, Protocol, runtime_checkable

# ---------------------------------------------------------------------------
# Approvals ("Ask me" rules, Mac-side confirmations, bot ✅/✖️ buttons)
# ---------------------------------------------------------------------------

ConfirmAnswer = Literal["approved", "declined", "expired"]

# Kinds that may be answered remotely from the paired Telegram bot (04-telegram-bot.md §confirmations).
REMOTE_KINDS = frozenset({"send_message", "edit_message", "send_file", "gmail-send", "macfile", "watch-act"})
# With the bot's "answer every approval from the phone" setting on, everything else may be answered there too,
# except these (they loosen the user's own security settings and stay on the computer).
COMPUTER_ONLY_KINDS = frozenset({"loosen"})


@dataclass
class ConfirmRequest:
    kind: str                     # e.g. "send_message", "script", "mcp-tool", "egress", "loosen"
    title: str                    # one line, shown bold
    text: str = ""                # details; exact values the agent supplied
    key: str = ""                 # RememberedAnswers key (defaults to f"{kind}|{title}")
    allow_always: bool = True     # show the "Always" checkbox
    remote_ok: bool = False       # may also be answered from the paired bot
    lifetime: float = 170.0       # seconds before it expires as declined
    chat: str | None = None       # chat that caused it, if any
    id: str = ""                  # filled by ApprovalCenter

    def remember_key(self) -> str:
        return self.key or f"{self.kind}|{self.title}"


@dataclass
class ConfirmResult:
    answer: ConfirmAnswer
    always: bool = False
    answered_by: str = ""         # "ui", "bot", "remembered", "timeout"


class ApprovalDesk(Protocol):
    """Somewhere a person can answer a confirmation (the app window, the Telegram bot)."""

    name: str

    async def ask(self, request: ConfirmRequest) -> ConfirmResult | None:
        """Return the person's answer, or None if this desk can't show it. Cancelled when another desk wins."""
        ...

    async def resolved(self, request: ConfirmRequest, result: ConfirmResult) -> None:
        """Another desk (or the timeout) answered; update what this desk shows."""
        ...


# ---------------------------------------------------------------------------
# Telegram (executor of the agent's Telegram actions; Telethon on Windows)
# ---------------------------------------------------------------------------

class TelegramActionError(Exception):
    """A model-readable failure (e.g. 'The user declined sending this message.')."""


@runtime_checkable
class TelegramExecutor(Protocol):
    @property
    def connected(self) -> bool: ...

    def available_actions(self) -> set[str]:
        """Action names this executor implements (the equivalent of /v1/telegram-tools)."""
        ...

    async def call(self, action: str, params: dict[str, Any], *, account: str | None = None) -> Any:
        """Run one action under the Telegram policy. Raises TelegramActionError for model-readable failures."""
        ...


# ---------------------------------------------------------------------------
# Harness tool services (served to the agent as MCP servers through harness_mcp.py)
# ---------------------------------------------------------------------------

# Session keys whose turn in progress is a /plan turn (research and plan only). The turn pipeline marks a session
# for the length of such a turn; every ToolContext made for that session meanwhile, wherever it is made (the proxy
# builds them from the session key), comes with plan=True, so tools that change things refuse to run.
_PLAN_TURNS: set[str] = set()


def begin_plan_turn(session_key: str) -> None:
    _PLAN_TURNS.add(session_key)


def end_plan_turn(session_key: str) -> None:
    _PLAN_TURNS.discard(session_key)


def in_plan_turn(session_key: str) -> bool:
    return bool(session_key) and session_key in _PLAN_TURNS


@dataclass
class ToolContext:
    chat: str | None = None           # chat whose turn made the call (from the session key)
    session_key: str = ""
    agent: str | None = None          # custom agent id
    tainted: bool = False             # injection guard: session read others' text + private data
    said: str = ""                    # the user's own words this turn
    source: str = "chat"              # chat | hook | watch | schedule | task
    acting: bool = False              # a run of a watch the user set to act is in progress here (proxy guard)
    plan: bool = False                # a /plan turn is running in this session: read-only, writes are refused
    run_started: float = 0.0          # time.time() the session's current run began (0.0: unknown); tells one run
                                      # from the next, e.g. a pause the user set by taking the PC back (winctl)

    def __post_init__(self) -> None:
        if not self.plan and in_plan_turn(self.session_key):
            self.plan = True


@dataclass
class ToolResult:
    ok: bool
    result: Any = None
    error: str = ""
    fence: str | None = None          # wrap result in <data_<fence>> (untrusted text)
    env: str | None = None            # new secrets.env contents for the guest

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": self.ok}
        if self.ok:
            out["result"] = self.result
        else:
            out["error"] = self.error
        if self.fence:
            out["fence"] = self.fence
        if self.env is not None:
            out["env"] = self.env
        return out


class ToolService(Protocol):
    name: str                         # MCP server id in the guest, e.g. "telegram", "mac", "memory"
    timeout: int                      # seconds (harness_mcp.py waits this long)
    parallel: bool | list[str]        # supports_parallel_tool_calls / which tools may run in parallel
    instructions: str

    def tools(self) -> list[dict[str, Any]]:
        """MCP tool descriptors: {name, description, inputSchema}."""
        ...

    async def call(self, action: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult: ...


# The Chrome MCP server on the PC (winctl), and where it saves downloads and other output files. winctl starts it
# with this folder and absolute paths in its answers; the Telegram gate lets a watch that acts send back only files
# Chrome saved here during its run.
BROWSER_SERVER = "chrome"


def browser_download_dir() -> Path:
    return Path.home() / ".dictator-chrome-files"


# PC files a tool may take by path (a Telegram send_file given C:\...\film.mp4): the same folders the agent may
# fetch from (no Windows, Program Files, AppData, .ssh, Dictator's own data...), with no size limit, since the
# file is read on the PC and streamed straight to Telegram. Implemented by dictator.winctl (its FileGate);
# harness.components["pc_files"].

@dataclass(frozen=True)
class PCFile:
    path: Path                         # resolved (links followed)
    size: int
    mentioned: bool                    # the path came up in a tool result lately (winctl's mention memory)


class PCFiles(Protocol):
    def check_send(self, raw: str) -> PCFile:
        """The file at `raw`, or ValueError with a model-readable reason."""
        ...


@dataclass(frozen=True)
class ActingScope:
    """A run of a watch that acts, in progress: all it may touch beyond a message-started session's read tools."""
    chat: str                          # the watched chat, as the user named it
    messages: frozenset[int]           # ids of the new messages this run handles: the only ones it may reply to
    links: tuple[str, ...]             # links posted in them: the only pages it may open in Chrome
    started: float = 0.0               # time.time() when the run began: Chrome's downloads since then are its own


class ActingWatches(Protocol):
    """`harness.components["automation"]`: watches the user set to act on new messages by themselves.

    A watch normally only reads and reports. When the user turns acting on (they approve it once), each run carries
    out their instructions on that run's new messages: the proxy guard lets it open the links posted in them in Chrome
    and click on those pages, and the Telegram gate lets it reply to them with files Chrome downloaded during the run,
    without asking. Everything else in that session stays as strict as in any session that read others' text.
    """

    def acting_watch(self, session_key: str) -> str | None:
        """The watched chat when `session_key` runs an acting watch that isn't paused; otherwise None."""
        ...

    def acting_scope(self, session_key: str) -> ActingScope | None:
        """What the acting watch's run in progress in `session_key` handles; None between runs."""
        ...


# ---------------------------------------------------------------------------
# The agent (Hermes API server inside the container)
# ---------------------------------------------------------------------------

@dataclass
class AgentEvent:
    """One parsed SSE event from Hermes /v1/chat/completions."""
    type: Literal["delta", "tool", "status", "error", "done", "run_id", "session_id"]
    data: dict[str, Any] = field(default_factory=dict)
    text: str = ""


class AgentLink(Protocol):
    async def ready(self) -> bool: ...

    def stream(self, *, session_key: str, session_id: str | None, text: str,
               model: str = "hermes-agent", provider: str | None = None) -> AsyncIterator[AgentEvent]: ...

    async def stop_run(self, run_id: str) -> None: ...


# ---------------------------------------------------------------------------
# Turns (the /v1/message pipeline; used by the UI chat, the bot, the CLI)
# ---------------------------------------------------------------------------

TurnLine = dict[str, Any]   # one NDJSON line: {"delta":..}, {"progress":..}, {"reply":..}, {"error":..}, ...


class TurnService(Protocol):
    def message(self, chat: str, text: str, *, files: list[dict[str, Any]] | None = None,
                audio: bytes | None = None, own: str | None = None, agent: str | None = None,
                plan: bool = False, temporary: bool = False, instant: bool = False) -> AsyncIterator[TurnLine]:
        """`instant`: `text` is the user's own words (the app's chat, their own bot chat), so a whole-message
        instant command ("scroll down", "next tab", "open Notepad") may run without the model."""
        ...

    async def cancel(self, chat: str, agent: str | None = None) -> bool: ...

    async def cancel_session(self, session_key: str) -> bool:
        """Stop the run in progress of any session (a chat's, a task's, an automation's) as Stop does."""
        ...

    async def reset(self, chat: str, agent: str | None = None) -> None: ...

    async def command(self, text: str, chat: str | None = None) -> dict[str, Any]:
        """{handled: True, reply} or {handled: False}."""
        ...

    async def run_detached(self, session_key: str, text: str, *, model: str = "hermes-agent",
                           chat: str | None = None) -> str:
        """Run one agent turn in its own session (background tasks, automations, agents); returns the final text.
        `chat` is the chat whose actions/attribution the turn uses."""
        ...



# ---------------------------------------------------------------------------
# Agent add-ons (skill packs): harness.components["packs"], applied by the native runtime
# ---------------------------------------------------------------------------

class AgentAddons(Protocol):
    def apply(self, hermes_home: Path, python: str | None = None) -> dict[str, Any]:
        """Write the skills and hook scripts that are on into HERMES_HOME; remove the ones turned off."""
        ...

    def hermes_settings(self, hermes_home: Path, python: str | None) -> tuple[list[tuple[str, str]], list[str]]:
        """(config.yaml keys to set, keys to unset) for the add-ons, e.g. the `hooks:` block."""
        ...

# ---------------------------------------------------------------------------
# Guest files (bootstrap.sh, harness_mcp.py, skills...) served by the proxy at /harness/*
# Implemented by dictator.agent/dictator.guest; registered as harness.components["guest_files"].
# ---------------------------------------------------------------------------

class GuestFiles(Protocol):
    def bootstrap_sh(self) -> str:
        """GET /harness/bootstrap.sh (per boot: carries the Hermes API key)."""
        ...

    def maintenance_sh(self) -> str | None:
        """GET /harness/maintenance.sh, or None -> 404."""
        ...

    def file(self, name: str) -> bytes | None:
        """GET /harness/files/<name> (name may contain '/', e.g. 'skills/missions/SKILL.md')."""
        ...

    def on_guest_log(self, line: str) -> None:
        """Each line POSTed to /harness/log (provisioning progress, plugin installs, hermes output)."""
        ...


# ---------------------------------------------------------------------------
# Running work inside the guest: the long-poll job queue (/harness/widgets/next + /result) that
# harness_widgets.py serves. Implemented by dictator.proxy; harness.components["vm_jobs"].
# ---------------------------------------------------------------------------

class VMJobs(Protocol):
    async def run(self, action: str, args: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
        """Queue a job (vm_exec, vm_stats, vm_kill, plugin_setup, secrets, widget handler...) and await its result."""
        ...


# ---------------------------------------------------------------------------
# Host-side model calls (memory embeddings, titles, cleanup, routers, goal judge).
# Implemented by dictator.proxy with the configured provider and key; harness.components["llm"].
# ---------------------------------------------------------------------------

class LLMClient(Protocol):
    async def complete(self, messages: list[dict[str, Any]], *, lane: Literal["fast", "deep", "default"] = "fast",
                       max_tokens: int = 1024, temperature: float | None = None,
                       response_format: dict[str, Any] | None = None) -> str: ...

    async def embed(self, texts: list[str], *, model: str | None = None) -> list[list[float]]:
        """Raises LLMUnavailable when the provider has no embeddings endpoint or it fails."""
        ...


class LLMUnavailable(Exception):
    pass


# ---------------------------------------------------------------------------
# Hooks the turns pipeline (dictator.api.turns) calls if present. Register them on the Harness:
#   harness.components["memory"]        -> MemoryProvider          (dictator.memory)
#   harness.components["uploads"]       -> UploadStore             (dictator.api; proxy serves /harness/uploads/<id>)
#   harness.command_handlers.append(h)  -> CommandHandler          (any area: automation, telegram permissions, ...)
#   harness.components["fast_path"]     -> FastPath                (dictator.telegram)
# ---------------------------------------------------------------------------

class MemoryProvider(Protocol):
    def card(self) -> str:
        """What the agent should know about the user at the start of a new session ('' if nothing)."""
        ...

    async def context(self, chat: str, text: str, *, deadline: float = 1.5) -> str:
        """'Possibly related' lines for this message ('' if none); must return within `deadline` seconds."""
        ...

    async def record_turn(self, chat: str, user_text: str, reply: str) -> None: ...


CommandHandler = Callable[[Any, str, "str | None"], Awaitable["dict[str, Any] | None"]]
"""async (harness, text, chat) -> {"handled": True, "reply": ...} | None (not mine)."""

FastPath = Callable[[Any, str, str], Awaitable["dict[str, Any] | None"]]
"""async (harness, chat, text) -> {"reply": ..., "direct": True} | None (let the agent answer)."""


@dataclass
class Upload:
    id: str              # "up_<16 hex>"
    name: str
    mime: str
    data: bytes
    created: float


class UploadStore(Protocol):
    def add(self, name: str, mime: str, data: bytes) -> Upload: ...

    def get(self, upload_id: str) -> Upload | None: ...


# ---------------------------------------------------------------------------
# Speech to text (dictation and voice notes)
# ---------------------------------------------------------------------------

@dataclass
class Transcript:
    text: str
    language: str = ""
    confidence: float = 0.0


class Transcriber(Protocol):
    name: str

    async def transcribe(self, wav: bytes, languages: list[str] | None = None) -> Transcript: ...


# ---------------------------------------------------------------------------
# Native helper (dictator-native.exe, supervised by dictator.native; docs/NATIVE_HELPER.md)
#   harness.components["native"]  -> NativeHelperLike
# A capability asks `use(<capability>)` each time it chooses between the helper and its Python implementation;
# False means "use the Python code". Calls fail with NativeError; every failure means "fall back for this one".
# ---------------------------------------------------------------------------

NATIVE_CAPABILITIES = ("hook", "audio", "whisper", "paste", "input", "uia")
NativeState = Literal["off", "starting", "ready", "restarting", "failed"]
NativeMode = Literal["auto", "on", "off"]
NATIVE_STATE_EVENT = "native.state"   # local event (on(...)): the helper's state changed, data = NativeHelperStatus
NATIVE_DROPPED_EVENT = "native.dropped"   # local event: events were dropped (queue full), data = {event name: count}


class NativeError(Exception):
    """A helper call that did not succeed. `code` is the helper's error code (bad_request, unknown_method,
    unavailable, timeout, busy, denied, locked, internal) or a local one: not_running (no helper process: the call
    was not sent), lost (the helper exited while the call waited: it may have done it), timeout (no answer in time),
    busy (too many requests queued)."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class NativeHelperStatus:
    state: str = "off"                 # NativeState
    version: str = ""                  # from the helper's hello
    features: tuple[str, ...] = ()     # namespaces this build/device offers (hello.features)
    error: str = ""                    # last problem, for Settings ("" when none)
    restarts: int = 0                  # automatic restarts since the last start()/retry()
    exe: str = ""                      # the executable in use ("" when none was found)


@runtime_checkable
class NativeHelperLike(Protocol):
    def use(self, capability: str, *, wait: float = 0.0) -> bool:
        """Native for this capability now? True only when the user's switches allow it, the helper is ready and its
        hello lists the feature. Starts the helper when it is wanted and not running; `wait` > 0 waits that long
        for a starting helper to become ready."""
        ...

    def mode(self, capability: str) -> str:
        """The user's switch for this capability: auto | on | off ("off" for every capability when the helper is
        turned off as a whole)."""
        ...

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 5.0) -> Any:
        """Send one request and wait for its result (thread-safe). Raises NativeError."""
        ...

    async def acall(self, method: str, params: dict[str, Any] | None = None, timeout: float = 5.0) -> Any:
        """`call` for asyncio code: never blocks the loop."""
        ...

    def on(self, event: str, fn: Callable[[Any], None]) -> Callable[[], None]:
        """Subscribe to a helper event (e.g. "hook.input"), NATIVE_STATE_EVENT or NATIVE_DROPPED_EVENT; returns the
        unsubscribe function. Callbacks run in order on one dispatch thread and must be quick (hop to your own
        thread for real work). Events are delivered in the helper's order, but on that thread: the answer to a
        call() may arrive before the events the helper sent ahead of it. A subscriber that keeps state (pressed
        keys) resyncs on NATIVE_DROPPED_EVENT and when the state event says the helper is ready again."""
        ...

    def on_restart(self, fn: Callable[[], None]) -> Callable[[], None]:
        """Run after an automatic restart (crash or hang), once the new helper said hello and before it is reported
        ready: replay the state this capability had set (hook policy, audio device, loaded model) with call().
        use() is False meanwhile (not ready yet): call() directly. All callbacks together get 10 s; longer counts
        as a hung helper. An exception is journaled and the helper still becomes ready, so a callback that can't
        restore its state falls back to Python by itself. Not called on the first start, after retry() or after
        stop()/start(): those come with NATIVE_STATE_EVENT (state "ready") like any change."""
        ...

    def status(self) -> NativeHelperStatus: ...

    def retry(self) -> None:
        """Start again after `failed` (Settings' Retry): the crash count starts over."""
        ...

    def switches(self) -> dict[str, Any]:
        """The user's switches for Settings: {"enabled": bool, "capabilities": {capability: auto|on|off}}."""
        ...

    def configure(self, *, enabled: bool | None = None, **modes: str) -> None:
        """Change the switches (Settings) and start or stop the helper to match; ValueError for unknown names."""
        ...


# ---------------------------------------------------------------------------
# Out-of-band delivery (background tasks, automations, timers -> a chat)
# ---------------------------------------------------------------------------

@dataclass
class AssistantMessage:
    chat: str
    text: str = ""
    file: dict[str, Any] | None = None    # {name, mime, data(base64), voice?}
    agent: str | None = None
    agent_name: str | None = None


Deliverer = Callable[[AssistantMessage], Awaitable[bool]]
"""Returns True when it delivered (e.g. the bot for chat -268268, the UI chat window for local chats)."""

BOT_CHAT = "-268268"          # remote-control bot chat id (TelegramBotRunner.chat)
BOT_INLINE_CHAT = "-268269"   # bot inline queries
LOCAL_CHAT = "local-1"        # the desktop app's own AI Assistant chat
