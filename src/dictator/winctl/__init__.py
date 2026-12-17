"""winctl: the agent's hands on the Windows PC (study 07 §3, §5; study 06 §2.2).

`install(harness)` registers the `mac` and `macmcp` tool services and puts a `WinCtl` object at
`harness.components["winctl"]` for the app and CLIs (permissions, MCP servers, keep-awake, login item, toasts).
"""
from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..contracts import browser_download_dir
from . import l10n, login, toast
from .backends import WindowsScriptBackend
from .desktop import AppGate, DesktopControl
from .files import FileGate
from .instant import InstantCommands
from .interrupt import Interrupts
from .keepawake import KeepAwake
from .mcp_servers import MCPServers
from .policy import FILE_NAME, PermissionStore, WindowsPermissions
from .powershell import PowerShellTool
from .scripts import ScriptBroker
from .services import MacMCPService, MacService

if TYPE_CHECKING:
    from ..core.harness import Harness

__all__ = ["WinCtl", "install"]


@dataclass
class WinCtl:
    """What the app/CLI areas use (harness.components["winctl"])."""
    permissions: PermissionStore
    files: FileGate
    servers: MCPServers
    keep_awake: KeepAwake
    desktop: DesktopControl
    mac: MacService
    macmcp: MacMCPService
    login: Any = login
    toast: Any = toast
    interrupts: Interrupts | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def load_permissions(self) -> WindowsPermissions:
        return self.permissions.load()

    def forget_app_approvals(self) -> None:
        """Settings → Windows: "Forget apps the agent may use this session"."""
        if isinstance(self.desktop.gate, AppGate):
            self.desktop.gate.forget()


class _UnavailableDriver:
    """Desktop control off Windows (tests on other platforms, CI)."""

    def target(self, command: str, parsed: Any) -> None:
        from .desktop import DesktopError
        raise DesktopError("desktop control needs Windows")

    def run(self, command: str, parsed: Any, stdin: str | None, target: Any = None) -> dict[str, Any]:
        from .desktop import DesktopError
        raise DesktopError("desktop control needs Windows")

    def running(self, exe: str) -> bool:
        return False

    async def submit(self, fn: Any) -> Any:
        return fn()

    def close(self) -> None:
        pass


