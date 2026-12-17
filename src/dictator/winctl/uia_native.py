"""The read side of desktop control through dictator-native.exe (docs/NATIVE_HELPER.md, `uia` namespace).

`NativeUIADriver` is the `UIADriver` with the observe commands answered by the helper: window and app lists,
displays, status, `list-surfaces`, `wait`, `screenshot`, and, once `native_refs` is on, `snapshot`, `find`, `get`
and `is` too. Everything else (the ACT commands, until T08 moves them) is the Python `UIADriver`, so the two never
disagree about what a command does, and any helper trouble falls back to the Python code for that one command (the
observe commands change nothing, so asking twice is safe).

Refs: a ref names an element held by whoever made the snapshot. A helper snapshot's elements live in the helper, so
Python's ACT commands cannot use them; `native_refs` therefore stays off until the helper also acts (T08). While it
is off, `snapshot` and `find` are the Python ones and their refs work with every command; `get`, `is` and
`screenshot` go to the helper only for refs the helper made.
"""
from __future__ import annotations

import os
import re
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from ..contracts import NativeError
from .desktop import DesktopError, Parsed, Target
from .uia import MAX_SNAPSHOTS, UIADriver
from .winutil import process_elevated, process_path

# Observe commands that never produce or take a ref: always the helper's when it can be used.
ALWAYS_NATIVE = frozenset({"list-apps", "list-windows", "list-displays", "status", "permissions", "version",
                           "list-surfaces", "wait"})
REF_PRODUCERS = frozenset({"snapshot", "find"})
REF_USERS = frozenset({"get", "is", "screenshot"})
CALL_TIMEOUT = 95.0           # the helper stops a command at 85 s itself; Python's own limit is 90 s
QUICK_TIMEOUT = 10.0
_REF = re.compile(r"@(s[a-z0-9]{6,12}):e\d{1,6}$")


class NativeUIADriver(UIADriver):
    def __init__(self, source: Callable[[], Any | None], *, native_refs: bool = False, **kwargs: Any):
        super().__init__(**kwargs)
        self._source = source
        self.native_refs = native_refs
        self._native_sids: OrderedDict[str, None] = OrderedDict()   # snapshots the helper holds (mirrors its table)

    # ------------------------------------------------------------------ helper access
    def _helper(self) -> Any | None:
        try:
            helper = self._source()
            return helper if helper is not None and helper.use("uia") else None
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

    def running(self, exe: str) -> bool:
        answer = self._ask("uia.running", {"exe": exe})
        return bool(answer["running"]) if answer is not None else super().running(exe)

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
        if not self._goes_native(command, parsed) or self._helper() is None:
            return super().run(command, parsed, stdin, target)
        params: dict[str, Any] = {
            "command": command, "positional": list(parsed.positional), "flags": dict(parsed.flags),
            "screenshot_dir": str(self.screenshot_dir), "timeout_ms": 85_000,
        }
        if target is not None and target.hwnds and command != "wait":     # wait looks for windows coming and going
            params["target"] = {"hwnds": list(target.hwnds), "owners": list(target.owners)}
        helper = self._helper()
        try:
            answer = helper.call("uia.run", params, timeout=CALL_TIMEOUT)
        except NativeError as e:
            if e.code == "timeout":
                raise DesktopError(f"{command} didn't finish in time", retry="safe") from None
            return super().run(command, parsed, stdin, target)        # nothing was changed: ask Python instead
        data = _unwrap(answer)
        if command in REF_PRODUCERS and isinstance(data, dict) and data.get("snapshot"):
            self._native_sids[str(data["snapshot"])] = None
            while len(self._native_sids) > MAX_SNAPSHOTS:
                self._native_sids.popitem(last=False)
        return data


def _unwrap(answer: Any) -> Any:
    """`{"data": ...}` is the command's result, `{"error": {...}}` its `DesktopError`."""
    if not isinstance(answer, dict):
        raise DesktopError("the native helper gave an unreadable answer")
    error = answer.get("error")
    if isinstance(error, dict):
        raise DesktopError(str(error.get("message", "UI Automation failed")), retry=str(error.get("retry", "no")))
    return answer["data"] if "data" in answer else answer
