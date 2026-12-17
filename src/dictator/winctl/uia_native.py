"""Desktop control through dictator-native.exe (docs/NATIVE_HELPER.md, `uia` namespace).

`NativeUIADriver` is the `UIADriver` with the commands answered by the helper: the observe commands (window and app
lists, displays, status, `list-surfaces`, `wait`, `screenshot`, and, once `native_refs` is on, `snapshot`, `find`,
`get`, `is`) and the ACT commands (click, type, set-value, select, toggle, expand, scroll, press, window commands,
clipboard, open-system-surface...). `launch` stays the Python `UIADriver`'s: it is path policy plus `ShellExecute`,
and its approval is keyed on the path Python resolved. The Python code is also the fallback for one command when the
helper cannot take it. Observe commands change nothing, so any helper trouble there falls back; an ACT command falls
back only when the helper says it did not start (`not_running`, `busy`, `unavailable`, `unknown_method`), never after
a timeout or an internal error, because the action may already have happened.

Refs: a ref names an element held by whoever made the snapshot. A helper snapshot's elements live in the helper, so
a command that takes a ref goes to the helper only when every ref is the helper's, and to Python only when every
ref is Python's. With `native_refs` off, `snapshot` and `find` are the Python ones, so all refs stay Python's.
"""
from __future__ import annotations

import os
import re
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from ..contracts import NativeError
from .desktop import DesktopError, Parsed, Target
from .uia import MAX_LOOKUPS, MAX_SNAPSHOTS, UIADriver, parse_chord
from .winutil import process_elevated, process_path

# Observe commands that never produce or take a ref: always the helper's when it can be used.
ALWAYS_NATIVE = frozenset({"list-apps", "list-windows", "list-displays", "status", "permissions", "version",
                           "list-surfaces", "wait"})
REF_PRODUCERS = frozenset({"snapshot", "find"})
# Their answers carry a snapshot whose refs the helper holds (open-system-surface snapshots the taskbar / tray).
SNAPSHOT_MAKERS = REF_PRODUCERS | {"open-system-surface"}
REF_USERS = frozenset({"get", "is", "screenshot"})
# ACT commands the helper runs (every ACT command except `launch`).
NATIVE_ACT = frozenset({
    "click", "type", "set-value", "clear", "focus", "select", "toggle", "check", "uncheck", "expand", "collapse",
    "scroll", "scroll-to", "press", "right-click", "close-app", "focus-window", "resize-window", "move-window",
    "minimize", "maximize", "restore", "clipboard-get", "clipboard-set", "clipboard-clear", "list-notifications",
    "dismiss-notification", "dismiss-all-notifications", "notification-action", "open-system-surface"})
# They send keys with SendInput, which the user can switch off (`use("input")`) separately.
KEYBOARD_ACT = frozenset({"type", "press", "right-click"})
NOT_STARTED = frozenset({"not_running", "busy", "unavailable", "unknown_method"})
CALL_TIMEOUT = 95.0           # the helper stops a command at 85 s itself; Python's own limit is 90 s
QUICK_TIMEOUT = 10.0
_REF = re.compile(r"@(s[a-z0-9]{6,12}):e\d{1,6}$")


