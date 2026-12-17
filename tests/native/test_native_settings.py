"""dictator.native.settings: state/native.json switches."""
from __future__ import annotations

import json

import pytest

from dictator.contracts import NATIVE_CAPABILITIES
from dictator.native.settings import NativeSettings, SettingsStore


def test_defaults_are_off_with_every_capability_auto(tmp_path):
    s = SettingsStore(tmp_path / "native.json").settings
    assert s.enabled is False and not s.wanted
    assert dict(s.modes) == {cap: "auto" for cap in NATIVE_CAPABILITIES}
    assert all(s.mode(cap) == "off" for cap in NATIVE_CAPABILITIES)    # off as a whole
    with pytest.raises(ValueError):
        s.mode("telepathy")


def test_lenient_decoding_per_key():
    s = NativeSettings.from_json({"enabled": "yes", "capabilities": {"hook": "on", "audio": "maybe", "uia": 3}})
    assert s.enabled is False
    assert s.modes["hook"] == "on" and s.modes["audio"] == "auto" and s.modes["uia"] == "auto"
    assert NativeSettings.from_json([1]) == NativeSettings()
    assert NativeSettings.from_json({"capabilities": "x"}).modes["hook"] == "auto"


def test_update_saves_and_keeps_unknown_keys(tmp_path):
    path = tmp_path / "native.json"
    path.write_text(json.dumps({"enabled": False, "future": 1, "capabilities": {"gpu": "on"}}), encoding="utf-8")
    store = SettingsStore(path)
    s = store.update(enabled=True, hook="off", whisper="on")
    assert s.enabled and s.mode("hook") == "off" and s.mode("whisper") == "on" and s.mode("audio") == "auto"
    assert s.wanted
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["future"] == 1 and on_disk["capabilities"]["gpu"] == "on"
    assert on_disk["capabilities"]["hook"] == "off" and on_disk["enabled"] is True
    assert SettingsStore(path).settings == s


def test_update_refuses_unknown_names(tmp_path):
    store = SettingsStore(tmp_path / "native.json")
    with pytest.raises(ValueError):
        store.update(telepathy="on")
    with pytest.raises(ValueError):
        store.update(hook="sometimes")
    assert not (tmp_path / "native.json").exists()


def test_all_capabilities_off_means_not_wanted(tmp_path):
    store = SettingsStore(tmp_path / "native.json")
    s = store.update(enabled=True, **{cap: "off" for cap in NATIVE_CAPABILITIES})
    assert not s.wanted
