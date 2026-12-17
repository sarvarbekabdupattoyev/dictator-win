"""The paste platform that does its clipboard, key and window work in the native helper (docs/NATIVE_HELPER.md).

`NativePastePlatform` is `WindowsPastePlatform` with the clipboard, SendInput, modifier and reactivate primitives
moved to `dictator-native.exe`; the focus probe (UI Automation) and the scheduler stay as they are, and `Paster`
and the paste rules are untouched. The choice is made per operation: `helper.use("paste")` is asked every time, and
an operation the helper cannot do (not running, busy, feature missing) runs the Python implementation for that
one call. An error that says what happened (Windows refused, the PC is locked, no answer in time) is raised, so a
keystroke is never sent twice.

A clipboard capture stays inside the helper; Python holds a `NativeClipboardSnapshot` (an opaque handle). The helper
keeps at most 8 captures and forgets the oldest, and a snapshot that is garbage-collected releases its handle.
"""
from __future__ import annotations

import weakref
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..contracts import NativeError
from . import clock
from .paste import PasteApp, WindowsPastePlatform
from .paste_rules import MODIFIER_LIMIT, ClipboardSnapshot

# The helper could not take the call (nothing was sent): the Python code does it instead.
FALLBACK_CODES = frozenset({"not_running", "busy", "unavailable", "unknown_method"})
SHIFT_INSERT_APPS = ("mintty.exe", "putty.exe", "kitty.exe")
CALL_TIMEOUT = 2.0
CAPTURE_TIMEOUT = 6.0        # a delay-rendered format can take a while to produce its data
WRITE_TIMEOUT = 3.0


@dataclass(frozen=True)
class NativeClipboardSnapshot(ClipboardSnapshot):
    """A capture held by the helper. `formats` stays empty; `handle` is what `clipboard.restore` takes."""
    handle: int = 0
    concealed: bool = False

    @property
    def is_concealed(self) -> bool:
        return self.concealed


def _release(helper: Any, handle: int) -> None:
    try:
        helper.call("clipboard.release", {"handle": handle}, timeout=1.0)
    except Exception:  # noqa: BLE001 - nothing to do: the helper forgets old captures by itself
        pass


class NativePastePlatform(WindowsPastePlatform):
    def __init__(self, focus, hook_revision: Callable[[], int],
                 scheduler_schedule: Callable[[int, Callable[[], None]], None], helper: Any,
                 log: Callable[[str], None] | None = None):
        super().__init__(focus, hook_revision, scheduler_schedule)
        self._helper = helper
        self._log = log or (lambda _message: None)
        self._reported: set[str] = set()

    # ------------------------------------------------------------------------------------------------ plumbing
    def _native(self) -> Any | None:
        helper = self._helper
        try:
            return helper if helper is not None and helper.use("paste") else None
        except Exception:  # noqa: BLE001 - a broken helper object means "use the Python code"
            return None

    def _call(self, method: str, params: dict[str, Any] | None = None, timeout: float = CALL_TIMEOUT) -> Any:
        """The helper's answer, or None when this operation should run in Python. Other failures raise OSError."""
        helper = self._native()
        if helper is None:
            return None
        try:
            return helper.call(method, params or {}, timeout=timeout)
        except NativeError as e:
            if e.code in FALLBACK_CODES:
                if e.code not in self._reported:
                    self._reported.add(e.code)
                    self._log(f"native helper: {method} fell back to Python ({e.code})")
                return None
            raise OSError(f"native helper: {method}: {e}") from e

    # ------------------------------------------------------------------------------------------------ input
    def wait_for_modifier_release(self) -> bool:
        limit_ms = MODIFIER_LIMIT // clock.MS
        result = self._call("input.wait_modifiers", {"limit_ms": limit_ms}, timeout=limit_ms / 1000 + 1.5)
        if result is None:
            return super().wait_for_modifier_release()
        return bool(result.get("released"))

    def risky_modifiers_held(self) -> bool:
        result = self._call("input.modifiers")
        if result is None:
            return super().risky_modifiers_held()
        return bool(result.get("risky"))

    def press_paste(self, app: PasteApp | None) -> None:
        chord = "shift+insert" if app is not None and app.exe in SHIFT_INSERT_APPS else "ctrl+v"
        if self._call("input.chord", {"chord": chord, "source": "voice"}) is None:
            super().press_paste(app)

    def type_text(self, text: str) -> None:
        if self._call("input.text", {"text": text, "source": "voice"}, timeout=CALL_TIMEOUT + len(text) / 200) is None:
            super().type_text(text)

    # ------------------------------------------------------------------------------------------------ clipboard
    def clipboard_sequence(self) -> int:
        result = self._call("clipboard.sequence")
        return super().clipboard_sequence() if result is None else int(result["sequence"])

    def capture_clipboard(self) -> ClipboardSnapshot:
        result = self._call("clipboard.capture", timeout=CAPTURE_TIMEOUT)
        if result is None:
            return super().capture_clipboard()
        for slow in result.get("slow", ()):
            self._log(f"dictation clipboard format {slow.get('format')} took {slow.get('ms')} ms to render")
        snapshot = NativeClipboardSnapshot(handle=int(result["handle"]), concealed=bool(result.get("concealed")))
        weakref.finalize(snapshot, _release, self._helper, snapshot.handle)
        return snapshot

    def write_clipboard(self, text: str, transient: bool) -> int:
        result = self._call("clipboard.write", {"text": text, "transient": transient}, timeout=WRITE_TIMEOUT)
        return super().write_clipboard(text, transient) if result is None else int(result["sequence"])

    def restore_clipboard(self, snapshot: ClipboardSnapshot) -> None:
        if not isinstance(snapshot, NativeClipboardSnapshot):
            super().restore_clipboard(snapshot)
            return
        helper = self._helper
        if helper is None:
            raise OSError("native helper: the clipboard capture belongs to a helper that is gone")
        try:
            helper.call("clipboard.restore", {"handle": snapshot.handle}, timeout=WRITE_TIMEOUT)
        except NativeError as e:   # the capture cannot be restored by Python: it never left the helper
            raise OSError(f"native helper: clipboard.restore: {e}") from e
        _release(helper, snapshot.handle)

    # ------------------------------------------------------------------------------------------------ window
    def reactivate(self, app: PasteApp) -> bool:
        if not app.hwnd:
            return False
        result = self._call("window.reactivate", {"hwnd": int(app.hwnd)}, timeout=CALL_TIMEOUT)
        return super().reactivate(app) if result is None else bool(result.get("active"))