def install(harness: Harness) -> WinCtl:
    l10n.set_language_source(lambda: harness.config.language)
    log = lambda message: harness.log("windows", message)
    store = PermissionStore(harness.paths.state_file(FILE_NAME))

    def notify(key: str) -> None:
        """A Windows notification (off the event loop: WinRT can take a moment); failures only logged."""
        def show() -> None:
            try:
                toast.show(l10n.tr(key + ".title"), l10n.tr(key + ".text"))
            except Exception as e:  # noqa: BLE001
                log(f"toast {key}: {type(e).__name__}")
        if sys.platform == "win32":
            asyncio.get_running_loop().run_in_executor(None, show)

    def halt_helper() -> None:
        """Typing the native helper is doing for the agent stops before its next batch (input.halt)."""
        helper = harness.components.get("native")
        if helper is None or sys.platform != "win32":
            return

        def halt() -> None:
            try:            # never starts the helper: one that isn't running is typing nothing
                helper.call("input.halt", {}, timeout=2.0)
            except Exception as e:  # noqa: BLE001 - not running, or an older helper: the Python checks still hold
                log(f"input.halt: {type(e).__name__}")
        asyncio.get_running_loop().run_in_executor(None, halt)

    def stopped(keys: list[str]) -> None:
        halt_helper()
        turns = getattr(harness, "turns", None)
        cancel = getattr(turns, "cancel_session", None)
        for key in keys:
            if cancel is not None:
                task = asyncio.ensure_future(cancel(key))
                task.add_done_callback(lambda t: t.cancelled() or t.exception())   # retrieved: never "unhandled"
        notify("interrupt.stopped")

    def paused(keys: list[str]) -> None:
        halt_helper()
        notify("interrupt.paused")

    interrupts = Interrupts(pause_enabled=lambda: store.load().pause_on_input, on_stop=stopped, on_takeover=paused,
                            log=log)
    # the mouse leaving an approval just answered is not taking the PC back
    confirm = interrupts.quiet(harness.approvals.confirm)
    gate = FileGate(dictator_home=str(harness.paths.home), data_drives=lambda: store.load().data_drives)

    broker = ScriptBroker(permissions=store.load, backend=WindowsScriptBackend(confirm), confirm=confirm, log=log)
    powershell = PowerShellTool(permissions=store.load, confirm=confirm, log=log)
    if sys.platform == "win32":
        from .uia import set_native_source
        from .uia_native import NativeUIADriver
        # the helper answers every command but `launch` when its `uia` switch allows; Python's UIADriver is the
        # fallback. Helper snapshots hold their own refs, which the helper's act commands use (native_refs).
        driver: Any = NativeUIADriver(lambda: harness.components.get("native"), native_refs=True)
        set_native_source(lambda: harness.components.get("native"))
    else:
        driver = _UnavailableDriver()
    desktop = DesktopControl(driver=driver, permissions=store.load, confirm=confirm, log=log, remember=gate.remember)
    servers = MCPServers(harness.paths.state_file("mcp.json"), confirm=confirm, secret=harness.secrets.get, log=log,
                         remember=gate.remember, remembered_forget=harness.approvals.remembered.forget,
                         remember_downloads=lambda text: gate.remember(text, within=str(browser_download_dir())))
    mac = MacService(broker=broker, powershell=powershell, desktop=desktop, files=gate, confirm=confirm, log=log,
                     interrupts=interrupts)
    macmcp = MacMCPService(servers=servers, files=gate, confirm=confirm, log=log)
    harness.register_service(mac)
    harness.register_service(macmcp)

    keep_awake = KeepAwake(reason=lambda: l10n.tr("keepawake.reason"), log=log)
    winctl = WinCtl(permissions=store, files=gate, servers=servers, keep_awake=keep_awake, desktop=desktop, mac=mac,
                    macmcp=macmcp, interrupts=interrupts)
    harness.components["winctl"] = winctl
    harness.components["pc_files"] = gate          # contracts.PCFiles: PC files a Telegram send_file may stream
    harness.components["instant_commands"] = InstantCommands(
        desktop=desktop, permissions=store.load, lockdown=lambda: bool(harness.config.lockdown), log=log)

    from . import chrome

    prefs = chrome.ChromePrefs(harness.paths.state_file("chrome.json"))

    def chrome_token() -> str | None:
        try:
            return harness.secrets.get(chrome.TOKEN_SECRET)
        except Exception as e:  # noqa: BLE001 - without the token Chrome asks to allow the connection
            log(f"chrome: the extension token can't be read: {e}")
            return None

    servers.adapters[chrome.CHROME_ID] = chrome.adapter(prefs, chrome_token, log)

    class _Chrome:
        """harness.components["chrome"]: the user's Chrome as an MCP server (see winctl/chrome.py)."""

        installed = staticmethod(chrome.browser_installed)          # Chrome or Edge
        chrome_installed = staticmethod(chrome.chrome_installed)
        edge_installed = staticmethod(chrome.edge_installed)
        node = staticmethod(chrome.node_installed)
        extension_url = chrome.EXTENSION_URL
        group_name = chrome.GROUP_NAME
        modes = chrome.MODES

        def config(self):
            return servers.find(chrome.CHROME_ID)

        def enabled(self) -> bool:
            server = servers.find(chrome.CHROME_ID)
            return bool(server and server.enabled)

        def enable(self, on: bool = True):
            return chrome.enable(servers, on, prefs)

        async def enable_by_agent(self, chat=None):
            return await chrome.enable_by_agent(servers, chat, prefs)

        async def check(self) -> int:
            server = servers.find(chrome.CHROME_ID)
            if server is None:
                raise ValueError("Chrome is off")
            return len(await servers.tools(server))

        # --- which Chrome (Windows page) ---
        def mode(self) -> str:
            return prefs.mode

        def set_mode(self, mode: str) -> None:
            prefs.set_mode(mode)
            self._changed()

        def plan(self) -> chrome.Plan:
            return prefs.plan()

        def own(self) -> chrome.Plan | None:
            """The user's own browser with the Playwright Extension, if there is one."""
            return prefs.own()

        def own_failed(self) -> str:
            return prefs.own_failed

        def retry_own(self) -> None:
            """Try the user's own Chrome again (after it failed in this run of Dictator)."""
            prefs.own_failed = ""
            self._changed()

        def describe(self) -> str:
            return chrome.describe(prefs.plan())

        def has_token(self) -> bool:
            return bool(chrome_token())

        def set_token(self, value: str) -> None:
            value = (value or "").strip().strip('"')
            if "=" in value and value.split("=", 1)[0].strip() == chrome.TOKEN_ENV:   # pasted as NAME=value
                value = value.split("=", 1)[1].strip().strip('"')
            if not value or len(value) > 1000 or any(ch.isspace() or ord(ch) < 32 for ch in value):
                raise ValueError("that isn't the extension's token")
            harness.secrets.set(chrome.TOKEN_SECRET, value)
            log("chrome: extension token saved")
            self._changed()

        def clear_token(self) -> None:
            harness.secrets.delete(chrome.TOKEN_SECRET)
            log("chrome: extension token removed")
            self._changed()

        def sync(self) -> None:
            """Show the current plan in mcp.json (Plugins → Windows servers) and restart Chrome's processes."""
            try:
                chrome.sync(servers, prefs)
            except (OSError, ValueError) as e:
                log(f"chrome: {e}")

        def _changed(self) -> None:
            self.sync()
            servers.restart(chrome.CHROME_ID)

    harness.components["chrome"] = _Chrome()

    async def startup() -> None:
        harness.components["chrome"].sync()       # the Playwright Extension may have been installed meanwhile
        if sys.platform == "win32":
            try:
                if not toast.aumid_registered():
                    toast.register_aumid()
            except OSError as e:
                log(f"toast app id: {e}")
        if harness.config.keepAwake:
            keep_awake.start()

    async def shutdown() -> None:
        interrupts.close()
        keep_awake.stop()
        await servers.stop_all()
        driver.close()

    harness.on_startup(startup)
    harness.on_shutdown(shutdown)
    return winctl
