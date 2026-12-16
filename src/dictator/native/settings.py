"""The native helper's switches: `state/native.json` (owned by dictator.native).

`enabled` turns the helper on or off as a whole (off until the rollout turns it on); each capability has its own
`auto | on | off`. `auto` and `on` both use the helper when it is ready and its hello lists the feature; `auto`
leaves room for a capability's own extra rule (e.g. Whisper picks the engine its benchmark showed faster), `on`
asks for the helper whenever it can be used. Decoding is lenient per key, like the other state files: a missing or
wrong value takes its default. Not sealed: these switches choose an implementation, they loosen no security rule.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from ..contracts import NATIVE_CAPABILITIES
from ..core.jsonstore import atomic_write_json, load_json

FILE_NAME = "native.json"
MODES = ("auto", "on", "off")


def _default_modes() -> Mapping[str, str]:
    return MappingProxyType({cap: "auto" for cap in NATIVE_CAPABILITIES})


@dataclass(frozen=True)
class NativeSettings:
    enabled: bool = False
    modes: Mapping[str, str] = field(default_factory=_default_modes)

    def mode(self, capability: str) -> str:
        if capability not in NATIVE_CAPABILITIES:
            raise ValueError(f"unknown native capability: {capability!r}")
        if not self.enabled:
            return "off"
        return self.modes.get(capability, "auto")

    @property
    def wanted(self) -> bool:
        """The helper should run: enabled and at least one capability not off."""
        return self.enabled and any(self.mode(cap) != "off" for cap in NATIVE_CAPABILITIES)

    def to_json(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "capabilities": dict(self.modes)}

    @classmethod
    def from_json(cls, data: Any) -> NativeSettings:
        if not isinstance(data, dict):
            return cls()
        enabled = data.get("enabled")
        raw = data.get("capabilities")
        raw = raw if isinstance(raw, dict) else {}
        modes = {cap: raw[cap] if raw.get(cap) in MODES else "auto" for cap in NATIVE_CAPABILITIES}
        return cls(enabled=enabled if isinstance(enabled, bool) else False, modes=MappingProxyType(modes))


class SettingsStore:
    """Thread-safe access to state/native.json; unknown keys in the file are kept."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self._settings: NativeSettings | None = None

    @property
    def settings(self) -> NativeSettings:
        with self._lock:
            if self._settings is None:
                self._settings = NativeSettings.from_json(load_json(self.path, dict))
            return self._settings

    def update(self, *, enabled: bool | None = None, **modes: str) -> NativeSettings:
        """Change the switches and save; ValueError for an unknown capability or mode."""
        for cap, mode in modes.items():
            if cap not in NATIVE_CAPABILITIES:
                raise ValueError(f"unknown native capability: {cap!r}")
            if mode not in MODES:
                raise ValueError(f"unknown mode {mode!r} (auto, on or off)")
        with self._lock:
            current = self.settings
            new = replace(current,
                          enabled=current.enabled if enabled is None else bool(enabled),
                          modes=MappingProxyType({**current.modes, **modes}))
            raw = load_json(self.path, dict)
            raw = raw if isinstance(raw, dict) else {}
            kept = raw.get("capabilities") if isinstance(raw.get("capabilities"), dict) else {}
            atomic_write_json(self.path, {**raw, "enabled": new.enabled,
                                          "capabilities": {**kept, **new.modes}})
            self._settings = new
            return new
