"""Instant commands (winctl/instant.py): whole-message orders done without the model, through DesktopControl."""
from __future__ import annotations

import json

import pytest

from dictator.winctl.desktop import DesktopControl, DesktopError
from dictator.winctl.instant import Command, InstantCommands, normalize, parse
from dictator.winctl.policy import WindowsPermissions

from .conftest import FakeConfirm


@pytest.mark.parametrize("text, command", [
    ("scroll down", Command("page_down")),
    ("Scroll down.", Command("page_down")),
    ("  please   scroll   down!  ", Command("page_down")),
    ("Pastga aylantir", Command("page_down")),
    ("iltimos, pastga aylantir", Command("page_down")),
    ("Прокрути вниз", Command("page_down")),
    ("scroll up", Command("page_up")),
    ("next tab", Command("next_tab")),
    ("Keyingi tabga o‘t", Command("next_tab")),
    ("keyingi tabga oʻt", Command("next_tab")),
    ("следующая вкладка", Command("next_tab")),
    ("previous tab", Command("prev_tab")),
    ("new tab", Command("new_tab")),
    ("open new tab", Command("new_tab")),         # the phrase, never "launch new tab"
    ("close tab", Command("close_tab")),
    ("zoom in", Command("zoom_in")),
    ("go back", Command("back")),
    ("go forward", Command("forward")),
    ("sahifani yangila", Command("refresh")),
    ("обнови страницу", Command("refresh")),
    ("refresh", Command("refresh")),
    ("minimize", Command("minimize")),
    ("Oynani yigʻ", Command("minimize")),
    ("разверни окно", Command("maximize")),
    ("press ctrl+s", Command("press", "ctrl+s")),
    ("enterni bos", Command("press", "enter")),
    ("bos f5", Command("press", "f5")),
    ("нажми esc", Command("press", "esc")),
    ("open notepad", Command("launch", "notepad")),
    ("Open Notepad", Command("launch", "notepad")),
    ("launch google chrome", Command("launch", "google chrome")),
    ("notepadni och", Command("launch", "notepad")),
    ("chrome'ni och", Command("launch", "chrome")),
    ("calc ishga tushir", Command("launch", "calc")),
    ("открой блокнот", Command("launch", "блокнот")),
])
def test_whole_messages_that_are_instant_commands(text, command):
    assert parse(text) == command


@pytest.mark.parametrize("text", [
    "open the report I sent yesterday",
    "open my email",
    "open settings",
    "open file",
    "fayl och",
    "scroll down and find the total",
    "can you scroll down?",
    "what is a new tab",
    "press the big red button",
    "press win+r",                                # refused chords are no instant command
    "press ctrl+alt+delete",
    "open notepad\nand type hello",
    "open " + "x" * 70,
    "open a b c d",
    "open 1234",
    "",
    "pastga tushib, jami summani top",
    # bare words that also answer the agent ("go ahead", "update it", "back to that", "see above", "elaborate")
    "вперёд", "oldinga", "oldinga o't", "forward", "yangila", "обнови", "назад", "back", "orqaga", "выше",
    "ниже", "разверни", "сверни", "boshiga", "oxiriga", "в конец", "приблизь",
    "pastga", "вниз", "вверх", "yuqoriga", "tepaga",            # "where?" answers: up, down
])
def test_everything_else_goes_to_the_model(text):
    assert parse(text) is None


def test_normalize():
    assert normalize("  Iltimos,  Keyingi TABGA o’t!! ") == "keyingi tabga o't"


# --- running them -------------------------------------------------------------------------------------------------

OWN_PID = 4242
WINDOWS = [
    {"hwnd": 0x10, "pid": OWN_PID, "owner_pid": OWN_PID, "app": "Dictator", "exe": "dictator-app.exe"},
    {"hwnd": 0x20, "pid": 7, "owner_pid": 7, "app": "Notes", "exe": "notes.exe", "minimized": True},
    {"hwnd": 0x30, "pid": 9, "owner_pid": 9, "app": "Browser", "exe": "browser.exe"},
]


class Driver:
    def __init__(self, windows=WINDOWS, fail=None):
        self._windows = windows
        self.fail = fail
        self.ran = []

    def windows(self):
        return self._windows

    def target(self, command, parsed):
        if command == "launch" and self.fail == "no app":
            raise DesktopError(f"no app named {parsed.positional[0]} on this PC", retry="safe")
        return None

    def run(self, command, parsed, stdin, target=None):
        if self.fail == "refused":
            raise DesktopError("that window is look-only")
        self.ran.append((command, list(parsed.positional), parsed.get("window")))
        return {"done": command}

    def running(self, exe):
        return True

    async def submit(self, fn):
        return fn()


def instant(driver=None, *, perms=None, lockdown=False, confirm=None):
    perms = perms or WindowsPermissions()
    perms.scripts["operate_windows_apps"] = perms.scripts.get("operate_windows_apps") or "allow"
    driver = driver or Driver()
    desktop = DesktopControl(driver=driver, permissions=lambda: perms, confirm=confirm or FakeConfirm(),
                             own_pid=OWN_PID, self_elevated=lambda: False, secure_desktop=lambda: False,
                             locked=lambda: False)
    return InstantCommands(desktop=desktop, permissions=lambda: perms, lockdown=lambda: lockdown), driver


def allow():
    perms = WindowsPermissions()
    perms.scripts["operate_windows_apps"] = "allow"
    return perms


async def test_keys_go_to_the_window_behind_dictator():
    cmd, driver = instant(perms=allow())
    out = await cmd("me", "scroll down")
    assert driver.ran == [("press", ["pagedown"], "0x30")]
    assert out == {"reply": "✓ Scrolled down — Browser"}


