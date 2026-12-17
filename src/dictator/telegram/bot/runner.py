"""TelegramBotRunner: the remote-control bot (port of TelegramBotRunner.swift, study 04 §2, §4-§8, §12-§15).

One asyncio task polls `getUpdates` (exactly one request in flight, ever); the offset is persisted after every
batch. Owner messages become turns on `harness.turns` (chat `contracts.BOT_CHAT`), one at a time in arrival order,
streamed into one Telegram message. Strangers get nothing. Every piece of work captures the generation counter and
the owner; anything stale is dropped.

Public API for the UI (call on the harness loop, e.g. `harness.submit(runner.set_token(t))`):
`status()`, `set_token(token)`, `remove_token()`, `start_pairing() -> "ABCD-EFGH"`, `cancel_pairing()`, `unpair()`,
`enable(bool)`, `retry_now()`, `remove_webhook()`, `security_entries()`.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as _dt
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from ...contracts import BOT_CHAT, BOT_INLINE_CHAT, AssistantMessage
from ...core.jsonstore import JsonStore
from . import bridge, fmt, media, rules
from .api import DEFAULT_BASE, POLL_TIMEOUT, APIError, BotAPI, is_plausible, normalize_token, redact
from .confirm import BotDesk, NoticeDesk
from .fmt import Formatted
from .i18n import translator
from .security_log import FILE_NAME as SECURITY_LOG
from .security_log import SecurityLog
from .stream import TICK, ReplyStream

if TYPE_CHECKING:
    from ...core.harness import Harness

TOKEN_SECRET = "telegram-bot-token"
OWNER_SECRET = "telegram-bot-owner"
SETTINGS_FILE = "telegram-bot.json"
CONFLICT_MEMORY = 3 * 3600.0
ALBUM_GAP = 0.8
ALBUM_POLL = 1
TYPING_INTERVAL = 4.5
REPLY_WAIT = 3600.0


class _Cancelled(Exception):
    """A network call was cancelled by stop/start (not the loop itself)."""


@dataclass
class Request:
    text: str
    own: str | None = None
    incoming: media.Incoming | None = None
    owner: rules.Owner | None = None
    generation: int = 0


@dataclass
class _Album:
    incoming: media.Incoming
    last: float
    owner: rules.Owner
    generation: int


@dataclass
class _Turn:
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    reached_agent: bool = False
    halted: bool = False
    noted: set[str] = field(default_factory=set)


Effect = Callable[[], Awaitable[None]]


def _iso(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts, _dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class TelegramBotRunner:
    def __init__(self, harness: Harness, *, base: str = DEFAULT_BASE, client: httpx.AsyncClient | None = None,
                 now: Callable[[], float] = time.time, settings_path: Path | None = None,
                 host_languages: Callable[[], list[str]] = media.host_languages,
                 poll_timeout: int = POLL_TIMEOUT, album_poll: float = ALBUM_POLL):
        self.harness = harness
        self.base = base
        self._client = client
        self.now = now
        self.poll_timeout = poll_timeout
        self.album_poll = album_poll
        self.host_languages = host_languages
        path = settings_path or harness.paths.state_file(SETTINGS_FILE)
        self.settings = JsonStore(path, dict)
        self.security = SecurityLog(path.with_name(SECURITY_LOG))
        self.tr = translator(self._language)
        self.machine = rules.Machine()
        self.pairing = rules.Pairing()
        self.refusals = rules.Refusals()
        self.ignored = rules.Refusals()
        self.generation = 0
        self.api: BotAPI | None = None
        self.bot: dict[str, Any] | None = None
        self.owner: rules.Owner | None = self._load_owner()
        self.conflict_at: float | None = None
        self.last_polled: float | None = None
        self._conflict_explained = False
        self.webhook: str | None = None
        self.album: _Album | None = None
        self.turn_running = False
        self._turn: _Turn | None = None
        self._queue: asyncio.Queue[Request] | None = None
        self._worker: asyncio.Task | None = None
        self._loop_task: asyncio.Task | None = None
        self._inflight: set[asyncio.Task] = set()
        self._wake: asyncio.Event | None = None
        self._background: set[asyncio.Task] = set()
        self.side_chats: set[str] = set()        # single-use / inline chats with a turn in flight
        self.desk = BotDesk(self)
        self.notice_desk = NoticeDesk(self)
        self.stats = {"polls": 0, "max_parallel_polls": 0}
        self._polls_now = 0

    # ------------------------------------------------------------------ basics
    def _language(self) -> str:
        try:
            lang = self.harness.config.language
        except Exception:  # noqa: BLE001
            lang = ""
        return lang if lang in ("uz", "en", "ru") else "uz"

    def log(self, message: str) -> None:
        self.harness.log("telegram-bot", redact(message))

    def lockdown(self) -> bool:
        try:
            return bool(self.harness.config.lockdown)
        except Exception:  # noqa: BLE001
            return False

    @property
    def approve_all(self) -> bool:
        """The owner answers every approval (PowerShell, apps, browser, scripts…) from the phone."""
        return self.settings.value.get("approveAll") is True

    def set_approve_all(self, on: bool) -> None:
        self.settings.update(lambda d: d.__setitem__("approveAll", bool(on)))
        self.log(f"approvals from the phone: {'all' if on else 'messages only'}")

    @property
    def enabled(self) -> bool:
        return self.settings.value.get("enabled") is True

    @property
    def is_running(self) -> bool:
        return self.machine.is_running

    def token(self) -> str | None:
        try:
            return self.harness.secrets.get(TOKEN_SECRET)
        except Exception as e:  # noqa: BLE001
            self.log(f"the bot token can't be read: {e}")
            return None

    def _load_owner(self) -> rules.Owner | None:
        try:
            raw = self.harness.secrets.get(OWNER_SECRET)
            return rules.Owner.from_json(json.loads(raw)) if raw else None
        except Exception:  # noqa: BLE001
            return None

    def _current(self, owner: rules.Owner | None, generation: int) -> bool:
        return self.is_running and self.generation == generation and owner is not None and self.owner == owner

    def _spawn(self, coro: Awaitable[Any]) -> asyncio.Task:
        task = asyncio.ensure_future(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    async def safe(self, coro: Awaitable[Any] | None) -> Any:
        if coro is None:
            return None
        try:
            return await coro
        except APIError as e:
            self.log(f"a Telegram call failed: {e}")
        return None

    # ------------------------------------------------------------------ public API
    def status(self) -> dict[str, Any]:
        now = self.now()
        code = self.pairing.active(now)
        conflict = self.conflict_at if self.conflict_at and now - self.conflict_at < CONFLICT_MEMORY else None
        return {
            "enabled": self.enabled,
            "hasToken": bool(self.token()),
            "state": self.machine.state,
            "running": self.is_running,
            "bot": (self.bot or {}).get("username"),
            "error": self.machine.last_error,
            "owner": self.owner.title if self.owner else None,
            "pairingCode": code.display if code else None,
            "pairingExpires": code.expires if code else None,
            "pairingBurned": self.owner is None and self.pairing.burned,
            "busy": self.turn_running,
            "inline": bool(self.is_running and self.machine.validated and (self.bot or {}).get(
                "supports_inline_queries")),
            "inlineFeedback": self.settings.value.get("inlineFeedback") is True,
            "approveAll": self.approve_all,
            "conflict": _iso(conflict) if conflict else None,
            "webhook": self.webhook,
        }

    def identity(self) -> dict[str, Any]:
        b = self.bot or {}
        live = self.is_running and self.machine.validated
        return {"username": b.get("username"), "user_id": b.get("id"),
                "inline": bool(live and b.get("supports_inline_queries")),
                "guest": bool(live and b.get("supports_guest_queries")),
                "paired": self.owner is not None, "running": self.is_running}

    async def set_token(self, raw: str) -> str:
        """Store a token; returns "saved" or "unchanged". Raises ValueError with a localized message."""
        token = normalize_token(raw)
        if not is_plausible(token):
            raise ValueError(self.tr("bad_token"))
        changed = token != self.token()
        if changed:
            await self._revoke()
            try:
                self.harness.secrets.delete(OWNER_SECRET)
                self.harness.secrets.set(TOKEN_SECRET, token)
            except Exception as e:  # noqa: BLE001
                raise ValueError(self.tr("token_save_failed", error=redact(str(e)))) from None
            self.owner = None
            self.bot = None
            self.conflict_at = None
            self.webhook = None
            self.settings.update(lambda d: [d.pop(k, None) for k in ("offset", "inlineFeedback")] and None)
            self.log("a new bot token was saved")
        else:
            self.log("the bot token was saved again")
        if self.enabled and (changed or not self.is_running):
            await self._restart()
        return "saved" if changed else "unchanged"

    async def remove_token(self) -> None:
        self._stop_locked()
        await self._revoke()
        self.harness.secrets.delete(TOKEN_SECRET)
        self.harness.secrets.delete(OWNER_SECRET)
        self.owner = None
        self.bot = None
        self.settings.replace({})
        self.log("the bot token was removed")

    async def enable(self, on: bool) -> None:
        self.settings.update(lambda d: d.__setitem__("enabled", bool(on)))
        if on and self.token() and not self.is_running:
            await self._restart()
        elif not on:
            self._stop_locked()
            await self._halt_turn()

    def start_pairing(self) -> str:
        if not self.token():
            raise ValueError(self.tr("need_token"))
        if self.owner is not None:
            raise ValueError(self.tr("already_owner"))
        return self.pairing.begin(self.now()).display

    def cancel_pairing(self) -> None:
        self.pairing.cancel()

    async def unpair(self) -> None:
        await self._revoke()
        try:
            self.harness.secrets.delete(OWNER_SECRET)
        except Exception:  # noqa: BLE001, S110
            pass
        self.log("the bot was unpaired")

    def retry_now(self) -> None:
        if self.machine.state == "backoff":
            self.machine.until = 0
            if self._wake:
                self._wake.set()

    async def remove_webhook(self) -> None:
        """The owner agreed in the app: delete the webhook that blocks polling, then poll again."""
        if self.api is None:
            return
        await self.api.delete_webhook(drop_pending=False)
        self.webhook = None
        self.log("the webhook was removed at the owner's request; polling resumes")
        self.retry_now()

    def security_entries(self, n: int = 200) -> list[dict[str, Any]]:
        return self.security.tail(n)

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        """Harness startup: run if switched on with a token; register the approval desks if paired."""
        if self.owner is not None:
            self._add_desks()
        if self.enabled and self.token():
            await self._restart()

    async def shutdown(self) -> None:
        self._stop_locked()
        await self._halt_turn()
        for task in [self._loop_task, self._worker, *self._background]:
            if task and not task.done():
                task.cancel()
        for task in [self._loop_task, self._worker]:
            if task:
                try:
                    await task
                except BaseException:  # noqa: BLE001, S110
                    pass
        self._loop_task = self._worker = None
        if self.api is not None:
            await self.api.aclose()

    async def _restart(self) -> None:
        token = self.token()
        if not token:
            return
        if self.api is None or self.api.token != token:
            old = self.api
            self.api = BotAPI(token, base=self.base, client=self._client)
            if old is not None and old is not self.api:
                self._spawn(old.aclose())
        self.generation += 1
        self.album = None
        self.machine.handle("stop")
        self.machine.handle("start")
        self._cancel_inflight()
        self._ensure_loop()
        self._ensure_worker()

    def _stop_locked(self) -> None:
        self.generation += 1
        self.album = None
        self.machine.handle("stop")
        self._cancel_inflight()

    def _cancel_inflight(self) -> None:
        for task in list(self._inflight):
            task.cancel()
        if self._wake:
            self._wake.set()

    def _ensure_loop(self) -> None:
        if self._wake is None:
            self._wake = asyncio.Event()
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.ensure_future(self._poll_loop())

    def _ensure_worker(self) -> None:
        if self._queue is None:
            self._queue = asyncio.Queue()
        if self._worker is None or self._worker.done():
            self._worker = asyncio.ensure_future(self._turn_worker())

    async def _net(self, coro: Awaitable[Any]) -> Any:
        task = asyncio.ensure_future(coro)
        self._inflight.add(task)
        try:
            await asyncio.wait({task})
        finally:
            self._inflight.discard(task)
            if not task.done():
                task.cancel()
        if task.cancelled():
            raise _Cancelled()
        return task.result()

    # ------------------------------------------------------------------ poll loop
    async def _poll_loop(self) -> None:
        while True:
            generation = self.generation
            state = self.machine.state
            api = self.api
            if state in ("off", "failed") or api is None:
                return
            if state == "backoff":
                wait = self.machine.until - self.now()
                if wait > 0:
                    assert self._wake is not None
                    self._wake.clear()
                    try:
                        await asyncio.wait_for(self._wake.wait(), wait)
                    except TimeoutError:
                        pass
                if generation != self.generation:
                    continue
                if self.machine.state == "backoff" and self.now() >= self.machine.until:
                    self.machine.handle("elapsed")
                continue
            if state == "validating":
                try:
                    me = await self._net(api.get_me())
                except _Cancelled:
                    continue
                except APIError as e:
                    if generation == self.generation:
                        self._report(e, "getMe")
                    continue
                if generation != self.generation:
                    continue
                self.bot = me
                self.machine.handle("validated")
                self.log(f"the bot @{me.get('username')} is connected")
                self._spawn(self._after_validated(api))
                continue
            # polling
            offset = self.settings.value.get("offset")
            timeout = self.album_poll if self.album is not None else self.poll_timeout
            self._polls_now += 1
            self.stats["polls"] += 1
            self.stats["max_parallel_polls"] = max(self.stats["max_parallel_polls"], self._polls_now)
            try:
                updates = await self._net(api.get_updates(offset if isinstance(offset, int) else None,
                                                          int(max(1, timeout))))
            except _Cancelled:
                continue
            except APIError as e:
                if generation == self.generation:
                    self._report(e, "getUpdates")
                continue
            finally:
                self._polls_now -= 1
            if generation != self.generation:
                continue
            self.machine.handle("polled")
            self._conflict_explained = False
            self.last_polled = self.now()
            ids = [u["update_id"] for u in updates if isinstance(u.get("update_id"), int)]
            if ids and max(ids) >= (offset if isinstance(offset, int) else 0):
                new = max(ids) + 1
                self.settings.update(lambda d, new=new: d.__setitem__("offset", new))
            effects: list[Effect] = []
            for update in updates:
                effects += self._effects(update)
            if self.album is not None and self.now() - self.album.last >= ALBUM_GAP:
                effects.append(self._flush_album_effect())
            for effect in effects:
                try:
                    await effect()
                except APIError as e:
                    self.log(f"couldn't answer in Telegram: {e}")
                except Exception as e:  # one broken update must not stop the bot  # noqa: BLE001
                    self.log(f"an update failed: {e!r}")

    def _report(self, error: APIError, call: str) -> None:
        if error.kind == "conflict":
            self.conflict_at = self.now()
            if not self._conflict_explained:
                self._conflict_explained = True
                self._spawn(self._explain_conflict())
        if error.transient:
            self.machine.handle("transient", self.now(), error=error)
        else:
            self.machine.handle("rejected", self.now(), reason=str(error))
        self.log(f"{call} failed (attempt {self.machine.attempt}): {error}")

    async def _explain_conflict(self) -> None:
        if self.api is None:
            return
        try:
            info = await self.api.get_webhook_info()
        except APIError as e:
            self.log(f"couldn't check the webhook: {e}")
            return
        self.webhook = info.host
        if info.host:
            self.log(f"a webhook is set to {info.host}, so polling gets no updates; remove it in Settings to use the "
                     f"bot here")
        else:
            self.log("another program is reading this bot with getUpdates; stop it or use a different bot")

    async def _after_validated(self, api: BotAPI) -> None:
        await self._register_commands(api)
        try:
            info = await api.get_webhook_info()
            self.webhook = info.host
            self.log(info.summary())
        except APIError as e:
            self.log(f"couldn't read the webhook info: {e}")

    async def _register_commands(self, api: BotAPI) -> None:
        from .i18n import all_languages

        scope = {"type": "all_group_chats"}
        for language in (None, "uz", "ru"):
            commands = []
            for kind in rules.GROUP_KINDS:
                texts = all_languages(f"cmd_{kind}")
                commands.append({"command": kind, "description": texts.get(language or "en", texts["en"]),
                                 "is_ephemeral": True})
            try:
                await api.set_my_commands(commands, scope, language)
            except APIError as e:
                self.log(f"couldn't register the group commands: {e}")
                return

    # ------------------------------------------------------------------ effects
    def _effects(self, update: dict[str, Any]) -> list[Effect]:
        now = self.now()
        if isinstance(update.get("callback_query"), dict):
            return self._callback_effects(update["callback_query"], now)
        if isinstance(update.get("inline_query"), dict):
            return self._inline_effects(update["inline_query"], now)
        if isinstance(update.get("chosen_inline_result"), dict):
            return self._chosen_effects(update["chosen_inline_result"], now)
        if "guest_message" in update:
            self._ignore("a guest message (guest mode isn't supported on Windows yet)", now)
            return []
        inbound = rules.classify(update, self.owner, now)
        message = update.get("message")
        kind = inbound.kind
        out: list[Effect] = []
        owner, generation = self.owner, self.generation
        if kind == "ignore":
            self._ignore(inbound.reason, now)
            return []
        if kind == "stranger":
            self._stranger(message, inbound.user_id, now,
                           "Message from someone else" if inbound.chat == inbound.user_id
                           else "Group command from someone else")
            return []
        if kind == "pair":
            return [lambda: self._pair(inbound, message, now)]
        # owner from here: any non-album owner message ends an open album first (keeps its place)
        if kind == "ownerMedia" and inbound.incoming is not None and inbound.incoming.album:
            inc = inbound.incoming
            if self.album is not None and self.album.incoming.album == inc.album:
                self.album.incoming.merge(inc)
                self.album.last = now
                return []
            if self.album is not None:
                out.append(self._flush_album_effect())
            self.album = _Album(inc, now, owner, generation)  # type: ignore[arg-type]
            return out
        if self.album is not None:
            out.append(self._flush_album_effect())
        if kind == "owner":
            out.append(lambda: self._enqueue(Request(inbound.text, owner=owner, generation=generation)))
        elif kind == "ownerMedia":
            inc = inbound.incoming
            out.append(lambda: self._enqueue(Request("", own=inc.caption or None, incoming=inc, owner=owner,
                                                     generation=generation)))
        elif kind == "ownerStop":
            out.append(self.stop_turn)
        elif kind == "ownerHello":
            out.append(lambda: self.send_owner(self.tr("hello")))
        elif kind == "ownerNotice":
            out.append(lambda: self.send_owner(self.tr(inbound.reason)))
        elif kind == "ownerCommand" and inbound.command is not None:
            out.append(lambda: self._group_command(inbound.command, owner, generation))  # type: ignore[arg-type]
        return out

    def _ignore(self, reason: str, now: float) -> None:
        if self.ignored.should_log(reason, now):
            self.log(f"ignored an update ({reason}); more like it in the next 10 minutes isn't logged")

    def _stranger(self, message: Any, user_id: int, now: float, kind: str) -> None:
        if self.refusals.should_log(user_id, now):
            self.log(f"ignored a message from Telegram user {user_id} without answering; more from them in the next "
                     f"10 minutes isn't logged")
        self.security.record(message, user_id, kind, now)

    def _flush_album_effect(self) -> Effect:
        album = self.album
        self.album = None

        async def run() -> None:
            if album is not None:
                await self._enqueue(Request("", own=album.incoming.caption or None, incoming=album.incoming,
                                            owner=album.owner, generation=album.generation))
        return run

    async def _pair(self, inbound: rules.Inbound, message: Any, now: float) -> None:
        user = inbound.user
        assert user is not None
        outcome = self.pairing.attempt(inbound.text, user.id, now)
        if outcome == "paired":
            owner = rules.Owner(user.id, inbound.chat, user.display_name, user.username, _iso(now))
            try:
                self.harness.secrets.set(OWNER_SECRET, json.dumps(owner.json()))
            except Exception as e:  # noqa: BLE001
                self.log(f"pairing worked but the owner couldn't be saved: {e}")
                return
            self.owner = owner
            self._add_desks()
            self.log(f"paired with Telegram user {user.id}")
            await self.send_owner(self.tr("paired"))
            return
        if outcome == "wrong":
            self.security.record(message, user.id, "Pairing attempt with a wrong code", now)
            self.log(f"a pairing attempt from Telegram user {user.id} had a wrong code")
            return
        self.security.record(message, user.id, "Pairing attempt while pairing is closed", now)
        if self.refusals.should_log(user.id, now):
            self.log(f"ignored a message from Telegram user {user.id} without answering ({outcome}); more from them "
                     f"in the next 10 minutes isn't logged")

    def _add_desks(self) -> None:
        center = self.harness.approvals
        for desk in (self.desk, self.notice_desk):
            if desk not in center.desks:
                center.add_desk(desk)

    def _remove_desks(self) -> None:
        for desk in (self.desk, self.notice_desk):
            self.harness.approvals.remove_desk(desk)

    async def _revoke(self) -> None:
        """Owner nil; album/questions cleared; pairing cancelled; running turn stopped once."""
        self.owner = None
        self.album = None
        self.pairing.cancel()
        self.generation += 1
        self._remove_desks()
        if self._queue is not None:
            while not self._queue.empty():
                self._queue.get_nowait()
        await self._halt_turn()
        await self.desk.revoke()

    # ------------------------------------------------------------------ callbacks / inline
    def _callback_effects(self, callback: dict[str, Any], now: float) -> list[Effect]:
        sender = rules.User.from_json(callback.get("from"))
        if sender is None or self.owner is None or sender.id != self.owner.user_id:
            uid = sender.id if sender else 0
            if self.refusals.should_log(("cb", uid), now):
                self.log(f"ignored a button press from Telegram user {uid}")
            self.security.record({"from": callback.get("from")}, uid, "Button press from someone else", now)
            return []

        async def run() -> None:
            if not await self.desk.handle_callback(callback) and not await self._group_callback(callback):
                await self.safe(self.api.answer_callback(callback.get("id"), self.tr("not_waiting"))
                                if self.api else None)
        return [run]

    def _inline_effects(self, query: dict[str, Any], now: float) -> list[Effect]:
        sender = rules.User.from_json(query.get("from"))
        if sender is None or self.owner is None or sender.id != self.owner.user_id:
            uid = sender.id if sender else 0
            if self.refusals.should_log(("inline", uid), now):
                self.log(f"ignored an inline request from Telegram user {uid}")
            self.security.record({"from": query.get("from"), "text": query.get("query")}, uid,
                                 "Inline request from someone else", now)
            return []
        from . import extras

        return [lambda: extras.answer_inline(self, query, now)]

    def _chosen_effects(self, chosen: dict[str, Any], now: float) -> list[Effect]:
        sender = rules.User.from_json(chosen.get("from"))
        if sender is None or self.owner is None or sender.id != self.owner.user_id:
            return []
        if self.settings.value.get("inlineFeedback") is not True:
            self.settings.update(lambda d: d.__setitem__("inlineFeedback", True))
        from . import extras

        owner, generation = self.owner, self.generation
        return [lambda: self._background_effect(extras.run_chosen(self, chosen, now, owner, generation))]

    async def _background_effect(self, coro: Awaitable[Any]) -> None:
        """Long work (a whole agent turn) must not hold up the poll loop."""
        self._spawn(coro)

    async def _group_command(self, command: rules.GroupCommand, owner: rules.Owner, generation: int) -> None:
        from . import extras

        await extras.run_group_command(self, command, owner, generation)

    async def _group_callback(self, callback: dict[str, Any]) -> bool:
        from . import extras

        return await extras.group_callback(self, callback)

    # ------------------------------------------------------------------ sending
    async def send_owner(self, text: str, formatted: Formatted | None = None) -> bool:
        if self.api is None or self.owner is None or not self.is_running:
            return False
        content = formatted or Formatted(text)
        ok = True
        for part in content.split():
            ok = await self._send_retrying(self.owner.chat_id, part) and ok
        return ok

    async def _send_retrying(self, chat: int, part: Formatted) -> bool:
        assert self.api is not None
        for attempt in range(3):
            try:
                await self.api.send_message(chat, part)
                return True
            except APIError as e:
                if e.retry_after is not None and attempt < 2:
                    await asyncio.sleep(min(e.retry_after, 30))
                    continue
                self.log(f"couldn't send a message: {e}")
                return False
        return False

    async def note_confirmation(self, title: str) -> None:
        turn = self._turn
        if turn is None or not self.turn_running or title in turn.noted:
            return
        turn.noted.add(title)
        await self.send_owner(self.tr("confirm_elsewhere", title=title[:200]))

    # ------------------------------------------------------------------ delivery (deliverer)
    @staticmethod
    def is_bot_chat(chat: str) -> bool:
        return chat in (BOT_CHAT, BOT_INLINE_CHAT) or (
            len(chat) == 18 and chat.startswith("-26827") and chat[1:].isdigit())

    async def deliver(self, message: AssistantMessage) -> bool:
        if not self.is_bot_chat(message.chat):
            return False
        if not self.is_running or self.owner is None or self.api is None:
            self.log("a message for the bot chat was dropped: the bot is off or not paired")
            return False
        params: dict[str, Any] = {"text": message.text}
        if message.file:
            params["file"] = message.file
        await self.deliver_params(params)
        return True

    async def deliver_params(self, params: dict[str, Any]) -> None:
        owner = self.owner
        if owner is None or self.api is None:
            return
        steps = media.plan(params, owner.chat_id, widget_text=lambda t: self.tr(
            "widget", title=t or self.tr("widget_default")))
        if not steps and params.get("file"):
            self.log("a file for the bot chat couldn't be decoded")
        for step in steps:
            if isinstance(step, str):
                for part in fmt.render(step).split():
                    await self._send_retrying(owner.chat_id, part)
            else:
                await self._upload(step)

    async def _upload(self, upload: media.Upload) -> None:
        assert self.api is not None
        attempt = 0
        while True:
            try:
                await self.api.upload(upload.method, upload.fields, upload.file_field, upload.name, upload.mime,
                                      upload.data)
                return
            except APIError as e:
                if e.retry_after is not None and attempt < 2:
                    attempt += 1
                    await asyncio.sleep(min(e.retry_after, 30))
                    continue
                if e.kind == "refused" and upload.method != "sendDocument":
                    self.log(f"{upload.method} was refused ({e}); sending it as a file")
                    upload = media.as_document(upload)
                    continue
                self.log(f"couldn't send a file to the bot chat: {e}")
                return

    # ------------------------------------------------------------------ turns
    async def _enqueue(self, request: Request) -> None:
        self._ensure_worker()
        assert self._queue is not None
        await self._queue.put(request)

    async def _turn_worker(self) -> None:
        assert self._queue is not None
        while True:
            request = await self._queue.get()
            try:
                await self.run_turn(request)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.log(f"a bot turn failed: {e!r}")
            finally:
                self.turn_running = False
                self._turn = None

    async def stop_turn(self) -> None:
        if self._queue is not None:
            while not self._queue.empty():
                self._queue.get_nowait()
        turn = self._turn
        if turn is not None:
            turn.stop.set()
        turns = self.harness.turns
        if turns is not None:
            try:
                for chat in [BOT_CHAT, BOT_INLINE_CHAT, *sorted(self.side_chats - {BOT_INLINE_CHAT})]:
                    await turns.cancel(chat)
            except Exception as e:  # noqa: BLE001
                self.log(f"couldn't stop the turn: {e}")

    async def _halt_turn(self) -> None:
        """Switch off / unpair / new token: stop a running turn exactly once."""
        turn = self._turn
        if turn is not None and not turn.halted:
            turn.halted = True
            await self.stop_turn()

    async def run_turn(self, request: Request) -> None:
        owner, generation = request.owner, request.generation
        if not self._current(owner, generation):
            return
        assert owner is not None and self.api is not None
        api = self.api
        turns = self.harness.turns
        if turns is None:
            await self.send_owner(self.tr("unavailable"))
            return
        if request.incoming is None and request.text.startswith("/") and await self._command(request.text):
            return
        turn = _Turn()
        self._turn = turn
        self.turn_running = True
        self._notify()
        allowed = lambda: self._current(owner, generation)

        async def typing() -> None:
            while allowed():
                try:
                    await api.send_chat_action(owner.chat_id, "typing")
                except APIError:
                    pass
                await asyncio.sleep(TYPING_INTERVAL)

        typing_task = asyncio.ensure_future(typing())
        try:
            text, own, files, audio = request.text, request.own, None, None
            if request.incoming is not None:
                prepared = await self._prepare(request.incoming)
                if prepared is None or not allowed():
                    return
                text, own, files, audio = prepared
            if turn.stop.is_set() or not allowed():
                return
            stream = ReplyStream(api, owner.chat_id, log=self.log, thinking=True, rich=True, allowed=allowed,
                                 texts={k: self.tr(k) for k in ("thinking", "thinking_draft", "no_reply")})
            lines: list[dict[str, Any]] = []

            async def consume() -> None:
                turn.reached_agent = True
                kwargs: dict[str, Any] = {}
                if files:
                    kwargs["files"] = files
                if audio is not None:
                    kwargs["audio"] = audio
                if own:
                    kwargs["own"] = own
                # the owner's own words (typed or spoken) in their bot chat: instant commands may run
                async for line in turns.message(BOT_CHAT, text, instant=True, **kwargs):
                    if not isinstance(line, dict):
                        continue
                    lines.append(line)
                    if isinstance(line.get("delta"), str):
                        await stream.append(line["delta"])
                    elif "progress" in line:
                        step, _tool = bridge.activity(line["progress"])
                        if step:
                            await stream.note(step)

            async def tick() -> None:
                while True:
                    await asyncio.sleep(TICK)
                    await stream.pump()
                    if not allowed():
                        await self._halt_turn()

            tick_task = asyncio.ensure_future(tick())
            consumer = asyncio.ensure_future(consume())
            stopper = asyncio.ensure_future(turn.stop.wait())
            late = False
            try:
                done, _ = await asyncio.wait({consumer, stopper}, timeout=REPLY_WAIT,
                                             return_when=asyncio.FIRST_COMPLETED)
                if consumer not in done and stopper in done:
                    # /stop: give the agent a moment to answer "stopped", then stop listening
                    try:
                        await asyncio.wait_for(asyncio.shield(consumer), 5)
                    except (TimeoutError, Exception):  # noqa: BLE001, S110
                        pass
                    if not consumer.done():
                        consumer.cancel()
                        lines.append({"stopped": True})
                elif not done:
                    late = True
                    consumer.cancel()
            finally:
                stopper.cancel()
                tick_task.cancel()
            error: str | None = None
            if consumer.done() and not consumer.cancelled() and consumer.exception() is not None:
                error = redact(str(consumer.exception()))
            if not allowed():
                stream.drop()
                return
            result = bridge.outcome(lines)
            if late or (result.kind == "late" and error is None):
                await stream.stop(self.tr("late"))
            elif error is not None and result.kind != "reply":
                await stream.stop("⚠️ " + error)
            elif result.kind == "reply":
                await stream.finish(result.text)
            elif result.kind == "stopped":
                await stream.stop(self.tr("stopped"))
            else:
                msg = redact(result.text)
                if msg == "Stopped.":
                    await stream.stop(self.tr("stopped"))
                else:
                    await stream.stop(msg if msg.startswith("⏳") else "⚠️ " + msg)
        finally:
            typing_task.cancel()
            self.turn_running = False
            self._turn = None
            self._notify()

    async def _command(self, text: str) -> bool:
        """/new and /reset start a fresh conversation; other slash commands go to the chat commands first."""
        turns = self.harness.turns
        assert turns is not None
        name = (rules.command(text) or ("", ""))[0]
        try:
            if name in ("/new", "/reset"):
                await turns.reset(BOT_CHAT)
                await self.send_owner(self.tr("reset_done"))
                return True
            result = await turns.command(text, chat=BOT_CHAT)
        except Exception as e:  # noqa: BLE001 - a broken command must not kill the turn worker
            await self.send_owner("⚠️ " + redact(str(e)))
            return True
        if isinstance(result, dict) and result.get("handled"):
            reply = str(result.get("reply") or "").strip()
            if reply:
                await self.send_owner("", fmt.render(reply))
            return True
        return False

    def _notify(self) -> None:
        try:
            self.harness.set_status(telegramBot=self.status())
        except Exception:  # noqa: BLE001, S110
            pass

    async def _prepare(self, inc: media.Incoming) -> tuple[str, str | None, list[dict[str, Any]] | None,
                                                          bytes | None] | None:
        """Download what the owner sent; returns (text, own, files, audio) or None when nothing arrived."""
        assert self.api is not None
        api = self.api
        problems: list[str] = []
        skipped: list[str] = []
        files: list[dict[str, Any]] = []
        audio: bytes | None = None
        room = media.MESSAGE_BYTES
        count = 0
        wanted = list(inc.files)
        if inc.voice is not None:
            wanted.insert(0, inc.voice)
        for att in wanted:
            is_voice = att is inc.voice
            display = self.tr("voice_name") if is_voice else att.name
            if not is_voice and count >= media.MESSAGE_FILES:
                problems.append(self.tr("too_many", name=display))
                skipped.append(att.name)
                continue
            limit = min(media.DOWNLOAD_LIMIT, room)
            data, problem = await self._fetch(api, att, limit, room, display)
            if problem:
                problems.append(problem)
                skipped.append(display if is_voice else att.name)
                continue
            assert data is not None
            room -= len(data)
            if is_voice:
                audio = data
            else:
                count += 1
                files.append({"name": att.name, "mime_type": att.mime_type,
                              "data": base64.b64encode(data).decode("ascii")})
        if problems:
            await self.send_owner("⚠️ " + "\n".join(problems))
        if wanted and not files and audio is None:
            return None
        text = "\n\n".join(p for p in [inc.caption, *inc.notes] if p)
        if skipped:
            names = ", ".join(f"“{n}”" for n in skipped)
            text = "\n\n".join(p for p in (text, (f"[These attachments couldn't be downloaded from Telegram and are "
                                                 f"missing: {names}. The user was told.]")) if p)
        if audio is not None and self.harness.transcribers:
            languages = media.candidates(inc.languages, self.host_languages())
            try:
                heard = await self.harness.transcribers[0].transcribe(audio, languages or None)
                if heard.text.strip():
                    text = "\n\n".join(p for p in (heard.text.strip(), text) if p)
                    audio = None
            except Exception as e:  # noqa: BLE001
                self.log(f"the voice message couldn't be transcribed here; the agent gets the audio: {e}")
        return text, inc.caption or None, files or None, audio

    async def _fetch(self, api: BotAPI, att: media.Attachment, limit: int, room: int,
                     display: str) -> tuple[bytes | None, str | None]:
        def over(size: int | None) -> str:
            if limit < media.DOWNLOAD_LIMIT and (size is None or size <= media.DOWNLOAD_LIMIT):
                return self.tr("room", name=display)
            sz = self.tr("size_is", mb=media.megabytes(size)) if size else ""
            return self.tr("too_big", name=display, size=sz)

        if att.size is not None and att.size > limit:
            return None, over(att.size)
        try:
            path, size = await api.get_file(att.file_id)
            if size is not None and size > limit:
                return None, over(size)
            return await api.download(path, limit), None
        except APIError as e:
            if e.kind == "too_big":
                return None, over(att.size)
            return None, self.tr("download_failed", name=display, error=str(e))
