"""The local client API (replaces agent.sock; docs/study/03 §1).

HTTP/1.1 + JSON on 127.0.0.1:<random port> (written to endpoint.json). Streaming replies are NDJSON.
Every request needs `Authorization: Bearer <token>`:
  full token  (client-token.bin, DPAPI)  every route - the desktop app's own tools and `agent-harness`
  setup token (setup-token.bin, DPAPI)   only GET /v1/status + /v1/setup* - the `dictator` setup CLI / MCP
  none                                   only GET /v1/status
Both tokens are per Windows user (DPAPI), so other users can't read them. Host/Origin headers are checked
so a web page can't drive the API through the browser.
"""
from __future__ import annotations

import asyncio
import base64
import json
import secrets
from pathlib import Path
from typing import Any

from aiohttp import web

from ..core.harness import Harness
from ..core.jsonstore import atomic_write_bytes, atomic_write_json

PUBLIC = {("GET", "/v1/status")}
SETUP_PREFIX = "/v1/setup"


def _protect(data: bytes) -> bytes:
    import sys

    if sys.platform == "win32":
        import win32crypt  # type: ignore[import-not-found]

        return win32crypt.CryptProtectData(data, "dictator-api", b"dictator-api-token", None, None, 0)
    return data


def _unprotect(blob: bytes) -> bytes:
    import sys

    if sys.platform == "win32":
        import win32crypt  # type: ignore[import-not-found]

        return win32crypt.CryptUnprotectData(blob, b"dictator-api-token", None, None, 0)[1]
    return blob


def load_or_create_token(path: Path) -> str:
    try:
        return _unprotect(path.read_bytes()).decode()
    except (FileNotFoundError, Exception):
        token = secrets.token_urlsafe(32)
        atomic_write_bytes(path, _protect(token.encode()))
        return token


def read_token(path: Path) -> str | None:
    try:
        return _unprotect(path.read_bytes()).decode()
    except Exception:
        return None


