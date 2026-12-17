"""What an action changed, without a second tool call: wait until the app's windows stop changing, then say
what is different (docs/NATIVE_HELPER.md, "Fewer round trips").

A model round trip costs seconds and an action costs milliseconds, so the answer to an action carries the new
state: the windows it acted on, windows that opened or closed (a dialog, a menu), and how long the wait took.
The wait replaces a fixed sleep: it watches for at least `min_ms` (a dialog needs a moment to appear), then
returns as soon as two looks in a row are the same, and never takes longer than `cap_ms`.

Pure functions over "window states" (`{hwnd: WindowState}`), so they are tested without Windows; `UIADriver`
supplies the reader.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

POLL_MS = 40
CAP_MS = 800
# These can open or close a window (a dialog, a menu, a new document): watch a little longer before trusting
# "nothing changed". The rest (typing, a value, moving a window) show their effect at once.
MAY_OPEN_WINDOWS = frozenset({"click", "right-click", "press", "select", "expand", "collapse", "toggle", "check",
                              "uncheck", "close-app", "focus-window", "open-system-surface"})
MIN_MS_OPENING = 150
MIN_MS_QUIET = 30


@dataclass(frozen=True)
class WindowState:
    title: str
    state: str                      # normal | minimized | maximized
    rect: tuple[int, int, int, int]  # x, y, width, height
    foreground: bool = False
    cls: str = ""


States = dict[int, WindowState]


def min_wait_ms(command: str) -> int:
    return MIN_MS_OPENING if command in MAY_OPEN_WINDOWS else MIN_MS_QUIET


def settle(read: Callable[[], States], *, min_ms: int, cap_ms: int = CAP_MS, poll_ms: int = POLL_MS,
           sleep: Callable[[float], None] = time.sleep,
           now: Callable[[], float] = time.monotonic) -> tuple[States, int]:
    """The states once they stopped changing, and the milliseconds waited."""
    start = now()
    last = read()
    while True:
        waited = (now() - start) * 1000
        if waited >= cap_ms:
            return last, int(waited)
        sleep(poll_ms / 1000)
        current = read()
        waited = (now() - start) * 1000
        if current == last and waited >= min_ms:
            return current, int(waited)
        last = current


def describe_after(before: States, after: States, pinned: tuple[int, ...] | list[int], waited_ms: int, *,
                   titles: bool = True) -> dict[str, Any]:
    """The `after` block of an action's answer: the windows acted on as they are now, and what came and went.
    `titles` off: the action typed private text, and an app may show typed text in a title."""
    def window(hwnd: int, s: WindowState) -> dict[str, Any]:
        out: dict[str, Any] = {"hwnd": hex(hwnd)}
        if titles:
            out["title"] = _short(s.title)
        return {**out, "state": s.state, "rect": list(s.rect), "foreground": s.foreground}

    out: dict[str, Any] = {"windows": [window(h, after[h]) for h in pinned if h in after]}
    opened = [h for h in after if h not in before]
    closed = [h for h in before if h not in after]
    if opened:
        out["opened"] = [{**window(h, after[h]), "class": after[h].cls} for h in opened]
    if closed:
        out["closed"] = [{"hwnd": hex(h), **({"title": _short(before[h].title)} if titles else {})} for h in closed]
    # about windows only: what happened inside one (a box ticked, text typed) is in `element`, or needs a look
    out["windows_changed"] = bool(opened or closed or any(before.get(h) != after.get(h) for h in pinned))
    out["settled_ms"] = waited_ms
    return out


def _short(text: str, limit: int = 120) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"
