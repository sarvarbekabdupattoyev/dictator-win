"""`run_powershell`: the agent's own PowerShell, run on the user's desktop session (docker mode has no other way
to act on the PC, and native mode needs it for things that must run in the interactive session).

- Rule `run_powershell` (default Ask). The approval shows the exact script and the time limit; "Always" covers
  only that exact script (the remembered key carries its SHA-256).
- A session that read others' text (tainted) is always asked, even when the rule is Allow.
- Runs as the user without elevation: the tool never asks for administrator rights, and it refuses to run when
  Dictator itself is elevated (a child would inherit the admin token).
- Windows PowerShell 5.1, -NoProfile -NonInteractive, the script from a temp .ps1 (UTF-8 with BOM) so long scripts
  don't hit the command-line limit; stdout/stderr forced to UTF-8; whole process tree killed on timeout.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..contracts import ConfirmRequest, ConfirmResult
from . import l10n
from .policy import WindowsPermissions
from .winutil import is_elevated

SCRIPT_LIMIT = 20_000
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 600
STDOUT_LIMIT = 20_000
STDERR_LIMIT = 4_000

PRELUDE = ("$ProgressPreference = 'SilentlyContinue'\r\n"
           "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\r\n"
           "$OutputEncoding = [System.Text.Encoding]::UTF8\r\n")

TOOL = {
    "name": "run_powershell",
    "description": (
        "Run a PowerShell script on the user's Windows PC, in their desktop session, as the user (never as "
        "administrator; the tool can't elevate). Use it for what your own shell can't reach (the interactive desktop "
        "from docker mode, Windows settings, installed apps). The user sees the exact script and approves it unless "
        "they set it to Allow. Windows PowerShell 5.1; output is UTF-8, stdout capped at 20,000 and stderr at 4,000 "
        "characters. Ask the user before anything that deletes, sends, buys or publishes."),
    "inputSchema": {"type": "object", "properties": {
        "script": {"type": "string", "maxLength": SCRIPT_LIMIT, "description": "The PowerShell code."},
        "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": MAX_TIMEOUT,
                            "description": f"Time limit, default {DEFAULT_TIMEOUT}."},
    }, "required": ["script"]},
    "annotations": {"readOnlyHint": False, "destructiveHint": True},
}


class PowerShellError(Exception):
    pass


Confirm = Callable[[ConfirmRequest], Awaitable[ConfirmResult]]
Runner = Callable[[str, int], Awaitable[dict[str, Any]]]


def validate(args: dict[str, Any]) -> tuple[str, int]:
    script = args.get("script")
    if not isinstance(script, str) or not script.strip():
        raise PowerShellError("script is required")
    if len(script) > SCRIPT_LIMIT:
        raise PowerShellError(f"script is longer than {SCRIPT_LIMIT} characters")
    if "\x00" in script:
        raise PowerShellError("script must be text")
    raw = args.get("timeout_seconds", DEFAULT_TIMEOUT)
    if raw in (None, ""):
        raw = DEFAULT_TIMEOUT
    try:
        timeout = int(raw) if not isinstance(raw, bool) and float(raw) == int(float(raw)) else -1
    except (TypeError, ValueError):
        timeout = -1
    if not 1 <= timeout <= MAX_TIMEOUT:
        raise PowerShellError(f"timeout_seconds must be a whole number from 1 to {MAX_TIMEOUT}")
    return script, timeout


def script_key(script: str) -> str:
    return "powershell\x1f" + hashlib.sha256(script.encode("utf-8")).hexdigest()


async def _kill_and_reap(proc: asyncio.subprocess.Process) -> None:
    """Kill the script's process tree and wait for it, so its pipes close cleanly."""
    await asyncio.to_thread(_kill_tree, proc.pid)
    try:
        await asyncio.wait_for(proc.wait(), 5)
    except TimeoutError:
        pass


def _kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _cap(text: str, limit: int) -> tuple[str, bool]:
    text = text.rstrip()
    return (text[:limit] + "\n[truncated]", True) if len(text) > limit else (text, False)


async def run_script(script: str, timeout: int) -> dict[str, Any]:
    """Run under Windows PowerShell as the current (non-elevated) user. Returns {exit_code, stdout, stderr}."""
    if sys.platform != "win32":
        raise PowerShellError("PowerShell runs only on Windows")
    folder = Path(tempfile.gettempdir()) / "Dictator-ps"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}.ps1"
    path.write_bytes(b"\xef\xbb\xbf" + (PRELUDE + script).encode("utf-8"))
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        proc = await asyncio.create_subprocess_exec(
            str(exe), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(path),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            cwd=str(Path.home()), creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.CancelledError:      # the user pressed Esc twice (or the turn was stopped): kill it too
            await asyncio.shield(_kill_and_reap(proc))
            raise
        except TimeoutError:
            await asyncio.to_thread(_kill_tree, proc.pid)
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except TimeoutError:
                pass
            raise PowerShellError(f"the script didn't finish in {timeout} s and was stopped") from None
    finally:
        for cleanup in (path.unlink, folder.rmdir):   # rmdir only succeeds when no other script is running
            try:
                cleanup()
            except OSError:
                pass
    stdout, cut_out = _cap(out.decode("utf-8", errors="replace"), STDOUT_LIMIT)
    stderr, cut_err = _cap(err.decode("utf-8", errors="replace"), STDERR_LIMIT)
    result: dict[str, Any] = {"exit_code": proc.returncode, "stdout": stdout}
    if stderr:
        result["stderr"] = stderr
    if cut_out or cut_err:
        result["truncated"] = True
    return result


@dataclass
class PowerShellTool:
    permissions: Callable[[], WindowsPermissions | None]
    confirm: Confirm
    runner: Runner = run_script
    elevated: Callable[[], bool] = is_elevated
    log: Callable[[str], None] = lambda message: None

    async def call(self, args: dict[str, Any], *, chat: str | None = None, tainted: bool = False,
                   halted: Callable[[], str | None] | None = None) -> dict[str, Any]:
        """`halted()`: why the run may no longer act (the user stopped or paused it), checked once approved."""
        perms = self.permissions()
        if perms is None or not perms.enabled:
            raise PowerShellError("Windows scripts are turned off in Dictator")
        rule = perms.rule("run_powershell")
        if rule == "deny":
            raise PowerShellError("the user does not allow run_powershell in Dictator")
        script, timeout = validate(args)
        if self.elevated():
            raise PowerShellError("Dictator is running as administrator, so run_powershell is off: it only runs "
                                  "scripts without elevation. Ask the user to start Dictator normally.")
        if rule == "confirm" or tainted:
            self.log("run_powershell: asking the user")
            text = (f"{l10n.tr('desc.run_powershell')}\n\n{script}\n\n"
                    f"{l10n.tr('timeout')}: {timeout} s")
            result = await self.confirm(ConfirmRequest(
                kind="powershell", title=l10n.tr("script.run_powershell"), text=text, key=script_key(script),
                allow_always=not tainted, remote_ok=True, chat=chat))
            if result.answer != "approved":
                raise PowerShellError("The user declined this request.")
            if halted is not None and (reason := halted()):    # stopped or paused while the approval waited
                raise PowerShellError(reason)
        self.log(f"run_powershell running ({len(script)} chars, {timeout} s)")
        result = await self.runner(script, timeout)
        self.log(f"run_powershell ← exit {result.get('exit_code')}")
        return result
