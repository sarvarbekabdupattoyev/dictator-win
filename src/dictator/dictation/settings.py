"""Dictation settings: `state/dictation.json` (port of DictationSettings.swift + DictationSettingsDelta).

Pretty-printed, sorted keys, atomic write. Decoding is lenient per key: an invalid or missing value falls
back to its default; an unreadable file is set aside and defaults are used (core.jsonstore does that).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from .gesture import MODES, Configuration, effective_mode
from .shortcut import CANCEL_DEFAULT, CTRL_WIN, ShortcutBinding

ONBOARDING_STEPS = ("intro", "permissions", "speech", "tryIt", "ready")
HUD_POSITIONS = ("top", "bottom", "hidden")
HUD_PLACEMENTS = ("below",)                  # menuBar / notch don't exist on Windows
PROCESSING_LOOKS = ("flow", "pulse", "sweep")
ENGINE_CHOICES = ("automatic", "whisper", "external", "native")   # = engine_plan.ENGINE_CHOICES
WHISPER_MODELS = ("auto", "tiny", "base", "small", "medium", "large-v3", "large-v3-turbo", "distil-large-v3")
WHISPER_DEVICES = ("auto", "cpu", "cuda")
APP_RULES = ("paste", "type", "copy")


@dataclass
class Onboarding:
    complete: bool = False
    step: str = "intro"
    relaunch_at: str | None = None
    resume_consumed: bool = False

    def to_json(self) -> dict[str, Any]:
        return {"complete": self.complete, "step": self.step, "relaunchAt": self.relaunch_at,
                "resumeConsumed": self.resume_consumed}

    @classmethod
    def from_json(cls, data: Any) -> Onboarding:
        d = cls()
        if not isinstance(data, dict):
            return d
        return cls(complete=_bool(data.get("complete"), d.complete),
                   step=_choice(data.get("step"), ONBOARDING_STEPS, d.step),
                   relaunch_at=_opt_str(data.get("relaunchAt")),
                   resume_consumed=_bool(data.get("resumeConsumed"), d.resume_consumed))


# JSON key -> attribute name
_KEYS = {
    "enabled": "enabled", "shortcut": "shortcut", "mode": "mode", "tapOrHold": "tap_or_hold", "cancel": "cancel",
    "engine": "engine", "locale": "locale", "whisperLanguages": "whisper_languages", "microphone": "microphone",
    "avoidBluetoothMicrophone": "avoid_bluetooth_microphone",
    "microphoneOnlyWhileDictating": "microphone_only_while_dictating", "sounds": "sounds",
    "soundVolume": "sound_volume", "hudPosition": "hud_position", "hudPlacement": "hud_placement",
    "processingLook": "processing_look", "restoreClipboard": "restore_clipboard", "copyOnly": "copy_only",
    "onboarding": "onboarding", "lastDetectedLanguage": "last_detected_language",
    "typeAsYouSpeak": "type_as_you_speak", "cleanUp": "clean_up", "muteOtherAudio": "mute_other_audio",
    "whisperModel": "whisper_model", "whisperDevice": "whisper_device", "livePreview": "live_preview",
    "appRules": "app_rules",
}


@dataclass
class DictationSettings:
    enabled: bool = False
    shortcut: ShortcutBinding = CTRL_WIN
    mode: str = "holdOrDoubleTap"
    tap_or_hold: bool = False
    cancel: ShortcutBinding = CANCEL_DEFAULT
    engine: str = "automatic"
    locale: str | None = None                       # None = Automatic (BCP-47 / ISO 639-1)
    whisper_languages: list[str] = field(default_factory=list)
    microphone: str | None = None                   # MMDevice endpoint ID; None = system default
    avoid_bluetooth_microphone: bool = True
    microphone_only_while_dictating: bool = True    # = releaseMicrophoneWhileIdle (cold mic)
    sounds: bool = True
    sound_volume: float = 0.5
    hud_position: str = "top"
    hud_placement: str = "below"
    processing_look: str = "flow"
    restore_clipboard: bool = True
    copy_only: bool = False
    onboarding: Onboarding = field(default_factory=Onboarding)
    last_detected_language: str | None = None
    type_as_you_speak: bool | None = None           # nil ⇒ true; Whisper isn't live, kept for parity
    clean_up: bool = False
    mute_other_audio: bool = False
    # Windows additions
    whisper_model: str = "auto"                     # auto: large-v3-turbo on CUDA, small on CPU
    whisper_device: str = "auto"                    # auto: CUDA when available, else CPU int8
    live_preview: bool = True                       # re-transcribe while talking to fill the live pill
    app_rules: dict[str, str] = field(default_factory=dict)   # exe -> paste | type | copy

    @property
    def types_as_you_speak(self) -> bool:
        return self.type_as_you_speak if self.type_as_you_speak is not None else True

    @property
    def types_live(self) -> bool:
        return self.types_as_you_speak and not self.clean_up

    @property
    def effective_mode(self) -> str:
        return effective_mode(self.mode, self.shortcut)

    @property
    def gesture_configuration(self) -> Configuration:
        return Configuration(binding=self.shortcut, mode=self.effective_mode, tap_or_hold=self.tap_or_hold,
                             cancel=self.cancel)

    # --- JSON ---
    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, attr in _KEYS.items():
            value = getattr(self, attr)
            if isinstance(value, (ShortcutBinding, Onboarding)):
                value = value.to_json()
            out[key] = value
        return out

    @classmethod
    def from_json(cls, data: Any) -> DictationSettings:
        d = cls()
        if not isinstance(data, dict):
            return d

        def binding(key: str, default: ShortcutBinding) -> ShortcutBinding:
            try:
                b = ShortcutBinding.from_json(data[key])
                return default if b.is_empty else b
            except (KeyError, ValueError, TypeError):
                return default
        volume = data.get("soundVolume")
        volume = d.sound_volume if isinstance(volume, bool) or not isinstance(volume, (int, float)) else float(volume)
        langs = data.get("whisperLanguages")
        rules = data.get("appRules")
        return cls(
            enabled=_bool(data.get("enabled"), d.enabled),
            shortcut=binding("shortcut", d.shortcut),
            mode=_choice(data.get("mode"), MODES, d.mode),
            tap_or_hold=_bool(data.get("tapOrHold"), d.tap_or_hold),
            cancel=binding("cancel", d.cancel),
            engine=_choice(data.get("engine"), ENGINE_CHOICES, d.engine),
            locale=_opt_str(data.get("locale")),
            whisper_languages=[x for x in langs if isinstance(x, str) and x] if isinstance(langs, list) else [],
            microphone=_opt_str(data.get("microphone")),
            avoid_bluetooth_microphone=_bool(data.get("avoidBluetoothMicrophone"), d.avoid_bluetooth_microphone),
            microphone_only_while_dictating=_bool(data.get("microphoneOnlyWhileDictating"),
                                                  d.microphone_only_while_dictating),
            sounds=_bool(data.get("sounds"), d.sounds),
            sound_volume=min(max(volume, 0.0), 1.0),
            hud_position=_choice(data.get("hudPosition"), HUD_POSITIONS, d.hud_position),
            hud_placement=_choice(data.get("hudPlacement"), HUD_PLACEMENTS, d.hud_placement),
            processing_look=_choice(data.get("processingLook"), PROCESSING_LOOKS, d.processing_look),
            restore_clipboard=_bool(data.get("restoreClipboard"), d.restore_clipboard),
            copy_only=_bool(data.get("copyOnly"), d.copy_only),
            onboarding=Onboarding.from_json(data.get("onboarding")),
            last_detected_language=_opt_str(data.get("lastDetectedLanguage")),
            type_as_you_speak=data.get("typeAsYouSpeak") if isinstance(data.get("typeAsYouSpeak"), bool) else None,
            clean_up=_bool(data.get("cleanUp"), d.clean_up),
            mute_other_audio=_bool(data.get("muteOtherAudio"), d.mute_other_audio),
            whisper_model=_choice(data.get("whisperModel"), WHISPER_MODELS, d.whisper_model),
            whisper_device=_choice(data.get("whisperDevice"), WHISPER_DEVICES, d.whisper_device),
            live_preview=_bool(data.get("livePreview"), d.live_preview),
            app_rules={str(k).lower(): v for k, v in rules.items() if v in APP_RULES} if isinstance(rules, dict) else {},
        )

    def updated(self, **changes: Any) -> DictationSettings:
        """Copy with changes; accepts attribute names or JSON keys; values are re-validated through JSON."""
        data = self.to_json()
        for key, value in changes.items():
            json_key = next((k for k, a in _KEYS.items() if a == key), key)
            if json_key not in _KEYS:
                raise KeyError(f"unknown dictation setting {key!r}")
            if isinstance(value, (ShortcutBinding, Onboarding)):
                value = value.to_json()
            data[json_key] = value
        return DictationSettings.from_json(data)


def _bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _choice(value: Any, choices: tuple[str, ...], default: str) -> str:
    return value if isinstance(value, str) and value in choices else default


def _opt_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def load(path: Path) -> DictationSettings:
    from dictator.core.jsonstore import load_json
    return DictationSettings.from_json(load_json(path, dict))


def save(path: Path, settings: DictationSettings) -> None:
    from dictator.core.jsonstore import atomic_write_bytes
    data = json.dumps(settings.to_json(), indent=2, sort_keys=True, ensure_ascii=False).encode()
    atomic_write_bytes(path, data)


@dataclass(frozen=True)
class SettingsDelta:
    """Which parts must react to a settings change (DictationSettingsDelta)."""
    gesture: bool = False
    engine: bool = False
    microphone: bool = False
    session: bool = False
    hud: bool = False
    hud_hidden: bool = False

    @staticmethod
    def between(old: DictationSettings, new: DictationSettings) -> SettingsDelta:
        def changed(*attrs: str) -> bool:
            return any(getattr(old, a) != getattr(new, a) for a in attrs)
        return SettingsDelta(
            gesture=changed("shortcut", "mode", "tap_or_hold", "cancel", "enabled"),
            engine=changed("engine", "locale", "whisper_languages", "whisper_model", "whisper_device"),
            microphone=changed("microphone", "avoid_bluetooth_microphone", "microphone_only_while_dictating"),
            session=changed("microphone_only_while_dictating", "sounds"),
            hud=changed("hud_position", "hud_placement", "processing_look"),
            hud_hidden=old.hud_position != "hidden" and new.hud_position == "hidden",
        )


__all__ = ["DictationSettings", "Onboarding", "SettingsDelta", "fields", "load", "replace", "save"]