async def test_window_commands_and_press():
    cmd, driver = instant(perms=allow())
    await cmd("me", "minimize")
    await cmd("me", "press ctrl+plus")
    assert driver.ran == [("minimize", [], "0x30"), ("press", ["ctrl+plus"], "0x30")]


async def test_launch_and_an_unknown_app_falls_back_to_the_model():
    cmd, driver = instant(perms=allow())
    assert (await cmd("me", "open notepad")) == {"reply": "✓ notepad started"}
    assert driver.ran == [("launch", ["notepad"], None)]
    # "kechagi hisobotni och" (open yesterday's report) looks like "<app> och"; Windows has no such app, so the
    # model gets the message and nothing was asked or run
    assert parse("kechagi hisobotni och") == Command("launch", "kechagi hisobot")
    cmd, driver = instant(Driver(fail="no app"), perms=allow())
    assert await cmd("me", "kechagi hisobotni och") is None
    assert driver.ran == []


async def test_a_refusal_is_answered_without_the_model():
    cmd, _ = instant(Driver(fail="refused"), perms=allow())
    out = await cmd("me", "next tab")
    assert out == {"reply": "Not done: that window is look-only"}


async def test_no_window_but_dictators_own():
    cmd, driver = instant(Driver(windows=WINDOWS[:2]), perms=allow())
    assert (await cmd("me", "scroll down"))["reply"].startswith("There is no window")
    assert driver.ran == []


async def test_the_ask_rule_still_asks_and_a_no_stops_it():
    perms = WindowsPermissions()
    perms.scripts["operate_windows_apps"] = "confirm"
    confirm = FakeConfirm("declined")
    cmd, driver = instant(perms=perms, confirm=confirm)
    out = await cmd("me", "scroll down")
    assert confirm.requests and confirm.requests[0].chat == "me"
    assert out["reply"].startswith("Not done") and driver.ran == []


@pytest.mark.parametrize("setup", ["switch_off", "never", "disabled", "lockdown"])
async def test_off_means_the_model_gets_the_message(setup):
    perms = allow()
    if setup == "switch_off":
        perms.instant_commands = False
    elif setup == "never":
        perms.scripts["operate_windows_apps"] = "deny"
    elif setup == "disabled":
        perms.enabled = False
    cmd, driver = instant(perms=perms, lockdown=setup == "lockdown")
    assert await cmd("me", "scroll down") is None
    assert driver.ran == []


async def test_a_message_that_is_no_command_does_not_touch_the_pc():
    cmd, driver = instant(perms=allow())
    assert await cmd("me", "open the report I sent yesterday") is None
    assert driver.ran == []


def test_the_reply_strings_exist_in_three_languages():
    from dictator.winctl import l10n
    from dictator.winctl.instant import CHORDS, WINDOW_ACTIONS
    for action in [*CHORDS, *WINDOW_ACTIONS, "press", "launch", "done", "failed", "no_window"]:
        for lang in ("uz", "en", "ru"):
            assert l10n.tr(f"instant.{action}", lang, chord="x", app="y", what="z", reason="r") != \
                f"instant.{action}", (action, lang)


def test_error_message_reads_the_envelope():
    from dictator.winctl.instant import _error_message
    assert _error_message(json.dumps({"ok": False, "error": {"message": "nope"}})) == "nope"
    assert _error_message("plain") == "plain"


async def test_always_on_top_and_tool_windows_are_not_the_target(monkeypatch):
    from dictator.winctl import instant as instant_module
    windows = [{"hwnd": 0x40, "pid": 5, "owner_pid": 5, "app": "Video", "exe": "player.exe"}, *WINDOWS]
    monkeypatch.setattr(instant_module, "_floating", lambda hwnd, rect: hwnd == 0x40)  # a picture-in-picture video
    cmd, driver = instant(Driver(windows), perms=allow())
    await cmd("me", "scroll down")
    assert driver.ran == [("press", ["pagedown"], "0x30")]


async def test_a_message_from_telegram_skips_telegram_desktop():
    from dictator.contracts import BOT_CHAT
    windows = [{"hwnd": 0x50, "pid": 6, "owner_pid": 6, "app": "Telegram", "exe": "telegram.exe"}, *WINDOWS]
    cmd, driver = instant(Driver(windows), perms=allow())
    await cmd(BOT_CHAT, "next tab")
    await cmd("local-1", "next tab")                        # typed in the app: Telegram Desktop is a real target
    assert driver.ran == [("press", ["ctrl+tab"], "0x30"), ("press", ["ctrl+tab"], "0x50")]


def test_only_small_always_on_top_windows_float(monkeypatch):
    import ctypes

    from dictator.winctl import instant as instant_module

    class User32:
        style = 0x8                                      # WS_EX_TOPMOST

        class GetWindowLongW:
            argtypes = restype = None

            def __call__(self, hwnd, index):
                return User32.style

        GetWindowLongW = GetWindowLongW()

        @staticmethod
        def GetSystemMetrics(index):
            return {78: 1920, 79: 1080}[index]

    monkeypatch.setattr(ctypes, "WinDLL", lambda name: User32(), raising=False)
    assert instant_module._floating(1, [0, 0, 480, 270])            # a picture-in-picture video
    assert not instant_module._floating(1, [0, 0, 1600, 900])       # the window the user pinned and works in
    User32.style = 0x80                                              # a tool window, any size
    assert instant_module._floating(1, [0, 0, 1600, 900])
    User32.style = 0
    assert not instant_module._floating(1, [0, 0, 300, 200])
