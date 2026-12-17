import asyncio
import datetime as dt
import json

import pytest

from dictator.winctl import l10n
from dictator.winctl.policy import DEFAULT_RULES, PermissionStore, WindowsPermissions, loosens
from dictator.winctl.scripts import (
    BY_NAME,
    SCRIPTS,
    ScriptBroker,
    ScriptError,
    parse_local_datetime,
    validate_https_url,
)

from .conftest import FakeConfirm

NOW = dt.datetime(2026, 12, 2, 10, 0)


class FakeBackend:
    def __init__(self, output="done", delay=0.0, error=None):
        self.calls = []
        self.output, self.delay, self.error = output, delay, error

    async def run(self, name, values):
        self.calls.append((name, values))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.output


def broker(perms=None, backend=None, confirm=None, **kw):
    perms = perms if perms is not None else WindowsPermissions()
    return ScriptBroker(permissions=lambda: perms, backend=backend or FakeBackend(), confirm=confirm or FakeConfirm(),
                        now=lambda: NOW, **kw)


# --- validation (same limits and texts as upstream) ---

def test_tool_schemas_match_upstream_limits():
    tools = {s.name: s.tool for s in SCRIPTS}
    assert set(tools) == {"show_notification", "set_volume", "add_reminder", "create_note", "today_events", "open_link"}
    props = tools["show_notification"]["inputSchema"]["properties"]
    assert props["title"]["maxLength"] == 80 and props["text"]["maxLength"] == 300
    assert tools["set_volume"]["inputSchema"]["properties"]["level"] == {
        "type": "integer", "minimum": 0, "maximum": 100, "description": "Volume from 0 to 100."}
    assert tools["create_note"]["inputSchema"]["properties"]["text"]["maxLength"] == 8000
    assert tools["add_reminder"]["inputSchema"]["required"] == ["title"]
    assert tools["today_events"]["inputSchema"]["required"] == []
    assert all("Windows" in t["description"] or "PC" in t["description"] or "browser" in t["description"]
               for t in tools.values())


@pytest.mark.parametrize("params,error", [
    ({}, "title is required"),
    ({"title": "", "text": "x"}, "title is required"),
    ({"title": 5, "text": "x"}, "title must be text"),
    ({"title": "x" * 81, "text": "x"}, "title is longer than 80 characters"),
])
def test_text_validation(params, error):
    with pytest.raises(ScriptError, match=error):
        BY_NAME["show_notification"].arguments(params)


@pytest.mark.parametrize("raw,ok", [(0, 0), (100, 100), ("55", 55), (" 7 ", 7), (40.0, 40), (101, None), (-1, None),
                                    ("abc", None), (True, None), (3.5, None), ("1e2", None)])
def test_integer_validation(raw, ok):
    script = BY_NAME["set_volume"]
    if ok is None:
        with pytest.raises(ScriptError, match="level must be a whole number from 0 to 100"):
            script.arguments({"level": raw})
    else:
        assert script.arguments({"level": raw}) == {"level": ok}


@pytest.mark.parametrize("url", ["https://example.com", "https://a.b/c?d=e#f"])
def test_https_ok(url):
    assert validate_https_url(url) == url


@pytest.mark.parametrize("url", ["http://example.com", "https://", "file:///C:/x", "javascript:alert(1)",
                                 "https://ex ample.com", "https://e.com/\nx", "https://" + "a" * 2050 + ".com", 7])
def test_https_rejected(url):
    with pytest.raises(ScriptError, match="must be an https:// link"):
        validate_https_url(url)


def test_reminder_time_parsing():
    assert parse_local_datetime("2026-12-03 09:30", "remind_at", now=NOW) == dt.datetime(2026, 12, 3, 9, 30)
    assert parse_local_datetime("2026-12-03T09:30", "remind_at", now=NOW) == dt.datetime(2026, 12, 3, 9, 30)
    assert parse_local_datetime("18:05", "remind_at", now=NOW) == dt.datetime(2026, 12, 2, 18, 5)
    for bad in ("09:00", "2025-01-01 10:00", "2028-01-01 10:00", "25:00", "tomorrow", 5):
        with pytest.raises(ScriptError, match="remind_at must be a local time"):
            parse_local_datetime(bad, "remind_at", now=NOW)


def test_confirmation_text_lists_exact_values():
    values = BY_NAME["add_reminder"].arguments({"title": "Call Aziz", "remind_at": "11:15"}, now=NOW)
    text = BY_NAME["add_reminder"].confirmation_text(values)
    assert "title: Call Aziz" in text and "remind_at: 2026-12-02 11:15" in text and "notes" not in text


# --- broker ---

async def test_unknown_and_bad_params():
    b = broker()
    assert await b.call("rm_rf", {}) == (False, "unknown Windows script rm_rf")
    assert await b.call("set_volume", "[1]") == (False, "parameters must be a json object")
    assert await b.call("set_volume", "not json") == (False, "parameters must be a json object")


async def test_disabled_and_deny():
    perms = WindowsPermissions(enabled=False)
    assert await broker(perms).call("set_volume", {"level": 5}) == (False, "Windows scripts are turned off in Dictator")
    assert await ScriptBroker(lambda: None, FakeBackend(), FakeConfirm()).call("set_volume", {"level": 5}) == \
        (False, "Windows scripts are turned off in Dictator")
    perms = WindowsPermissions()
    perms.scripts["set_volume"] = "deny"
    assert await broker(perms).call("set_volume", {"level": 5}) == (False, "the user does not allow set_volume in Dictator")


