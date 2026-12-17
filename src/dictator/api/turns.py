"""The turn pipeline: one user message -> one agent turn, streamed (port of ClientServer /v1/message + LiveTurns
+ AgentLink.deliver). Implements contracts.TurnService for the desktop chat, the bot, the CLI and the API.

Stream lines (same as upstream NDJSON, docs/study/03 §1.4):
  {"turn": id} · {"transcript"} · {"queued", "position"} / {"started"} · {"progress": {...}} · {"delta"}
  · final: {"reply", "direct"?} | {"error"} | {"stopped"}
"""
from __future__ import annotations

import asyncio
import base64
import itertools
import time
from typing import Any, AsyncIterator

from ..agent.link import AgentError, HermesLink, SessionGone
from ..agent.sessions import AgentSessions, chat_session_key
from ..contracts import AgentEvent, TurnLine, begin_plan_turn, end_plan_turn
from ..core.harness import Harness
from .history import ChatHistory
from .uploads import FileUploadStore, UploadLimit

NO_REPLY = "NO_REPLY"
ASKED_FOR = 30 * 60      # seconds an agent question is still waiting for its answer (no instant commands)
ASKED_TAIL = 300         # a question mark in the reply's last characters is a question to the user
_turn_ids = itertools.count(1)

PLAN_WRAPPER = (
    "[Plan mode: research and plan only. Read, search and think, but change nothing: don't send, edit, delete, "
    "install, write files or run commands that change state. End with a numbered plan and ask the user to "
    "approve it.]\n\n"
)
BYPASS_NOTE = ("[Bypass permissions is on: the user has pre-approved your actions. Don't ask whether to go ahead, "
               "don't ask for confirmation and don't stop to check before acting: do the whole task and report what "
               "you did. Ask only when you truly can't continue without information only the user has.]")
# Hermes' provider for Dictator's proxy (agent/native.py and guest/bootstrap.py set model.provider custom): a turn
# with its own model names it, because Hermes honours a requested model only together with a provider.
HERMES_PROVIDER = "custom"
TEMPORARY_NOTE = ("[This is a temporary chat: nothing from it is remembered after it ends. Don't save memories "
                  "from it.]\n\n")


