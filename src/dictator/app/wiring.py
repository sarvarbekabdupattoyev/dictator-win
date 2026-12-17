"""Builds a Harness with every area that is available (composition root wiring).

Order matters only where a part reads another at install time: proxy first (runtime needs its port and
tokens), then runtime + link + turns, then the areas that register tool services and hooks, then the API.
An area that fails to import or install is logged and skipped, so the app still starts without it.
"""
from __future__ import annotations

import importlib

from ..core.harness import Harness

AREAS = [
    # (module, label) - each exposes install(harness)
    ("dictator.memory", "memory"),
    ("dictator.automation", "automation"),
    ("dictator.tools", "tools"),
    ("dictator.telegram", "telegram"),
    ("dictator.telegram.bot", "bot"),
    ("dictator.native", "native"),        # before winctl and dictation: they ask it use(...)
    ("dictator.winctl", "winctl"),
    ("dictator.dictation", "dictation"),
    ("dictator.packs", "packs"),
]


def _install_area(harness: Harness, module: str, label: str) -> bool:
    try:
        mod = importlib.import_module(module)
    except Exception as e:  # noqa: BLE001 - an area missing or broken must not stop the app
        harness.log("wiring", f"{label}: not available ({e.__class__.__name__}: {e})")
        return False
    install = getattr(mod, "install", None)
    if install is None:
        harness.log("wiring", f"{label}: no install() yet")
        return False
    try:
        install(harness)
        return True
    except Exception as e:  # noqa: BLE001
        harness.log("wiring", f"{label}: install failed: {e!r}")
        return False


def build_harness(mode: str | None = None, headless: bool = False, harness: Harness | None = None) -> Harness:
    h = harness or Harness()
    if mode and mode != h.config.runMode:
        h.config_store.set(runMode=mode)
    h.components["headless"] = headless

    _install_area(h, "dictator.proxy", "proxy")

    from ..agent.link import HermesLink

    if h.config.runMode == "docker":
        from ..agent.docker_runtime import DockerRuntime

        runtime = DockerRuntime(h)
    else:
        from ..agent.native import NativeRuntime

        runtime = NativeRuntime(h)
    h.components["runtime"] = runtime
    h.components["guest_files"] = runtime.guest_files
    link = HermesLink(runtime.endpoint)

    from ..api import turns as turns_mod

    turns_mod.install(h, link)

    for module, label in AREAS:
        _install_area(h, module, label)

    from ..api import server
    from . import setup

    setup.install(h)
    server.install(h)
    if not headless:                       # the desktop app checks GitHub Releases; CLIs and Setup's steps don't
        _install_area(h, "dictator.update", "update")
    return h