class ClientAPI:
    def __init__(self, harness: Harness):
        self.h = harness
        self.full_token = load_or_create_token(harness.paths.client_token)
        self.setup_token = load_or_create_token(harness.paths.setup_token)
        self.port: int | None = None
        self._runner: web.AppRunner | None = None
        self.app = web.Application(middlewares=[self._auth], client_max_size=64 * 1024 * 1024)
        r = self.app.router
        r.add_get("/v1/status", self.status)
        r.add_post("/v1/message", self.message)
        r.add_post("/v1/cancel", self.cancel)
        r.add_post("/v1/reset", self.reset)
        r.add_post("/v1/command", self.command)
        r.add_get("/v1/history", self.history)
        r.add_post("/v1/transcribe", self.transcribe)
        r.add_post("/v1/agent/{action}", self.agent_action)
        r.add_get("/v1/journal", self.journal)
        r.add_get("/v1/setup", self.setup_status)
        r.add_post("/v1/setup/{action}", self.setup_action)

    # ------------------------------------------------------------------ auth
    @web.middleware
    async def _auth(self, request: web.Request, handler):
        host = request.headers.get("Host", "")
        if not host.startswith(("127.0.0.1", "localhost")):
            return web.json_response({"error": "bad host"}, status=403)
        if request.headers.get("Origin"):
            return web.json_response({"error": "browsers may not use this API"}, status=403)
        auth = request.headers.get("Authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        route = (request.method, request.path)
        if token and secrets.compare_digest(token, self.full_token):
            request["scope"] = "full"
        elif token and secrets.compare_digest(token, self.setup_token):
            request["scope"] = "setup"
        else:
            request["scope"] = "none"
        allowed = (route in PUBLIC or request["scope"] == "full"
                   or (request["scope"] == "setup" and request.path.startswith(SETUP_PREFIX)))
        if not allowed:
            return web.json_response({"error": "Dictator answers only its own apps on this API"}, status=403)
        return await handler(request)

    async def start(self) -> int:
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        atomic_write_json(self.h.paths.endpoint, {"port": self.port})
        self.h.log("api", f"client API on 127.0.0.1:{self.port}")
        return self.port

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()
        self.h.paths.endpoint.unlink(missing_ok=True)

    # ------------------------------------------------------------------ helpers
    async def _json(self, request: web.Request) -> dict[str, Any]:
        try:
            data = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise web.HTTPBadRequest(text='{"error":"bad JSON"}', content_type="application/json") from None
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text='{"error":"expected an object"}', content_type="application/json")
        return data

    def _status_json(self) -> dict[str, Any]:
        st = self.h.status
        cfg = self.h.config
        return {"phase": st.phase, "detail": st.detail, "ready": st.phase == "ready", "mode": cfg.runMode,
                "model": cfg.model, "provider": cfg.provider, "providerConfigured": cfg.providerConfigured,
                "internet": cfg.internet, "lockdown": cfg.lockdown, "agentVersion": st.agent_version,
                "telegram": bool(self.h.telegram and self.h.telegram.connected), **st.extra}

    # ------------------------------------------------------------------ routes
    async def status(self, request: web.Request) -> web.Response:
        data = self._status_json()
        if request["scope"] == "none":
            data = {k: data[k] for k in ("phase", "ready")}
        return web.json_response(data)

    async def message(self, request: web.Request) -> web.StreamResponse:
        body = await self._json(request)
        chat = str(body.get("chat", "")).strip()
        if not chat or len(chat) > 32:
            return web.json_response({"error": "bad chat"}, status=400)
        turns = self.h.turns
        if turns is None:
            return web.json_response({"error": "the agent is not set up"}, status=503)
        audio = base64.b64decode(body["audio"]) if body.get("audio") else None
        gen = turns.message(chat, str(body.get("text", "")), files=body.get("files"), audio=audio,
                            own=body.get("own"), agent=body.get("agent"), plan=bool(body.get("plan")),
                            temporary=bool(body.get("temporary")), instant=body.get("instant") is True)
        if not body.get("stream"):
            final: dict[str, Any] = {}
            async for line in gen:
                if any(k in line for k in ("reply", "error", "stopped", "transcript")):
                    final.update(line)
            status = 200 if "reply" in final else (499 if final.get("stopped") else 502)
            return web.json_response(final, status=status)
        resp = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
        await resp.prepare(request)
        try:
            async for line in gen:
                await resp.write((json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8"))
        except (ConnectionResetError, asyncio.CancelledError):
            await turns.cancel(chat, body.get("agent"))
            raise
        await resp.write_eof()
        return resp

    async def cancel(self, request: web.Request) -> web.Response:
        body = await self._json(request)
        stopped = await self.h.turns.cancel(str(body.get("chat", "")), body.get("agent")) if self.h.turns else False
        return web.json_response({"stopped": stopped})

    async def reset(self, request: web.Request) -> web.Response:
        body = await self._json(request)
        if self.h.turns:
            await self.h.turns.reset(str(body.get("chat", "")), body.get("agent"))
        return web.json_response({"ok": True})

    async def command(self, request: web.Request) -> web.Response:
        body = await self._json(request)
        if not self.h.turns:
            return web.json_response({"handled": False})
        return web.json_response(await self.h.turns.command(str(body.get("text", "")), body.get("chat")))

    async def history(self, request: web.Request) -> web.Response:
        hist = self.h.components.get("history")
        chat = request.query.get("chat", "")
        return web.json_response({"messages": hist.messages(chat) if hist and chat else []})

    async def transcribe(self, request: web.Request) -> web.Response:
        body = await self._json(request)
        audio = base64.b64decode(body.get("audio", ""))
        for t in self.h.transcribers:
            try:
                tr = await t.transcribe(audio, body.get("languages"))
                if tr.text.strip():
                    return web.json_response({"text": tr.text, "language": tr.language})
            except Exception as e:  # noqa: BLE001 - try the next engine
                self.h.log("voice", f"{t.name}: {e}")
        return web.json_response({"error": "no speech recognised"}, status=422)

    async def agent_action(self, request: web.Request) -> web.Response:
        runtime = self.h.components.get("runtime")
        action = request.match_info["action"]
        if runtime is None:
            return web.json_response({"error": "no runtime"}, status=503)
        if action == "start":
            ok = await runtime.start()
        elif action == "stop":
            await runtime.stop()
            ok = True
        elif action == "restart":
            ok = await runtime.restart()
        elif action == "reset":
            await runtime.reset()
            ok = True
        else:
            return web.json_response({"error": "unknown action"}, status=404)
        return web.json_response({"ok": ok, **self._status_json()})

    async def journal(self, request: web.Request) -> web.Response:
        n = min(int(request.query.get("lines", "200")), 2000)
        return web.json_response({"lines": self.h.journal.tail(n)})

    async def setup_status(self, request: web.Request) -> web.Response:
        doctor = self.h.components.get("doctor")
        steps = await doctor() if doctor else []
        return web.json_response({"steps": steps, **self._status_json()})

    async def setup_action(self, request: web.Request) -> web.Response:
        actions = self.h.components.get("setup_actions") or {}
        action = request.match_info["action"]
        fn = actions.get(action)
        if fn is None:
            return web.json_response({"error": f"unknown setup step {action}"}, status=404)
        body = await self._json(request) if request.can_read_body else {}
        try:
            return web.json_response(await fn(body))
        except PermissionError as e:
            return web.json_response({"error": str(e)}, status=403)
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)


def install(harness: Harness) -> ClientAPI:
    api = ClientAPI(harness)
    harness.components["api"] = api
    harness.on_startup(lambda: api.start())
    harness.on_shutdown(api.stop)
    return api
