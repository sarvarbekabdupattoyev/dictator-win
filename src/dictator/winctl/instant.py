"""Instant commands: short orders like "scroll down", "next tab" or "open Notepad" done without the model.

A whole message that is one of these runs in milliseconds instead of a model round trip (a one-window task took 25
model requests in our measurements). The idea comes from Freefall's instant command grammar (MIT).

- Only the whole message counts, in Uzbek, English or Russian, so "open the report I sent yesterday" or "scroll down
  and find the total" still go to the model. Anything not recognised goes to the model. Phrases are commands with
  an object ("scroll down", "sahifani yangila"), never bare words that also answer a question ("вперёд", "yangila",
  "назад"); and a message answering a question the agent just asked always goes to the model (`api/turns.py`).
- Only the user's own words: the app's chat, the user's own Telegram bot chat and voice notes there (TurnService
  `message(instant=True)`). Never text from automations, other people or the model.
- Everything goes through DesktopControl like the agent's own actions, so the Allow / Ask / Never rules, the per-app
  approval, the refusals (terminals, the Run dialog, elevated windows), the pinned target and the send guard all
  hold. Off when Windows control is off, the operate rule is Never, Lockdown is on, or the user switched instant
  commands off (Settings › Windows).
- Keys go to the window in front of everything but Dictator's own windows, always-on-top and tool windows (a video
  picture-in-picture, a pinned note) and, for a message from Telegram, Telegram Desktop: the one the user works in.
- `open X`: X is an app name of at most three words; when Windows has no such app the message goes to the model.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..contracts import BOT_CHAT
from . import l10n
from .desktop import DesktopControl, DesktopError
from .policy import WindowsPermissions

MAX_TEXT = 60               # longer messages are never instant commands
MAX_APP_WORDS = 3

# action -> key chord (sent with `press`)
CHORDS = {
    "page_down": "pagedown", "page_up": "pageup", "top": "ctrl+home", "bottom": "ctrl+end",
    "next_tab": "ctrl+tab", "prev_tab": "ctrl+shift+tab", "new_tab": "ctrl+t", "close_tab": "ctrl+w",
    "reopen_tab": "ctrl+shift+t", "zoom_in": "ctrl+plus", "zoom_out": "ctrl+minus", "zoom_reset": "ctrl+0",
    "back": "alt+left", "forward": "alt+right", "refresh": "f5",
}
WINDOW_ACTIONS = {"minimize": "minimize", "maximize": "maximize"}      # action -> operate command

# Whole messages (after normalize()) -> action.
PHRASES: dict[str, tuple[str, ...]] = {
    "page_down": (
        "scroll down", "page down", "scroll down please",
        "pastga aylantir", "pastga scroll", "pastga scroll qil", "scroll pastga", "skroll pastga", "pastga sur",
        "прокрути вниз", "листай вниз", "пролистай вниз", "прокрутить вниз", "скролл вниз"),
    "page_up": (
        "scroll up", "page up",
        "yuqoriga aylantir", "tepaga aylantir", "scroll yuqoriga", "skroll yuqoriga", "tepaga sur", "yuqoriga sur",
        "прокрути вверх", "листай вверх", "пролистай вверх", "прокрутить вверх", "скролл вверх"),
    "top": (
        "scroll to top", "scroll to the top", "go to top", "go to the top", "to the top", "top of the page",
        "sahifa boshiga", "sahifaning boshiga",
        "в начало страницы", "к началу страницы"),
    "bottom": (
        "scroll to bottom", "scroll to the bottom", "go to bottom", "go to the bottom", "to the bottom",
        "bottom of the page",
        "sahifa oxiriga", "sahifaning oxiriga",
        "в конец страницы", "к концу страницы"),
    "next_tab": (
        "next tab", "switch tab",
        "keyingi tab", "keyingi tabga", "keyingi tabga o't", "keyingi vkladka", "keyingi vkladkaga",
        "следующая вкладка", "следующую вкладку", "на следующую вкладку"),
    "prev_tab": (
        "previous tab", "prev tab",
        "oldingi tab", "oldingi tabga", "oldingi tabga o't", "oldingi vkladka", "oldingi vkladkaga",
        "предыдущая вкладка", "предыдущую вкладку", "на предыдущую вкладку"),
    "new_tab": (
        "new tab", "open new tab", "open a new tab",
        "yangi tab", "yangi tab och", "yangi vkladka", "yangi vkladka och",
        "новая вкладка", "новую вкладку", "открой новую вкладку"),
    "close_tab": (
        "close tab", "close this tab", "close the tab",
        "tabni yop", "tab yop", "shu tabni yop", "vkladkani yop",
        "закрой вкладку", "закрыть вкладку", "закрой эту вкладку"),
    "reopen_tab": (
        "reopen tab", "reopen closed tab", "reopen the tab", "reopen the closed tab",
        "yopilgan tabni och", "tabni qayta och",
        "верни вкладку", "открой закрытую вкладку"),
    "zoom_in": (
        "zoom in",
        "masshtabni oshir", "masshtabni kattalashtir",
        "увеличь масштаб"),
    "zoom_out": (
        "zoom out",
        "masshtabni kamaytir", "masshtabni kichraytir",
        "уменьши масштаб"),
    "zoom_reset": (
        "reset zoom", "zoom reset", "actual size",
        "masshtabni tikla", "asl o'lcham",
        "сбрось масштаб", "обычный масштаб"),
    "back": (
        "go back", "go back a page", "previous page",
        "oldingi sahifa", "oldingi sahifaga", "oldingi sahifaga qayt",
        "предыдущая страница", "на предыдущую страницу"),
    "forward": (
        "go forward", "go forward a page",
        "sahifada oldinga",
        "страница вперед"),
    "refresh": (
        "refresh", "reload", "refresh page", "reload page", "refresh the page", "reload the page",
        "sahifani yangila", "sahifani qayta yukla",
        "обнови страницу", "обновить страницу", "перезагрузи страницу"),
    "minimize": (
        "minimize", "minimise", "minimize window", "minimise window", "minimize the window", "minimize it",
        "oynani yig'", "oynani yashir", "oynani kichraytir",
        "сверни окно", "свернуть окно"),
    "maximize": (
        "maximize", "maximise", "maximize window", "maximise window", "maximize the window",
        "oynani kattalashtir", "oynani yoy",
        "разверни окно", "развернуть окно"),
}
_BY_PHRASE = {phrase: action for action, phrases in PHRASES.items() for phrase in phrases}

_PRESS = (re.compile(r"^(?:press|hit) (?P<k>[a-z0-9+]+)$"),
          re.compile(r"^(?:bos) (?P<k>[a-z0-9+]+)$"),
          re.compile(r"^(?P<k>[a-z0-9+]+?)(?:'?ni)? bos$"),
          re.compile(r"^(?:нажми|нажать) (?P<k>[a-z0-9+]+)$"))
_LAUNCH = (re.compile(r"^(?:open|launch|start|run) (?P<a>.+)$"),
           re.compile(r"^(?:och|ishga tushir) (?P<a>.+)$"),
           re.compile(r"^(?P<a>.+?)(?:'?ni)? (?:och|ishga tushir)$"),
           re.compile(r"^(?:открой|открыть|запусти|запустить) (?P<a>.+)$"))
# Words that make "open X" a request about a thing, not an app: the model's job.
_NOT_AN_APP = {"the", "my", "a", "an", "this", "that", "these", "those", "new", "last", "file", "folder", "files",
               "document", "documents", "report", "link", "page", "site", "website", "tab", "window", "email",
               "mail", "message", "photo", "picture", "it", "me", "up", "settings", "yesterday", "today",
               "bu", "shu", "u", "mening", "fayl", "faylni", "papka", "papkani", "hujjat", "hujjatni", "sayt",
               "saytni", "havola", "havolani", "oyna", "oynani", "xat", "xatni", "rasm", "rasmni", "kecha", "bugun",
               "это", "эту", "этот", "мой", "мою", "мои", "файл", "папку", "документ", "сайт", "ссылку", "окно",
               "письмо", "фото", "вчера", "сегодня", "настройки"}
_APP_NAME = re.compile(r"^[\w][\w .\-]{0,39}$")
# Telegram Desktop and its forks: a message from Telegram on this PC leaves them in front, but it is about the window
# behind them.
_TELEGRAM_APPS = {"telegram.exe", "ayugram.exe", "kotatogram.exe", "64gram.exe", "materialgram.exe"}


@dataclass(frozen=True)
class Command:
    action: str                 # a CHORDS or WINDOW_ACTIONS key, "press" or "launch"
    value: str = ""             # the chord for press, the app name for launch


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").strip().lower().replace("ё", "е")
    for mark in "ʻʼ’‘`´":
        t = t.replace(mark, "'")
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"^(?:please|pls|iltimos|пожалуйста)[, ]+|[, ]+(?:please|pls|iltimos|пожалуйста)$", "", t)
    return re.sub(r"[.!?…]+$", "", t).strip()


def parse(text: str) -> Command | None:
    """The instant command a whole message is, or None (the model's job)."""
    if not text or len(text) > MAX_TEXT or "\n" in text.strip():
        return None
    t = normalize(text)
    if not t:
        return None
    action = _BY_PHRASE.get(t)
    if action is not None:
        return Command(action)
    for pattern in _PRESS:
        m = pattern.match(t)
        if m and (chord := _chord(m["k"])):
            return Command("press", chord)
    for pattern in _LAUNCH:
        m = pattern.match(t)
        if m and (app := _app(m["a"])):
            return Command("launch", app)
    return None


def _chord(key: str) -> str | None:
    from .uia import parse_chord
    for candidate in (key, key[:-2] if key.endswith("ni") else ""):
        if not candidate:
            continue
        try:
            parse_chord(candidate)
        except DesktopError:
            continue
        return candidate
    return None


def _app(name: str) -> str | None:
    name = name.strip().strip("'\"").strip()
    words = name.split()
    if not words or len(words) > MAX_APP_WORDS or not _APP_NAME.match(name):
        return None
    if any(w in _NOT_AN_APP for w in words) or name.replace(" ", "").isdigit():
        return None
    return name


@dataclass
class InstantCommands:
    """harness.components["instant_commands"]: `await instant(chat, text)` -> {"reply": ...} or None."""
    desktop: DesktopControl
    permissions: Callable[[], WindowsPermissions | None]
    lockdown: Callable[[], bool] = lambda: False
    log: Callable[[str], None] = lambda m: None

    def available(self) -> bool:
        perms = self.permissions()
        return bool(perms is not None and perms.enabled and perms.instant_commands and not self.lockdown()
                    and perms.rule("operate_windows_apps") != "deny")

    async def __call__(self, chat: str | None, text: str) -> dict[str, Any] | None:
        command = parse(text)
        if command is None or not self.available():
            return None
        if command.action == "launch":
            step: dict[str, Any] = {"command": "launch", "args": [command.value]}
            app = command.value
        else:
            window = await self._window_behind(from_telegram=chat == BOT_CHAT)
            if window is None:
                return {"reply": l10n.tr("instant.no_window")}
            app = str(window.get("app") or window.get("exe") or "")
            target = ["--window", hex(int(window["hwnd"]))]
            if command.action in WINDOW_ACTIONS:
                step = {"command": WINDOW_ACTIONS[command.action], "args": target}
            else:
                step = {"command": "press", "args": [CHORDS.get(command.action, command.value), *target]}
        self.log(f"instant command: {command.action} {command.value}".rstrip())
        text_out, is_error = await self.desktop.call("operate_windows_apps", step, chat=chat, tainted=False)
        if is_error:
            message = _error_message(text_out)
            if command.action == "launch" and message.startswith("no app named"):
                return None             # not an app Windows knows: maybe "open" meant something else
            return {"reply": l10n.tr("instant.failed", reason=_for_the_user(message))}
        what = l10n.tr(f"instant.{command.action}", chord=command.value, app=app)
        return {"reply": l10n.tr("instant.done", what=what, app=app) if command.action != "launch" else what}

    async def _window_behind(self, *, from_telegram: bool = False) -> dict[str, Any] | None:
        """The window in front of all but Dictator's own, always-on-top and tool windows (and Telegram Desktop for a
        message from Telegram): the one the user works in."""
        driver = self.desktop.driver
        windows = await driver.submit(lambda: [(w, _floating(int(w["hwnd"]), w.get("rect"))) for w in driver.windows()])
        own = self.desktop.own_pid
        for w, floating in windows:
            if own in (w.get("pid"), w.get("owner_pid")) or w.get("minimized") or floating:
                continue
            if from_telegram and str(w.get("exe") or "").lower() in _TELEGRAM_APPS:
                continue
            return w
        return None


def _floating(hwnd: int, rect: list[int] | None = None) -> bool:
    """A tool window, or a small always-on-top one: a picture-in-picture video, a pinned note, a mini player. A big
    window the user pinned on top is where they work: it stays a target."""
    try:
        import ctypes
        user32 = ctypes.WinDLL("user32")
        user32.GetWindowLongW.argtypes, user32.GetWindowLongW.restype = [ctypes.c_void_p, ctypes.c_int], ctypes.c_long
        style = user32.GetWindowLongW(ctypes.c_void_p(hwnd), -20)                       # GWL_EXSTYLE
        if style & 0x80:                                                                # WS_EX_TOOLWINDOW
            return True
        if not style & 0x8:                                                             # WS_EX_TOPMOST
            return False
        width, height = (rect or [0, 0, 0, 0])[2:4]
        screen = user32.GetSystemMetrics(78) * user32.GetSystemMetrics(79)              # the virtual screen
        return width * height * 4 < max(screen, 1)          # under a quarter of the screen
    except (OSError, AttributeError, TypeError, ValueError):
        return False


def _error_message(text: str) -> str:
    try:
        return str(json.loads(text)["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return text


def _for_the_user(message: str) -> str:
    """What went wrong, without the advice written for the model ("...; snapshot and try again")."""
    return message.split(";")[0].split(". Use ")[0].strip().rstrip(".")
