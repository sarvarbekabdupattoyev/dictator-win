"""Who has the keyboard: foreground window/process, elevation, and the UI Automation focused element
(password detection, the 3 characters before the caret, the caret rectangle).

UIA calls run on one COM-initialized worker thread with a 250 ms timeout (`focusTimeout`): UIA can hang on a
frozen app, and it must never run on the hook thread.
"""
from __future__ import annotations

import ctypes
import os
import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..paste_rules import PasteApp
from . import api

FOCUS_TIMEOUT = 0.25
UIA_EDIT, UIA_DOCUMENT, UIA_COMBOBOX = 50004, 50030, 50003
UIA_TEXT_PATTERN = 10014
_OWN_PID = os.getpid()
_TIMED_OUT = object()


@dataclass(frozen=True)
class FocusedElement:
    pid: int = 0
    control_type: int = 0
    is_password: bool = False
    class_name: str = ""
    runtime_id: tuple[int, ...] = ()


@dataclass(frozen=True)
class Target:
    """Snapshot at press (snapshotTarget) or at insert time."""
    app: PasteApp | None
    focus_hwnd: int = 0
    keyboard_pid: int | None = None
    element: FocusedElement | None = None
    unknown: bool = False          # UI Automation timed out: whether the field is a password one isn't known

    @property
    def secure(self) -> bool:
        return bool(self.element and self.element.is_password)


def foreground_app() -> tuple[PasteApp | None, int, int | None]:
    """(app, focused child hwnd, keyboard-focus pid) for the foreground window."""
    hwnd = api.GetForegroundWindow()
    if not hwnd:
        return None, 0, None
    pid, tid = api.window_pid(hwnd)
    exe_path = api.process_image(pid)
    exe = os.path.basename(exe_path).lower()
    info = api.GUITHREADINFO()
    info.cbSize = ctypes.sizeof(api.GUITHREADINFO)
    focus_hwnd = 0
    keyboard_pid: int | None = pid
    if api.GetGUIThreadInfo(tid, ctypes.byref(info)) and info.hwndFocus:
        focus_hwnd = int(info.hwndFocus)
        keyboard_pid = api.window_pid(focus_hwnd)[0]
    app = PasteApp(pid=pid, exe=exe, hwnd=int(hwnd), is_dictator=pid == _OWN_PID,
                   elevated=api.process_elevated(pid) if pid != _OWN_PID else False, title=api.window_title(hwnd))
    return app, focus_hwnd, keyboard_pid


class _ComWorker:
    def __init__(self) -> None:
        self._jobs: queue.SimpleQueue[tuple[Callable[[], Any], queue.SimpleQueue]] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, name="dictation-uia", daemon=True)
        self._thread.start()
        self.uia: Any = None
        self.mod: Any = None

    def _run(self) -> None:
        import comtypes  # importing comtypes may already initialize COM on this thread
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass
        try:
            import comtypes.client
            self.mod = comtypes.client.GetModule("UIAutomationCore.dll")
            self.uia = comtypes.client.CreateObject(self.mod.CUIAutomation, interface=self.mod.IUIAutomation)
        except (OSError, ImportError, AttributeError):
            self.uia = None
        while True:
            fn, reply = self._jobs.get()
            try:
                reply.put((True, fn()))
            except Exception as e:  # noqa: BLE001 - COM errors from a foreign app must not kill the worker
                reply.put((False, e))

    def call(self, fn: Callable[[], Any], timeout: float) -> Any:
        reply: queue.SimpleQueue = queue.SimpleQueue()
        self._jobs.put((fn, reply))
        try:
            ok, value = reply.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError("UI Automation didn't answer") from None
        if not ok:
            raise value
        return value