class NativeUIADriver(UIADriver):
    def __init__(self, source: Callable[[], Any | None], *, native_refs: bool = False, **kwargs: Any):
        super().__init__(**kwargs)
        self._source = source
        self.native_refs = native_refs
        self._native_sids: OrderedDict[str, bool] = OrderedDict()   # ids the helper holds: True for a `find` lookup

    # ------------------------------------------------------------------ helper access
    def _helper(self, command: str = "") -> Any | None:
        try:
            helper = self._source()
            if helper is None or not helper.use("uia"):
                return None
            if command in KEYBOARD_ACT and not helper.use("input"):
                return None
            return helper
        except Exception:  # noqa: BLE001 - never let the optional helper break desktop control
            return None

    def _ask(self, method: str, params: dict[str, Any], timeout: float = QUICK_TIMEOUT) -> Any | None:
        """The helper's answer, or None when it cannot answer (not ready, unavailable, any error): use Python."""
        helper = self._helper()
        if helper is None:
            return None
        try:
            return helper.call(method, params, timeout=timeout)
        except NativeError:
            return None

    # ------------------------------------------------------------------ windows
    def windows(self) -> list[dict[str, Any]]:
        answer = self._ask("uia.windows", {})
        return answer["windows"] if answer is not None else super().windows()

    def _describe(self, hwnd: int, title: str | None = None, cls: str | None = None) -> dict[str, Any]:
        answer = self._ask("uia.windows", {"hwnds": [hwnd]})
        if answer is not None and answer["windows"]:
            return answer["windows"][0]
        return super()._describe(hwnd, title, cls)

    # `running` stays Python's: AppGate asks it on the asyncio loop, where a call to a slow helper would hold up
    # the chats, the bot and the API for its whole timeout.

    # ------------------------------------------------------------------ refs
    def _sid(self, ref: str) -> str | None:
        m = _REF.fullmatch(ref)
        return m[1] if m else None

    def _is_native_ref(self, ref: str) -> bool:
        return self._sid(ref) in self._native_sids

    def _element(self, ref: str) -> Any:
        if self._is_native_ref(ref):
            raise DesktopError(f"{ref} comes from a snapshot held by the native helper; take a new snapshot",
                               retry="safe")
        return super()._element(ref)

    def _ref_target(self, ref: str) -> Target:
        if not self._is_native_ref(ref):
            return super()._ref_target(ref)
        data = self._native_data("uia.ref_info", {"ref": ref})
        pid, hwnd = int(data["pid"]), int(data["hwnd"])
        exe = os.path.basename(process_path(pid)).lower() or "?"
        exes, hwnds, owners, classes = [exe], [], [], []
        if hwnd:
            import win32gui  # type: ignore[import-not-found]
            import win32process  # type: ignore[import-not-found]
            owner = win32process.GetWindowThreadProcessId(hwnd)[1]
            hwnds, owners, classes = [hwnd], [owner], [win32gui.GetClassName(hwnd)]
            owner_exe = os.path.basename(process_path(owner)).lower()
            if owner_exe and owner_exe not in exes:
                exes.append(owner_exe)
        return Target(app=self._app_name(process_path(pid)), exe=exe, pids=[pid], elevated=process_elevated(pid),
                      exes=tuple(exes), hwnds=tuple(hwnds), owners=tuple(owners), classes=tuple(classes),
                      password=bool(data["password"]))

    def _native_data(self, method: str, params: dict[str, Any], timeout: float = QUICK_TIMEOUT) -> Any:
        helper = self._helper()
        if helper is None:
            raise DesktopError("the native helper isn't available; take a new snapshot", retry="safe")
        try:
            answer = helper.call(method, params, timeout=timeout)
        except NativeError as e:
            raise DesktopError(f"the native helper didn't answer ({e.code}); take a new snapshot", retry="safe") from None
        return _unwrap(answer)

    # ------------------------------------------------------------------ run
    def _goes_native(self, command: str, parsed: Parsed) -> bool:
        if command in ALWAYS_NATIVE:
            return True
        refs = list(parsed.refs)
        if command in NATIVE_ACT:
            return all(self._is_native_ref(r) for r in refs)
        if parsed.get("root"):
            refs.append(str(parsed.get("root")))
        if command in REF_PRODUCERS:
            return self.native_refs and all(self._is_native_ref(r) for r in refs)
        if command == "screenshot":
            return all(self._is_native_ref(r) for r in refs)
        if command in REF_USERS:
            return bool(refs) and all(self._is_native_ref(r) for r in refs)
        return False

    def run(self, command: str, parsed: Parsed, stdin: str | None, target: Target | None = None) -> dict[str, Any]:
        helper = self._helper(command) if self._goes_native(command, parsed) else None
        if helper is None:
            return super().run(command, parsed, stdin, target)
        if command == "press":
            keys = [p for p in parsed.positional if not p.startswith("@")]
            if len(keys) == 1:
                parse_chord(keys[0])     # the key policy and its messages stay Python's, checked before anything moves
        params: dict[str, Any] = {
            "command": command, "positional": list(parsed.positional), "flags": dict(parsed.flags),
            "screenshot_dir": str(self.screenshot_dir), "timeout_ms": 85_000,
        }
        if stdin is not None:
            params["stdin"] = stdin
        if target is not None and target.hwnds and command != "wait":     # wait looks for windows coming and going
            params["target"] = {"hwnds": list(target.hwnds), "owners": list(target.owners)}
        acting = command in NATIVE_ACT
        try:
            answer = helper.call("uia.run", params, timeout=CALL_TIMEOUT)
        except NativeError as e:
            if e.code == "timeout":
                raise DesktopError(f"{command} didn't finish in time", retry="safe" if not acting else "no") from None
            if acting and e.code not in NOT_STARTED:
                # the action may have started (keys sent, a value set): never do it twice
                raise DesktopError(f"{command} did not complete ({e.code})") from None
            return super().run(command, parsed, stdin, target)        # nothing was changed: ask Python instead
        data = _unwrap(answer)
        if command in SNAPSHOT_MAKERS and isinstance(data, dict) and data.get("snapshot"):
            # the helper's two tables, mirrored: `find` matches are lookups, kept apart from snapshots
            lookup = command == "find"
            self._native_sids[str(data["snapshot"])] = lookup
            same_kind = [sid for sid, kind in self._native_sids.items() if kind == lookup]
            for sid in same_kind[:max(0, len(same_kind) - (MAX_LOOKUPS if lookup else MAX_SNAPSHOTS))]:
                del self._native_sids[sid]
        return data


def _unwrap(answer: Any) -> Any:
    """`{"data": ...}` is the command's result, `{"error": {...}}` its `DesktopError`."""
    if not isinstance(answer, dict):
        raise DesktopError("the native helper gave an unreadable answer")
    error = answer.get("error")
    if isinstance(error, dict):
        raise DesktopError(str(error.get("message", "UI Automation failed")), retry=str(error.get("retry", "no")))
    return answer["data"] if "data" in answer else answer
