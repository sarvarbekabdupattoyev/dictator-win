"""Per-action rules for the Windows control surface (port of MacPermissions).

`windows-permissions.json` in the state folder:
    {"enabled": true, "scripts": {"<name>": "allow|confirm|deny"}, "dataDrives": false,
     "pauseOnInput": true, "instantCommands": true}

Rules use upstream's stored values (the UI shows them as Allow / Ask / Never). Unknown names and a disabled
surface resolve to "deny". `scripts` also holds the rules of run_powershell and the desktop control tools, so
the CLI (`agent-harness host set <name> <rule>`) and the settings page treat them all alike.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.jsonstore import atomic_write_json, load_json

RULES = ("allow", "confirm", "deny")

# Upstream defaults for the six fixed scripts, plus the Windows-only tools.
DEFAULT_RULES: dict[str, str] = {
    "show_notification": "allow",
    "set_volume": "allow",
    "add_reminder": "confirm",
    "create_note": "confirm",
    "today_events": "confirm",
    "open_link": "confirm",
    "run_powershell": "confirm",
    # Looking at apps runs freely; acting asks once per app session (plugins/mac-apps.md).
    "inspect_windows_apps": "allow",
    "operate_windows_apps": "confirm",
}

FILE_NAME = "windows-permissions.json"


@dataclass
class WindowsPermissions:
    enabled: bool = True
    scripts: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_RULES))
    data_drives: bool = False   # also allow fixed non-system drives (D:\ ...) for file fetches
    pause_on_input: bool = True  # the user's own mouse or keyboard pauses the agent's run (Esc twice always stops)
    instant_commands: bool = True  # "scroll down", "next tab", "open Notepad" run without the model (instant.py)

    def rule(self, name: str) -> str:
        rule = self.scripts.get(name)
        if not self.enabled or rule not in RULES:
            return "deny"
        return rule

    # --- JSON ---
    @classmethod
    def from_json(cls, obj: Any) -> WindowsPermissions:
        perms = cls()
        if not isinstance(obj, dict):
            return perms
        if isinstance(obj.get("enabled"), bool):
            perms.enabled = obj["enabled"]
        if isinstance(obj.get("dataDrives"), bool):
            perms.data_drives = obj["dataDrives"]
        if isinstance(obj.get("pauseOnInput"), bool):
            perms.pause_on_input = obj["pauseOnInput"]
        if isinstance(obj.get("instantCommands"), bool):
            perms.instant_commands = obj["instantCommands"]
        scripts = obj.get("scripts")
        if isinstance(scripts, dict):
            for name, rule in scripts.items():
                if name in perms.scripts and rule in RULES:
                    perms.scripts[name] = rule
        return perms

    def to_json(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "scripts": dict(self.scripts), "dataDrives": self.data_drives,
                "pauseOnInput": self.pause_on_input, "instantCommands": self.instant_commands}

    # --- CLI operations (agent-harness host ...) ---
    def apply(self, args: list[str]) -> None:
        verb = args[0] if args else ""
        if verb == "set":
            if len(args) != 3 or args[1] not in self.scripts or args[2] not in RULES:
                names = "|".join(sorted(self.scripts))
                raise ValueError(f"usage: host set <{names}> <allow|confirm|deny>")
            self.scripts[args[1]] = args[2]
        elif verb == "enable":
            self.enabled = True
        elif verb == "disable":
            self.enabled = False
        elif verb == "reset":
            fresh = WindowsPermissions()
            self.enabled, self.scripts, self.data_drives = fresh.enabled, fresh.scripts, fresh.data_drives
            self.pause_on_input, self.instant_commands = fresh.pause_on_input, fresh.instant_commands
        else:
            raise ValueError("usage: host show|set|enable|disable|reset")

    @property
    def summary(self) -> str:
        lines = [f"Windows scripts for the agent: {'enabled' if self.enabled else 'disabled'}"]
        for name in DEFAULT_RULES:
            lines.append(f"  {name:<22} {self.scripts.get(name, 'deny')}")
        return "\n".join(lines)


def loosens(old: str, new: str) -> bool:
    """True when `new` is a looser rule than `old` (deny < confirm < allow); such changes need on-screen approval."""
    order = {"deny": 0, "confirm": 1, "allow": 2}
    return order.get(new, 0) > order.get(old, 0)


class PermissionStore:
    """Load/save with a lock. (Integrity sealing lives in core once it exists; this file is chmod-equivalent
    private because it sits in the per-user %LOCALAPPDATA% folder.)"""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()

    def load(self) -> WindowsPermissions:
        with self._lock:
            return WindowsPermissions.from_json(load_json(self.path, dict))

    def save(self, perms: WindowsPermissions) -> None:
        with self._lock:
            atomic_write_json(self.path, perms.to_json())

    def change(self, fn) -> WindowsPermissions:
        with self._lock:
            perms = self.load()
            fn(perms)
            self.save(perms)
            return perms