class FocusProbe:
    def __init__(self, timeout: float = FOCUS_TIMEOUT, log: Callable[[str], None] | None = None,
                 native: Callable[[], Any | None] | None = None):
        self.timeout = timeout
        self._native = native           # the helper's `uia` namespace answers preceding_text when it can
        self.log = log or (lambda _m: None)
        self._worker: _ComWorker | None = None
        self._lock = threading.Lock()

    def _call(self, fn: Callable[[Any, Any], Any], timeout: float | None = None, *, timed_out: Any = None) -> Any:
        """Run `fn(uia, module)` on the COM worker; `timed_out` is returned when UI Automation doesn't answer."""
        with self._lock:
            if self._worker is None:
                self._worker = _ComWorker()
            worker = self._worker
        try:
            return worker.call(lambda: fn(worker.uia, worker.mod) if worker.uia is not None else None,
                               timeout or self.timeout)
        except TimeoutError:
            with self._lock:            # a hung app holds the worker: start a fresh one next time
                if self._worker is worker:
                    self._worker = None
            self.log("dictation UI Automation timed out; the focused app isn't answering")
            return timed_out
        except Exception as e:  # noqa: BLE001
            self.log(f"dictation UI Automation failed: {type(e).__name__}")
            return None

    def focused_element(self, *, timed_out: Any = None) -> FocusedElement | None:
        """The focused element, None when there is none (or UIA failed), `timed_out` when UIA didn't answer."""
        def probe(uia: Any, _mod: Any) -> FocusedElement | None:
            el = uia.GetFocusedElement()
            if not el:
                return None
            try:
                runtime = tuple(el.GetRuntimeId() or ())
            except Exception:  # noqa: BLE001
                runtime = ()
            return FocusedElement(pid=int(el.CurrentProcessId), control_type=int(el.CurrentControlType),
                                  is_password=bool(el.CurrentIsPassword), class_name=str(el.CurrentClassName or ""),
                                  runtime_id=runtime)
        # The first call loads UIAutomationCore and generates the comtypes wrapper: give it longer.
        return self._call(probe, timeout=self.timeout if self._worker is not None else 5.0, timed_out=timed_out)

    def preceding_text(self, count: int = 3) -> str | None:
        """Up to `count` characters before the caret via TextPattern (never in password fields)."""
        helper = self._native() if self._native is not None else None
        if helper is not None and helper.use("uia"):
            try:
                answer = helper.call("uia.preceding_text", {"count": count}, timeout=self.timeout)
                error = answer.get("error")
                return None if error else answer.get("text")
            except Exception:  # noqa: BLE001, S110 - NativeError or anything odd: the Python probe below answers
                pass

        def probe(uia: Any, mod: Any) -> str | None:
            el = uia.GetFocusedElement()
            if not el or el.CurrentIsPassword:
                return None
            unknown = el.GetCurrentPattern(UIA_TEXT_PATTERN)
            if not unknown:
                return None
            pattern = unknown.QueryInterface(mod.IUIAutomationTextPattern)
            selection = pattern.GetSelection()
            if not selection or selection.Length < 1:
                return None
            caret = selection.GetElement(0)
            before = caret.Clone()
            before.MoveEndpointByRange(1, caret, 0)                 # End -> caret start
            before.MoveEndpointByUnit(0, 0, -count)                 # Start back by `count` characters
            return str(before.GetText(count) or "")
        return self._call(probe)

    def caret_rect(self) -> tuple[int, int, int, int] | None:
        """(left, top, width, height) in physical px from UIA, validated like plausibleCaret (height 2…200)."""
        def probe(uia: Any, mod: Any) -> tuple[int, int, int, int] | None:
            el = uia.GetFocusedElement()
            if not el:
                return None
            unknown = el.GetCurrentPattern(UIA_TEXT_PATTERN)
            if not unknown:
                return None
            pattern = unknown.QueryInterface(mod.IUIAutomationTextPattern)
            selection = pattern.GetSelection()
            if not selection or selection.Length < 1:
                return None
            r = selection.GetElement(0)
            rects = list(r.GetBoundingRectangles() or ())
            if not rects:
                r = r.Clone()
                r.ExpandToEnclosingUnit(0)
                rects = list(r.GetBoundingRectangles() or ())
            if len(rects) < 4:
                return None
            left, top, width, height = (int(v) for v in rects[:4])
            return (left, top, width, height) if 2 <= height <= 200 else None
        return self._call(probe)

    def target(self, with_element: bool = True) -> Target:
        app, focus_hwnd, keyboard_pid = foreground_app()
        if not (with_element and app is not None and not app.elevated):
            return Target(app, focus_hwnd, keyboard_pid, None)
        element = self.focused_element(timed_out=_TIMED_OUT)
        if element is _TIMED_OUT:       # unknown, not "no element": the caller copies instead of pasting
            return Target(app, focus_hwnd, keyboard_pid, None, unknown=True)
        return Target(app, focus_hwnd, keyboard_pid, element)


def gui_caret_rect() -> tuple[int, int, int, int] | None:
    """Win32 caret (classic Edit/RichEdit) in screen coordinates."""
    hwnd = api.GetForegroundWindow()
    if not hwnd:
        return None
    _pid, tid = api.window_pid(hwnd)
    info = api.GUITHREADINFO()
    info.cbSize = ctypes.sizeof(api.GUITHREADINFO)
    if not api.GetGUIThreadInfo(tid, ctypes.byref(info)) or not info.hwndCaret:
        return None
    rc = info.rcCaret
    pt = api.wintypes.POINT(rc.left, rc.top)
    api.ClientToScreen(info.hwndCaret, ctypes.byref(pt))
    height = rc.bottom - rc.top
    return (pt.x, pt.y, rc.right - rc.left, height) if 2 <= height <= 200 else None
