"""dictator.native: the supervisor of dictator-native.exe, the Rust helper (docs/NATIVE_HELPER.md).

`install(harness)` puts a `NativeHelper` at `harness.components["native"]` (`contracts.NativeHelperLike`). Other
areas use it only through that contract:

    helper = harness.components.get("native")
    if helper is not None and helper.use("hook"):
        helper.call("hook.start", {...}, timeout=2)       # NativeError -> fall back to the Python code
        helper.on("hook.input", on_input)
        helper.on_restart(lambda: helper.call("hook.set_policy", current_policy()))

The switches live in `state/native.json` (`enabled` + `auto | on | off` per capability); while `enabled` is off
(the default until the rollout turns it on) nothing starts and every `use()` is False.
"""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from .helper import CAPABILITY_FEATURES, NativeHelper, Timings
from .locate import find_exe
from .settings import FILE_NAME, NativeSettings, SettingsStore

if TYPE_CHECKING:
    from ..core.harness import Harness

__all__ = ["CAPABILITY_FEATURES", "NativeHelper", "NativeSettings", "SettingsStore", "Timings", "find_exe",
           "install"]


def install(harness: Harness) -> NativeHelper:
    store = SettingsStore(harness.paths.state_file(FILE_NAME))
    helper = NativeHelper(store, log=lambda message: harness.log("native", message))
    harness.components["native"] = helper

    async def start_if_wanted() -> None:
        if store.settings.wanted:
            helper.start()              # in the background: hello comes within 5 s, capabilities ask use()

    async def close() -> None:
        await asyncio.to_thread(helper.close)

    harness.on_startup(start_if_wanted)
    harness.on_shutdown(close)
    return helper