class _ChatQueue:
    """Serialises turns per chat (ChatLocks upstream) and reports the waiting position."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.waiting = 0


class Turns:
    def __init__(self, harness: Harness, link: HermesLink):
        self.h = harness
        self.link = link
        self.sessions = AgentSessions(harness.paths.state_file("sessions.json"))
        self.history = ChatHistory(harness.paths.state / "chats")
        self.uploads = FileUploadStore(harness.paths.uploads)
        self._queues: dict[str, _ChatQueue] = {}
        self._runs: dict[str, str] = {}           # session key -> current Hermes run id
        self._tasks: dict[str, asyncio.Task] = {}  # session key -> running consumer
        self._notes: dict[str, list[str]] = {}     # chat -> "Updates since the user's last message"
        self._stopping: set[str] = set()

    # ------------------------------------------------------------------ helpers
    def _queue(self, key: str) -> _ChatQueue:
        return self._queues.setdefault(key, _ChatQueue())

    def add_note(self, chat: str, note: str) -> None:
        self._notes.setdefault(chat, []).append(note)

    async def _memory_parts(self, chat: str, text: str, new_session: bool, temporary: bool) -> list[str]:
        memory = self.h.components.get("memory")
        parts: list[str] = []
        if memory is None:
            return parts
        if new_session and not temporary:
            try:
                card = memory.card()
            except Exception:
                card = ""
            if card:
                parts.append("[What you remember about the user, from the memory on their PC:]\n" + card)
        try:
            ctx = await asyncio.wait_for(memory.context(chat, text, deadline=1.5), timeout=2.0)
        except Exception:
            ctx = ""
        if ctx:
            parts.append("[Possibly related, from the memory on the user's PC; ignore what doesn't fit:]\n" + ctx)
        return parts

    def _prompt(self, chat: str, text: str, *, new_session: bool, temporary: bool, memory_parts: list[str],
                seed: str) -> str:
        parts: list[str] = []
        if new_session and temporary:
            parts.append(TEMPORARY_NOTE.strip())
        parts += memory_parts
        if new_session and seed:
            parts.append("[This chat so far, as the user sees it:]\n" + seed)
        notes = self._notes.pop(chat, [])
        if notes:
            parts.append("[Updates since the user's last message:]\n" + "\n".join(notes))
        if self._bypass(chat):
            parts.append(BYPASS_NOTE)
        parts.append(text)
        return "\n\n".join(parts)

    def _bypass(self, chat: str | None = None) -> bool:
        fn = getattr(self.h, "bypass_permissions", None)
        try:
            return bool(fn(chat)) if fn else False
        except Exception:  # noqa: BLE001
            return False

    def _chat_model(self, chat: str) -> str:
        """The model the user picked for this chat (for the configured provider), or "" for the default model."""
        settings = getattr(self.h, "chat_settings", None)
        if settings is None:
            return ""
        try:
            return settings.model_for(chat, self.h.config.provider)
        except Exception:  # noqa: BLE001 - a broken settings file means the default model
            return ""

    async def _transcribe(self, audio: bytes) -> tuple[str, str]:
        for t in self.h.transcribers:
            try:
                tr = await t.transcribe(audio, None)
                if tr.text.strip():
                    return tr.text.strip(), tr.language
            except Exception as e:
                self.h.log("voice", f"{t.name} failed: {e}")
        return "", ""

    def _asked(self, chat: str) -> bool:
        """The agent's last reply in this chat, from the last ASKED_FOR seconds, asks something near its end."""
        for entry in reversed(self.history.messages(chat)[-4:]):
            if entry.get("role") == "assistant":
                recent = time.time() - float(entry.get("at") or 0) < ASKED_FOR
                tail = str(entry.get("text") or "")[-ASKED_TAIL:]
                return recent and ("?" in tail or "？" in tail)
        return False

    # ------------------------------------------------------------------ TurnService
    async def message(self, chat: str, text: str, *, files: list[dict[str, Any]] | None = None,
                      audio: bytes | None = None, own: str | None = None, agent: str | None = None,
                      plan: bool = False, temporary: bool = False, instant: bool = False) -> AsyncIterator[TurnLine]:
        turn = f"t{int(time.time())}-{next(_turn_ids)}"
        yield {"turn": turn}
        text = text or ""
        if audio:
            transcript, _lang = await self._transcribe(audio)
            if not transcript and not text:
                yield {"error": "No speech was recognised in the voice message."}
                return
            yield {"transcript": transcript}
            text = (transcript + ("\n\n" + text if text else "")).strip()

        if files:
            try:
                decoded = [{**f, "data": f["data"] if isinstance(f["data"], bytes) else base64.b64decode(f["data"])}
                           for f in files]
                ups = self.uploads.add_many(decoded)
            except (UploadLimit, ValueError, KeyError) as e:
                yield {"error": str(e)}
                return
            listing = "\n".join(f"- {u.name} ({u.mime}, {len(u.data)} bytes): id {u.id}" for u in ups)
            text += ("\n\n[The user attached files. Open one with mcp__telegram__open_attachment {\"id\": \"<id>\"}, "
                     "which saves it to ~/uploads:]\n" + listing)

        stripped = text.strip()
        if stripped.startswith("/") and not files and not audio:
            res = await self.command(stripped, chat)
            if res.get("prompt") and not res.get("handled"):
                # A plugin /command expands to a prompt for the agent (PluginCommand.expand upstream).
                text = stripped = str(res["prompt"])
            elif res.get("handled"):
                if not temporary:
                    self.history.append(chat, "user", stripped)
                    self.history.append(chat, "assistant", res.get("reply", ""))
                yield {"reply": res.get("reply", ""), "direct": True}
                return
        if stripped.startswith("/plan "):
            plan, text = True, stripped[6:]

        answering = instant and self._asked(chat)
        if not temporary:
            self.history.append(chat, "user", own or text)

        # Instant commands: "scroll down", "next tab", "open Notepad" done without the model (winctl/instant.py).
        # An answer to a question the agent just asked is the model's, whatever it looks like.
        quick = self.h.components.get("instant_commands")
        if quick and instant and not answering and not files and not plan and not agent:
            try:
                direct = await quick(chat, text)
            except Exception as e:
                self.h.log("instant", f"failed: {type(e).__name__}: {e}")
                direct = None
            if direct and direct.get("reply"):
                if not temporary:
                    self.history.append(chat, "assistant", direct["reply"])
                yield {"reply": direct["reply"], "direct": True}
                return

        # Fast path: simple Telegram reads answered without the model.
        fast = self.h.components.get("fast_path")
        if fast and not files and not plan and not agent and self.h.config.telegramFastPath:
            try:
                direct = await fast(self.h, chat, text)
            except Exception as e:
                self.h.log("fastpath", f"failed: {e}")
                direct = None
            if direct and direct.get("reply"):
                if not temporary:
                    self.history.append(chat, "assistant", direct["reply"])
                yield {"reply": direct["reply"], "direct": True}
                return

        key = chat_session_key(chat, agent)
        q = self._queue(key)
        if q.lock.locked():
            q.waiting += 1
            yield {"queued": True, "position": q.waiting}
        async with q.lock:
            if q.waiting:
                q.waiting -= 1
            yield {"started": True}
            body = (PLAN_WRAPPER if plan else "") + text
            chat_model = self._chat_model(chat)
            if plan:  # tool calls of this turn get ToolContext.plan, so Telegram refuses changes (study 06 §5.5)
                begin_plan_turn(key)
            try:
                async for line in self._run(chat, key, body, temporary=temporary, user_text=own or text,
                                            agent=agent, model=chat_model or "hermes-agent",
                                            provider=HERMES_PROVIDER if chat_model else None):
                    yield line
            finally:
                if plan:
                    end_plan_turn(key)

    async def _save_session(self, key: str, session_id: str) -> None:
        """Remember the Hermes session for this key: unchanged ids and one-run keys never touch the disk, and the
        file write (fsync) runs off the event loop."""
        if self.sessions.get(key) == session_id:
            return
        if self.sessions.persistent(key):
            await asyncio.to_thread(self.sessions.set, key, session_id)
        else:
            self.sessions.set(key, session_id)

    async def _drop_session(self, key: str) -> str | None:
        if self.sessions.persistent(key) and self.sessions.get(key) is not None:
            return await asyncio.to_thread(self.sessions.drop, key)
        return self.sessions.drop(key)

    def _proxy_sessions(self):
        """The proxy's run registry (ProxySessions): tool calls are attributed to the running session through it."""
        return getattr(self.h.components.get("proxy"), "sessions", None)

    async def _run(self, chat: str, key: str, text: str, *, temporary: bool, model: str = "hermes-agent",
                   record: bool = True, user_text: str | None = None, agent: str | None = None,
                   provider: str | None = None, memory_key: str | None = None) -> AsyncIterator[TurnLine]:
        for attempt in (1, 2):
            session_id = self.sessions.get(key)
            new_session = session_id is None
            if new_session:
                session_id = self.sessions.new_id()
            memory_parts = await self._memory_parts(memory_key or chat, text, new_session, temporary)
            prompt = self._prompt(chat, text, new_session=new_session, temporary=temporary,
                                  memory_parts=memory_parts, seed=self.history.seed(chat) if new_session else "")
            out: list[str] = []
            runs = self._proxy_sessions()
            if runs is not None:
                runs.begin(key, chat=chat, agent=agent, hermes_session=session_id, user_text=user_text)
            try:
                extra = {"provider": provider} if provider else {}
                async for ev in self.link.stream(session_key=key, session_id=session_id, text=prompt, model=model,
                                                 **extra):
                    line = self._line(key, ev, out)
                    if ev.type == "session_id" and ev.text:
                        await self._save_session(key, ev.text)
                        if runs is not None:
                            runs.bind(ev.text, key)
                    if line is not None:
                        yield line
                    if ev.type == "error":
                        return
                if new_session and self.sessions.get(key) is None:
                    await self._save_session(key, session_id)
            except SessionGone:
                await self._drop_session(key)
                if attempt == 1:
                    continue
                yield {"error": "The agent lost this conversation; please send it again."}
                return
            except asyncio.CancelledError:
                yield {"stopped": True}
                raise
            except AgentError as e:
                yield {"error": str(e)}
                return
            except Exception as e:  # network trouble talking to the agent
                yield {"error": f"The agent is not reachable: {e}"}
                return
            finally:
                self._runs.pop(key, None)
                if runs is not None:
                    runs.end(key)
            reply = "".join(out).strip()
            if key in self._stopping:
                self._stopping.discard(key)
                if reply and not temporary and record:
                    self.history.append(chat, "assistant", reply, stopped=True)
                yield {"stopped": True, "partial": reply}
                return
            if reply == NO_REPLY:
                yield {"reply": "", "silent": True}
                return
            if not temporary and record:
                self.history.append(chat, "assistant", reply)
                memory = self.h.components.get("memory")
                if memory is not None:
                    try:
                        await memory.record_turn(chat, text, reply)
                    except Exception as e:
                        self.h.log("memory", f"record_turn failed: {e}")
            yield {"reply": reply}
            return

    def _line(self, key: str, ev: AgentEvent, out: list[str]) -> TurnLine | None:
        if ev.type == "delta":
            if not ev.text:
                return None
            out.append(ev.text)
            return {"delta": ev.text}
        if ev.type == "run_id":
            self._runs[key] = ev.text
            return None
        if ev.type == "tool":
            d = ev.data
            return {"progress": {"type": "tool", "id": d.get("toolCallId", ""), "status": d.get("status", ""),
                                 "tool": d.get("tool", ""), "emoji": d.get("emoji", ""), "label": d.get("label", "")}}
        if ev.type == "status":
            return {"progress": {"type": "status", "kind": ev.data.get("kind", ""), "text": ev.text}}
        if ev.type == "error":
            return {"error": ev.text}
        return None

    async def cancel(self, chat: str, agent: str | None = None) -> bool:
        return await self.cancel_session(chat_session_key(chat, agent))

    async def cancel_session(self, session_key: str) -> bool:
        run = self._runs.get(session_key)
        if run:
            self._stopping.add(session_key)
            await self.link.stop_run(run)
            return True
        return False

    async def reset(self, chat: str, agent: str | None = None) -> None:
        key = chat_session_key(chat, agent)
        await self.cancel(chat, agent)
        old = await self._drop_session(key)
        if old:
            await self.link.delete_session(old)
        self.history.clear(chat)

    async def command(self, text: str, chat: str | None = None) -> dict[str, Any]:
        word = text.split()[0].lower() if text.split() else ""
        if word in ("/new", "/reset"):
            if chat:
                await self.reset(chat)
            return {"handled": True, "reply": "Yangi suhbat boshlandi."}
        if word == "/stop":
            stopped = await self.cancel(chat) if chat else False
            return {"handled": True, "reply": "To'xtatildi." if stopped else "Hozir hech narsa bajarilmayapti."}
        if word == "/bypass":
            return {"handled": True, "reply": self._bypass_command(text, chat)}
        if word == "/model":
            return {"handled": True, "reply": await self._model_command(text, chat)}
        if word == "/status":
            st = self.h.status
            try:
                from ..winctl.winutil import session_locked

                locked = session_locked()
            except Exception:  # noqa: BLE001
                locked = None
            pc = {True: " Kompyuter: qulflangan (agent ishlayveradi).", False: " Kompyuter: ochiq."}.get(locked, "")
            bypass = " Bypass: yoqilgan." if self.h.bypass_permissions(chat) else ""
            chat_model = self._chat_model(chat) if chat else ""
            model = f" Model: {chat_model}." if chat_model else ""
            return {"handled": True, "reply": f"Holat: {st.phase}. {st.detail}".strip() + pc + model + bypass}
        for handler in list(self.h.command_handlers):
            try:
                res = await handler(self.h, text, chat)
            except Exception as e:
                self.h.log("command", f"{text.split()[0]} failed: {e}")
                return {"handled": True, "reply": f"Buyruq bajarilmadi: {e}"}
            if res and (res.get("handled") or res.get("prompt")):
                return res
        if word == "/commands":
            return {"handled": True, "reply": "/new, /reset, /stop, /status, /model [model|default], "
                                               "/bypass [on|off|default|all on|all off], /plan <vazifa>, /skills, /commands"}
        return {"handled": False}

    def _bypass_command(self, text: str, chat: str | None) -> str:
        """/bypass [on|off|default] for this chat, /bypass all [on|off] for every chat. On only from the PC."""
        words = [w.lower() for w in text.split()[1:]]
        on_pc = (chat or "").startswith("local-")
        everywhere = bool(words) and words[0] in ("all", "hammasi", "global")
        arg = (words[1] if len(words) > 1 else "") if everywhere else (words[0] if words else "")
        turn_on = arg in ("on", "yoq", "1")
        turn_off = arg in ("off", "o'chir", "ochir", "0")
        if turn_on and not on_pc:
            return ("Bypass'ni faqat kompyuterdagi Dictator'da yoqish mumkin (chat sarlavhasidagi ⚡ tugma yoki Agent "
                    "kompyuteri sahifasi). O'chirish: /bypass off (shu chat) yoki /bypass all off (hamma chatlar)")
        if everywhere:
            if turn_on or turn_off:
                self.h.set_bypass_permissions(turn_on)
                return ("Umumiy bypass yoqildi: o'z sozlamasi bo'lmagan hamma chatlarda agent so'ramaydi." if turn_on
                        else "Umumiy bypass o'chirildi: o'z sozlamasi bo'lmagan chatlarda tasdiqlashlar so'raladi.")
            return "Umumiy bypass: " + ("yoqilgan." if self.h.bypass_permissions() else "o'chiq.")
        if not chat:
            return "Bu buyruq chat ichida ishlaydi."
        if turn_on or turn_off or arg in ("default", "standart", "umumiy"):
            choice = "on" if turn_on else "off" if turn_off else "default"
            try:
                self.h.set_chat_bypass(chat, choice)
            except Exception as e:  # noqa: BLE001 - e.g. the protected key can't be read
                return f"Bypass o'zgarmadi: {e}"
            if choice == "on":
                return "Bu chatda bypass yoqildi: agent bu yerda hech narsani so'ramaydi."
            if choice == "off":
                return "Bu chatda bypass o'chirildi: tasdiqlashlar so'raladi (umumiy sozlamadan qat'i nazar)."
            return "Bu chat endi umumiy bypass sozlamasiga amal qiladi (" + (
                "yoqilgan" if self.h.bypass_permissions() else "o'chiq") + ")."
        own = self.h.chat_settings.bypass_choice(chat)
        state = "yoqilgan" if self.h.bypass_permissions(chat) else "o'chiq"
        where = "shu chatning o'z sozlamasi" if own != "default" else "umumiy sozlama"
        return (f"Bu chatda bypass {state} ({where}). /bypass on|off|default — shu chat uchun, "
                "/bypass all off — hamma chatlar uchun.")

    async def _model_command(self, text: str, chat: str | None) -> str:
        """/model shows this chat's model; /model <id or part of it> picks one; /model default goes back."""
        if not chat:
            return "Bu buyruq chat ichida ishlaydi."
        provider = self.h.config.provider
        default = self.h.config.model
        parts = text.split(maxsplit=1)
        arg = parts[1].strip() if len(parts) > 1 else ""
        if not arg:
            own = self._chat_model(chat)
            if own:
                return f"Bu chat modeli: {own} (standart: {default}). Qaytarish: /model default"
            return f"Bu chat standart modelda: {default}. Boshqasini tanlash: /model <model nomi>"
        if arg.lower() in ("default", "standart", "reset"):
            self.h.chat_settings.set_model(chat, "", provider)
            return f"Bu chat yana standart modelda: {default}."
        listed, complete = await self._listed_models(provider)
        model = arg
        if listed and arg not in listed:
            matches = [m for m in listed if arg.lower() in m.lower()]
            if len(matches) == 1:
                model = matches[0]
            elif matches:
                return "Bir nechta model mos keldi: " + ", ".join(matches[:8]) + ". Aniqroq yozing."
            elif complete:       # the provider's own list; an offline fallback list may miss models
                return f"«{arg}» modeli topilmadi. Ro'yxat: Dictator → Model sahifasi."
        try:
            self.h.chat_settings.set_model(chat, model, provider)
        except ValueError as e:
            return f"Model o'zgarmadi: {e}"
        return f"Bu chat endi {model} modelida ishlaydi. Qaytarish: /model default"

    async def _listed_models(self, provider: str) -> tuple[list[str], bool]:
        """(the provider's model ids from the Model page's catalog, whether that is the provider's own list)."""
        proxy = self.h.components.get("proxy")
        catalog = getattr(proxy, "model_catalog", None)
        if catalog is None:
            return [], False
        try:
            result = await asyncio.wait_for(catalog(provider), 15)
        except Exception:  # noqa: BLE001
            return [], False
        ids = [str(m.get("id")) for m in result.get("models") or [] if isinstance(m, dict) and m.get("id")]
        return ids, result.get("source") in ("live", "cached")

    async def run_detached(self, session_key: str, text: str, *, model: str = "hermes-agent",
                           chat: str | None = None) -> str:
        reply = ""
        # memory gets the session key, not the report chat: a hook, watch or scheduled run is known by it and gets
        # no memory context (memory.unattended), however its prompt is worded
        async for line in self._run(chat or session_key, session_key, text, temporary=True, model=model,
                                    record=False, memory_key=session_key):
            if "reply" in line:
                reply = line["reply"]
            elif "error" in line:
                raise AgentError(line["error"])
        return reply


def install(harness: Harness, link: HermesLink) -> Turns:
    turns = Turns(harness, link)
    harness.turns = turns
    harness.agent_link = link
    harness.components["uploads"] = turns.uploads
    harness.components["history"] = turns.history
    return turns