async def test_allow_runs_without_asking():
    confirm, backend = FakeConfirm(), FakeBackend("volume 30")
    assert await broker(backend=backend, confirm=confirm).call("set_volume", {"level": "30"}) == (True, "volume 30")
    assert confirm.requests == [] and backend.calls == [("set_volume", {"level": 30})]


async def test_confirm_asks_with_exact_values_and_declines():
    confirm, backend = FakeConfirm("declined"), FakeBackend()
    ok, text = await broker(backend=backend, confirm=confirm).call("open_link", {"url": "https://example.com/a"},
                                                                    chat="local-1")
    assert (ok, text) == (False, "The user declined this request.")
    assert backend.calls == []
    req = confirm.requests[0]
    assert req.kind == "script" and req.remote_ok and req.chat == "local-1"
    assert req.title == l10n.tr("script.open_link", "en") == "Open a link"
    assert "url: https://example.com/a" in req.text
    assert req.remember_key() == "script\x1fopen_link"


async def test_validation_happens_before_asking():
    confirm = FakeConfirm()
    ok, text = await broker(confirm=confirm).call("open_link", {"url": "http://x.com"})
    assert not ok and "https" in text and confirm.requests == []


async def test_timeout_and_caps():
    ok, text = await broker(backend=FakeBackend(delay=1), timeout=0.05).call("set_volume", {"level": 1})
    assert (ok, text) == (False, "the script failed: timed out after 0s")
    ok, text = await broker(backend=FakeBackend(output="x" * 9000)).call("set_volume", {"level": 1})
    assert ok and len(text) == 8000
    ok, text = await broker(backend=FakeBackend(error=RuntimeError("e" * 900))).call("set_volume", {"level": 1})
    assert not ok and text.startswith("the script failed: ") and len(text) == len("the script failed: ") + 400


async def test_journal_lines():
    lines = []
    await broker(log=lines.append).call("set_volume", {"level": 3})
    assert lines == ["set_volume running", "set_volume ← ok"]


# --- policy ---

def test_defaults_match_upstream():
    perms = WindowsPermissions()
    assert {k: perms.rule(k) for k in ("show_notification", "set_volume", "add_reminder", "create_note",
                                        "today_events", "open_link")} == {
        "show_notification": "allow", "set_volume": "allow", "add_reminder": "confirm", "create_note": "confirm",
        "today_events": "confirm", "open_link": "confirm"}
    assert perms.rule("run_powershell") == "confirm"
    assert perms.rule("inspect_windows_apps") == "allow" and perms.rule("operate_windows_apps") == "confirm"
    assert perms.rule("nonexistent") == "deny"


def test_from_json_ignores_unknown_and_invalid(tmp_path):
    store = PermissionStore(tmp_path / "windows-permissions.json")
    store.path.write_text(json.dumps({"enabled": "yes", "scripts": {"set_volume": "deny", "open_link": "sure",
                                                                    "evil": "allow"}, "dataDrives": True}))
    perms = store.load()
    assert perms.enabled is True and perms.data_drives is True
    assert perms.scripts["set_volume"] == "deny" and perms.scripts["open_link"] == "confirm"
    assert "evil" not in perms.scripts
    store.change(lambda p: p.apply(["set", "open_link", "allow"]))
    assert json.loads(store.path.read_text())["scripts"]["open_link"] == "allow"


def test_the_agent_switches_default_on_and_round_trip(tmp_path):
    store = PermissionStore(tmp_path / "windows-permissions.json")
    perms = store.load()
    assert perms.pause_on_input is True and perms.instant_commands is True
    store.change(lambda p: (setattr(p, "pause_on_input", False), setattr(p, "instant_commands", False)))
    saved = json.loads(store.path.read_text())
    assert saved["pauseOnInput"] is False and saved["instantCommands"] is False
    perms = store.load()
    assert perms.pause_on_input is False and perms.instant_commands is False
    store.path.write_text(json.dumps({"pauseOnInput": "no", "instantCommands": 0}))
    perms = store.load()
    assert perms.pause_on_input is True and perms.instant_commands is True     # not booleans: the defaults


def test_cli_operations_and_summary():
    perms = WindowsPermissions()
    perms.apply(["disable"])
    assert perms.rule("set_volume") == "deny"
    perms.apply(["enable"])
    perms.apply(["set", "run_powershell", "allow"])
    assert perms.rule("run_powershell") == "allow"
    perms.apply(["reset"])
    assert perms.scripts == DEFAULT_RULES
    with pytest.raises(ValueError):
        perms.apply(["set", "nope", "allow"])
    with pytest.raises(ValueError):
        perms.apply(["set", "set_volume", "maybe"])
    assert "Windows scripts for the agent: enabled" in perms.summary


def test_loosens():
    assert loosens("deny", "confirm") and loosens("confirm", "allow") and not loosens("allow", "confirm")
    assert not loosens("confirm", "confirm")


def test_l10n_has_three_languages():
    for key in ("script.open_link", "file.give", "desktop.use_app", "keepawake.reason"):
        texts = {lang: l10n.tr(key, lang, app="X") for lang in ("uz", "en", "ru")}
        assert len(set(texts.values())) == 3
    assert l10n.tr("script.open_link", "uz") == "Havolani ochish"
    assert l10n.tr("unknown.key") == "unknown.key"
