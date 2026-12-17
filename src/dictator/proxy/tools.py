"""Tool calls from the agent (`POST /harness/<service>/<tool>`): Lockdown -> guard -> handler -> fence.

Port of the ToolRouter path in ProxyServer/InjectionGuard (study 02 §1.2, §3.5). Also the session registry the
turns code uses to tell the proxy which agent sessions are running (`ProxySessions`).
"""
# ruff: noqa: BLE001, S110 - a broken store, desk or hook must never take the proxy down
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any

from ..contracts import ToolContext, ToolResult
from . import lockdown
from .guard import HOST_ONLY_PARAMETERS, UNATTRIBUTED, InjectionGuard, origin

MAX_HEAVY_CALLS = 32
SESSION_HEADER = "X-Harness-Session"
CHAT_HEADER = "X-Harness-Chat"
AGENT_HEADER = "X-Harness-Agent"


@dataclass
class RunningSession:
    session_key: str
    chat: str | None = None
    agent: str | None = None
    hermes_session: str | None = None
    started: float = 0.0


class ProxySessions:
    """Which agent sessions are running, so tool calls without headers can be attributed (ActiveCaller upstream).

    The turns code calls `begin()` when it sends a message to Hermes and `end()` when the run finishes.
    """

    def __init__(self, guard: InjectionGuard):
        self.guard = guard
        self._running: dict[str, RunningSession] = {}
        self._by_hermes: dict[str, str] = {}

    def begin(self, session_key: str, *, chat: str | None = None, agent: str | None = None,
              hermes_session: str | None = None, user_text: str | None = None) -> None:
        self._running[session_key] = RunningSession(session_key, chat, agent, hermes_session, time.time())
        if hermes_session:
            self.bind(hermes_session, session_key)
        if user_text is not None and origin(session_key) == "chat":
            self.guard.note_user(session_key, user_text)
        self.guard.note_run_started(session_key)
        self.guard.turn_began(session_key)

    def bind(self, hermes_session: str, session_key: str) -> None:
        """Hermes' own session id (seen in /harness/builtin bodies) -> our session key."""
        self._by_hermes[hermes_session] = session_key
        if len(self._by_hermes) > 2000:
            self._by_hermes.pop(next(iter(self._by_hermes)))

    def end(self, session_key: str) -> str | None:
        self._running.pop(session_key, None)
        return self.guard.turn_ended(session_key)

    def running(self) -> list[str]:
        return list(self._running)

    def get(self, session_key: str) -> RunningSession | None:
        return self._running.get(session_key)

    def resolve(self, session: str | None, chat: str | None = None) -> str:
        if session and session in self._by_hermes:
            session = self._by_hermes[session]
        return self.guard.session_for(session or None, chat or None, self.running(),
                                      deliver=lambda s: (self._running[s].chat if s in self._running else None))


class ToolRouter:
    def __init__(self, harness: Any, guard: InjectionGuard, sessions: ProxySessions,
                 telegram_rule: Any = lambda _t: None, learning: Any = None):
        self.harness = harness
        self.guard = guard
        self.sessions = sessions
        self.telegram_rule = telegram_rule
        self.learning = learning
        self._heavy = 0

    # --- concurrency gate (heavy /harness/* calls) ---
    def enter(self) -> bool:
        if self._heavy >= MAX_HEAVY_CALLS:
            return False
        self._heavy += 1
        return True

    def leave(self) -> None:
        self._heavy = max(0, self._heavy - 1)

    # --- catalog ---
    def catalog(self, name: str) -> dict[str, Any] | None:
        service = self.harness.tool_services.get(name)
        if service is None:
            return None
        tools = list(service.tools())
        if name == "telegram" and self.harness.telegram is not None:
            try:
                offered = self.harness.telegram.available_actions()
                tools = [t for t in tools if t.get("name") in offered]
            except Exception:
                pass
        catalog = {"name": service.name, "timeout": service.timeout, "parallel": service.parallel,
                   "instructions": service.instructions, "tools": tools}
        if self.harness.config.lockdown:
            catalog = lockdown.catalog(name, catalog, self.telegram_rule)
        return catalog

    # --- calls ---
    def context(self, headers: Any, service: str) -> ToolContext:
        session = self.sessions.resolve(headers.get(SESSION_HEADER), headers.get(CHAT_HEADER))
        running = self.sessions.get(session)
        chat = headers.get(CHAT_HEADER) or (running.chat if running else None)
        if chat is None and session != UNATTRIBUTED and origin(session) == "chat":
            chat = session
        exposure = self.guard.exposure(session)
        return ToolContext(chat=chat, session_key=session, agent=headers.get(AGENT_HEADER) or (running.agent if running else None),
                           tainted=self.guard.is_tainted(session), said=exposure.said if exposure else "",
                           source=self.guard.source(session).split(" ")[0], acting=self.guard.is_acting(session),
                           run_started=running.started if running else 0.0)

    async def call(self, service_name: str, tool: str, body: bytes, headers: Any) -> dict[str, Any] | None:
        service = self.harness.tool_services.get(service_name)
        if service is None:
            return None
        started = time.monotonic()
        try:
            args = json.loads(body) if body.strip() else {}
        except ValueError:
            args = {}
        if not isinstance(args, dict):
            args = {}
        for key in HOST_ONLY_PARAMETERS:
            args.pop(key, None)
        ctx = self.context(headers, service_name)
        session = ctx.session_key
        if self.harness.config.lockdown and not lockdown.allows(service_name, tool, self.telegram_rule):
            return {"ok": False, "error": lockdown.refusal(service_name, tool)}
        scoped = self.guard.in_public_scope(session) and self.guard.scoped_call(session, service_name, tool, args)
        if not scoped:
            refusal = await self.guard.check(session, ctx.chat, service_name, tool, args, body)
            if refusal is not None:
                return {"ok": False, "error": refusal}
        if service_name == "telegram":
            args.update(self.guard.telegram_marks(session))
            args["_source"] = self.guard.source(session)
        try:
            result = await asyncio.wait_for(service.call(tool, args, ctx), timeout=max(5, int(service.timeout or 300)))
        except TimeoutError:
            result = ToolResult(ok=False, error=f"{service_name}/{tool} took too long")
        except Exception as e:
            result = ToolResult(ok=False, error=str(e) or e.__class__.__name__)
        if not isinstance(result, ToolResult):
            result = ToolResult(ok=True, result=result)
        reply = result.to_json()
        private, outside = self.guard.effect(service_name, tool)
        if session != UNATTRIBUTED and reply.get("ok"):
            if outside:
                self.guard.note_outside(session, private=private and not scoped,
                                        text=json.dumps(reply.get("result"), ensure_ascii=False, default=str)[:400_000],
                                        because=f"{service_name}/{tool}")
            elif private:
                self.guard.note_private(session, f"{service_name}/{tool}")
        if scoped:
            reply = self.guard.scoped_reply(session, service_name, tool, reply) or {
                "ok": False, "error": "This chat's messages couldn't be read for a public answer."}
        if "fence" not in reply:
            reply = self.guard.fenced(reply, outside)
        if self.learning is not None:
            try:
                self.learning.observe(service_name, tool, time.monotonic() - started, bool(reply.get("ok")))
            except Exception:
                pass
        if service_name != "telegram":
            if reply.get("ok"):
                line = f"{service_name}/{tool} ← ok"
            else:
                line = f"{service_name}/{tool} ← error: {str(reply.get('error') or 'failed').replace(chr(10), ' ')[:160]}"
            self.harness.log("tools", line)
        return reply
