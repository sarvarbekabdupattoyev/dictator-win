"""Dictation page: shortcut, mode, speech engine, languages, paste options, LLM clean-up, microphone and a test.

Uses harness.components["dictation"] (DictationService): settings / update_settings, start / stop, on_status,
check_microphone, record_shortcut, start_dictation / stop_dictation. Recording a new shortcut turns the hook's raw
key events into a binding with the package's ShortcutCapture.
"""
from __future__ import annotations

import sys
from html import escape
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core.harness import Harness
from .. import theme
from ..bridge import Bridge
from ..i18n import tr
from ..window import page_title
from .common import (
    alive,
    error_text,
    hint,
    muted_style,
    note_label,
    run_blocking,
    scrolled,
    show_note,
    unavailable,
)
from .native_engine import NativeEngineBox

MODES = ("holdOrDoubleTap", "hold", "tap", "doubleTap")
ENGINES = ("automatic", "whisper", "external", "native")
MODELS = ("auto", "tiny", "base", "small", "medium", "large-v3", "large-v3-turbo", "distil-large-v3")
DEVICES = ("auto", "cpu", "cuda")
HUD_POSITIONS = ("top", "bottom", "hidden")
LANGUAGES = (("uz", "O'zbekcha"), ("ru", "Русский"), ("en", "English"), ("kk", "Қазақша"), ("tg", "Тоҷикӣ"),
             ("ky", "Кыргызча"), ("tr", "Türkçe"))
DEFAULT_LANGUAGES = ["uz", "ru", "en"]
# Ready-made shortcuts (ShortcutBinding JSON); "record" captures any other one from the keyboard.
PRESETS = (
    ("Ctrl+Win", {"control": "either", "win": "either", "alt": None, "shift": None, "keyCode": None,
                  "keyLabel": "", "keys": "win-vk"}),
    ("Right Ctrl", {"control": "right", "win": None, "alt": None, "shift": None, "keyCode": None,
                    "keyLabel": "", "keys": "win-vk"}),
    ("Ctrl+Shift+Space", {"control": "either", "shift": "either", "win": None, "alt": None, "keyCode": 0x20,
                          "keyLabel": "Space", "keys": "win-vk"}),
    ("F9", {"control": None, "shift": None, "win": None, "alt": None, "keyCode": 0x78, "keyLabel": "F9",
            "keys": "win-vk"}),
)
RECORD_SECONDS = 10
LIVE_STATES = ("ready", "listening", "transcribing")


def _combo(values: tuple[str, ...], prefix: str) -> QComboBox:
    box = QComboBox()
    for v in values:
        box.addItem(tr(prefix + v), v)
    return box


def _select(box: QComboBox, value: Any) -> None:
    box.setCurrentIndex(max(0, box.findData(value)))


class DictationPage(QWidget):
    def __init__(self, h: Harness, bridge: Bridge, service: Any):
        super().__init__()
        self.h, self.bridge, self.service = h, bridge, service
        self._capture: Any = None
        self._held: set[int] = set()
        self._testing = False
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(page_title(tr("page.dictation")))
        lay.addWidget(hint(tr("dict.hint")))
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setStyleSheet("font-size: 15px; margin-top: 6px;")
        lay.addWidget(self.status)
        self.enabled = QCheckBox(tr("dict.enabled"))
        lay.addWidget(self.enabled)

        s = service.settings
        # shortcut + mode
        key_box = QGroupBox(tr("dict.shortcut.title"))
        kf = QFormLayout(key_box)
        srow = QHBoxLayout()
        self.shortcut = QLabel()
        self.shortcut.setStyleSheet("font-family: Consolas, monospace; font-size: 15px; font-weight: 600; "
                                    "padding: 3px 10px; border: 1px solid palette(mid); border-radius: 6px;")
        self.presets = QComboBox()
        self.presets.addItem(tr("dict.shortcut.preset"), None)
        for label, data in PRESETS:
            self.presets.addItem(label, data)
        self.presets.activated.connect(self.preset_chosen)
        self.record_btn = QPushButton(tr("dict.shortcut.record"))
        self.record_btn.clicked.connect(self.toggle_record)
        srow.addWidget(self.shortcut)
        srow.addWidget(self.presets)
        srow.addWidget(self.record_btn)
        srow.addStretch()
        self.record_note = QLabel()
        self.record_note.setWordWrap(True)
        self.record_note.setVisible(False)
        scol = QVBoxLayout()
        scol.addLayout(srow)
        scol.addWidget(self.record_note)
        kf.addRow(tr("dict.shortcut.label"), scol)
        self.mode = _combo(MODES, "dict.mode.")
        kf.addRow(tr("dict.mode"), self.mode)
        lay.addWidget(key_box)

        # engine + languages
        eng_box = QGroupBox(tr("dict.engine.title"))
        ef = QFormLayout(eng_box)
        self.engine = _combo(ENGINES, "dict.engine.")
        self.model = QComboBox()
        for m in MODELS:
            self.model.addItem(tr("dict.model.auto") if m == "auto" else m, m)
        self.device = _combo(DEVICES, "dict.device.")
        ef.addRow(tr("dict.engine"), self.engine)
        ef.addRow(tr("dict.model"), self.model)
        ef.addRow(tr("dict.device"), self.device)
        self.locale = QComboBox()
        self.locale.addItem(tr("dict.lang.auto"), None)
        for code, name in LANGUAGES:
            self.locale.addItem(name, code)
        ef.addRow(tr("dict.lang.main"), self.locale)
        # a grid, not one row: seven switches side by side made the page wider than the window (cut-off text and a
        # horizontal scroll bar)
        lgrid = QGridLayout()
        lgrid.setHorizontalSpacing(18)
        lgrid.setVerticalSpacing(2)
        self.lang_checks: dict[str, QCheckBox] = {}
        for i, (code, name) in enumerate(LANGUAGES):
            cb = QCheckBox(name)
            self.lang_checks[code] = cb
            lgrid.addWidget(cb, i // 3, i % 3)
        lgrid.setColumnStretch(3, 1)
        lcol = QVBoxLayout()
        lcol.addLayout(lgrid)
        lcol.addWidget(hint(tr("dict.lang.hint")))
        ef.addRow(tr("dict.lang.extra"), lcol)
        lay.addWidget(eng_box)

        # paste + extras
        out_box = QGroupBox(tr("dict.paste.title"))
        ol = QVBoxLayout(out_box)
        self.restore_clipboard = QCheckBox(tr("dict.paste.restore"))
        self.copy_only = QCheckBox(tr("dict.paste.copy_only"))
        self.live_preview = QCheckBox(tr("dict.paste.live_preview"))
        self.sounds = QCheckBox(tr("dict.paste.sounds"))
        self.mute = QCheckBox(tr("dict.paste.mute"))
        self.clean_up = QCheckBox(tr("dict.cleanup"))
        for cb in (self.restore_clipboard, self.copy_only, self.live_preview, self.sounds, self.mute, self.clean_up):
            ol.addWidget(cb)
        ol.addWidget(hint(tr("dict.cleanup.hint")))
        hrow = QHBoxLayout()
        hrow.addWidget(QLabel(tr("dict.hud")))
        self.hud = _combo(HUD_POSITIONS, "dict.hud.")
        hrow.addWidget(self.hud)
        hrow.addStretch()
        ol.addLayout(hrow)
        lay.addWidget(out_box)

        native = h.components.get("native")
        if native is not None:
            lay.addWidget(NativeEngineBox(h, bridge, native))

        brow = QHBoxLayout()
        save = QPushButton(tr("btn.save"))
        save.clicked.connect(self.save)
        brow.addWidget(save)
        brow.addStretch()
        lay.addLayout(brow)
        self.note = note_label()
        lay.addWidget(self.note)

        # microphone + try it
        test_box = QGroupBox(tr("dict.test.title"))
        tl = QVBoxLayout(test_box)
        mrow = QHBoxLayout()
        self.mic_btn = QPushButton(tr("dict.mic.check"))
        self.mic_btn.clicked.connect(self.check_mic)
        mrow.addWidget(self.mic_btn)
        self.mic_note = QLabel()
        self.mic_note.setWordWrap(True)
        self.mic_note.setOpenExternalLinks(False)
        self.mic_note.linkActivated.connect(_open_uri)
        mrow.addWidget(self.mic_note, 1)
        tl.addLayout(mrow)
        tl.addWidget(hint(tr("dict.test.hint")))
        self.test_box = QPlainTextEdit()
        self.test_box.setPlaceholderText(tr("dict.test.placeholder"))
        self.test_box.setMaximumHeight(90)
        tl.addWidget(self.test_box)
        trow = QHBoxLayout()
        self.test_btn = QPushButton(tr("dict.test.start"))
        self.test_btn.clicked.connect(self.toggle_test)
        trow.addWidget(self.test_btn)
        trow.addStretch()
        tl.addLayout(trow)
        lay.addWidget(test_box)
        lay.addStretch()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scrolled(inner))

        self.load(s)
        self.enabled.toggled.connect(self.toggle_enabled)
        self._record_timer = QTimer(self, singleShot=True, interval=RECORD_SECONDS * 1000)
        self._record_timer.timeout.connect(lambda: self.stop_record(tr("dict.shortcut.timeout")))
        self._unsubscribe = service.on_status(lambda st: bridge.ui(lambda: self.show_status(st) if alive(self)
                                                                    else None))
        self.destroyed.connect(lambda *_, u=self._unsubscribe, svc=service: _cleanup(u, svc))
        theme.on_change(self, lambda _c: alive(self) and self.show_status(service.status))
        self.show_status(service.status)

    # --- settings ---
    def load(self, s: Any) -> None:
        self.enabled.blockSignals(True)
        self.enabled.setChecked(bool(s.enabled))
        self.enabled.blockSignals(False)
        self.shortcut.setText(s.shortcut.display or "—")
        _select(self.mode, s.mode)
        _select(self.engine, s.engine)
        _select(self.model, s.whisper_model)
        _select(self.device, s.whisper_device)
        locale = (s.locale or "").replace("_", "-").split("-")[0].lower() or None
        if locale and self.locale.findData(locale) < 0:
            self.locale.addItem(locale, locale)
        _select(self.locale, locale)
        chosen = [c.split("-")[0].lower() for c in s.whisper_languages] or DEFAULT_LANGUAGES
        for code, cb in self.lang_checks.items():
            cb.setChecked(code in chosen)
        self.restore_clipboard.setChecked(s.restore_clipboard)
        self.copy_only.setChecked(s.copy_only)
        self.live_preview.setChecked(s.live_preview)
        self.sounds.setChecked(s.sounds)
        self.mute.setChecked(s.mute_other_audio)
        self.clean_up.setChecked(s.clean_up)
        _select(self.hud, s.hud_position)

    def _changes(self) -> dict[str, Any]:
        return {
            "mode": self.mode.currentData(), "engine": self.engine.currentData(),
            "whisper_model": self.model.currentData(), "whisper_device": self.device.currentData(),
            "locale": self.locale.currentData(),
            "whisper_languages": [c for c, cb in self.lang_checks.items() if cb.isChecked()],
            "restore_clipboard": self.restore_clipboard.isChecked(), "copy_only": self.copy_only.isChecked(),
            "live_preview": self.live_preview.isChecked(), "sounds": self.sounds.isChecked(),
            "mute_other_audio": self.mute.isChecked(), "clean_up": self.clean_up.isChecked(),
            "hud_position": self.hud.currentData(),
        }

    def _update(self, note: str, **changes: Any) -> None:
        """update_settings can restart the hook / model worker: run it off the UI thread."""
        def done(result: Any) -> None:
            if isinstance(result, BaseException):
                show_note(self.note, error_text(result), False)
            else:
                self.load(result)
                if note:
                    show_note(self.note, note, True)
        run_blocking(self.bridge, self, lambda: self.service.update_settings(**changes), on_done=done)

    def save(self) -> None:
        changes = self._changes()
        self.h.log("settings", "dictation: " + ", ".join(f"{k}={v}" for k, v in changes.items()))
        self._update(tr("ui.saved"), **changes)

    def toggle_enabled(self, on: bool) -> None:
        def go() -> Any:
            s = self.service.update_settings(enabled=on)
            if on:
                self.service.start()
            else:
                self.service.stop()
            return s

        def done(result: Any) -> None:
            if isinstance(result, BaseException):
                show_note(self.note, error_text(result), False)
                self.load(self.service.settings)
            else:
                self.load(result)
                show_note(self.note, "")
        self.h.log("settings", f"dictation {'on' if on else 'off'}")
        run_blocking(self.bridge, self, go, on_done=done)

    def show_status(self, st: Any) -> None:
        line = getattr(st, "line", "") or tr("dict.state.off")
        detail = getattr(st, "detail", "")
        extra = []
        if getattr(st, "model", ""):
            extra.append(f"{st.model} · {st.device}" if getattr(st, "device", "") else st.model)
        if getattr(st, "languages", None):
            extra.append(", ".join(st.languages))
        text = f"<b>{escape(line)}</b>"
        if detail:
            text += f"<br><span style='color:#e03131'>{escape(detail)}</span>"
        if extra:
            text += f"<br><span style='{muted_style()}'>{escape(' · '.join(extra))}</span>"
        last = getattr(st, "last_text", "")
        if last:
            text += f"<br>{tr('dict.last')}: «{escape(last[:160])}»"
        self.status.setTextFormat(Qt.TextFormat.RichText)
        self.status.setText(text)
        live = getattr(st, "state", "off") in LIVE_STATES
        self.test_btn.setEnabled(live)
        listening = getattr(st, "state", "") == "listening"
        if self._testing and not listening and getattr(st, "state", "") != "transcribing":
            self._testing = False
        self.test_btn.setText(tr("dict.test.stop") if listening else tr("dict.test.start"))

    # --- shortcut ---
    def preset_chosen(self, index: int) -> None:
        data = self.presets.itemData(index)
        self.presets.setCurrentIndex(0)
        if data:
            self._update(tr("ui.saved"), shortcut=data)

    def toggle_record(self) -> None:
        if self._capture is not None:
            self.stop_record("")
            return
        if getattr(self.service.status, "state", "off") not in LIVE_STATES:
            self._record_note(tr("dict.shortcut.need_on"))
            return
        try:
            from ...dictation.shortcut import ShortcutCapture
        except Exception as e:  # noqa: BLE001
            self._record_note(error_text(e))
            return
        self._capture = ShortcutCapture()
        self._held.clear()
        self.service.record_shortcut(lambda raw: self.bridge.ui(lambda: self._raw(raw) if alive(self) else None))
        self.record_btn.setText(tr("dict.shortcut.cancel"))
        self._record_note(tr("dict.shortcut.recording"))
        self._record_timer.start()

    def _record_note(self, text: str) -> None:
        self.record_note.setText(text)
        self.record_note.setVisible(bool(text))

    def stop_record(self, message: str) -> None:
        self._record_timer.stop()
        self.service.record_shortcut(None)
        self._capture = None
        self.record_btn.setText(tr("dict.shortcut.record"))
        self._record_note(message)

    def _raw(self, raw: Any) -> None:
        cap = self._capture
        if cap is None:
            return
        if raw.kind == "flags":
            event = cap.flags_changed(raw.flags)
        elif raw.kind == "key" and raw.down:
            repeat = raw.code in self._held
            self._held.add(raw.code)
            event = cap.key_down(raw.code, repeat, None, raw.flags)
        else:
            if raw.kind == "key":
                self._held.discard(raw.code)
            return
        if event is None:
            return
        if event.kind == "held" and event.modifiers is not None:
            self._record_note(tr("dict.shortcut.holding", keys="+".join(event.modifiers.keycaps)))
        elif event.kind == "rejected":
            self._record_note(event.message)
        elif event.kind == "cancelled":
            self.stop_record(tr("dict.shortcut.cancelled"))
        elif event.kind == "captured" and event.binding is not None:
            binding = event.binding
            problem = None
            try:
                from ...dictation.shortcut import validation_error
                problem = validation_error(binding, "dictation", [self.service.settings.cancel])
            except Exception:  # noqa: BLE001
                pass
            if problem:
                self._record_note(problem)
                return
            self.stop_record(tr("dict.shortcut.recorded", keys=binding.display))
            self._update("", shortcut=binding)

    # --- microphone / test ---
    def check_mic(self) -> None:
        self.mic_btn.setEnabled(False)
        self.mic_note.setText(tr("dict.mic.checking"))

        def done(result: Any) -> None:
            self.mic_btn.setEnabled(True)
            if isinstance(result, BaseException):
                show_note(self.mic_note, error_text(result), False)
                return
            text = result.message
            if result.device:
                text += f" ({result.device}, {result.loudest_dbfs:.0f} dBFS)"
            if result.settings_uri:
                text += f" — <a href='{result.settings_uri}'>{tr('dict.mic.open_settings')}</a>"
            show_note(self.mic_note, text, bool(result.ok))
        run_blocking(self.bridge, self, self.service.check_microphone, on_done=done)

    def toggle_test(self) -> None:
        if getattr(self.service.status, "state", "") == "listening":
            self.service.stop_dictation()
            return
        self.test_box.setFocus(Qt.FocusReason.OtherFocusReason)
        self._testing = True
        self.service.start_dictation()


def _cleanup(unsubscribe: Any, service: Any) -> None:
    try:
        unsubscribe()
        service.record_shortcut(None)
    except Exception:  # noqa: BLE001
        pass


def _open_uri(uri: str) -> None:
    if sys.platform == "win32":
        import os

        os.startfile(uri)  # noqa: S606 - ms-settings: links from the microphone check


def build(h: Harness, bridge: Bridge) -> QWidget:
    service = h.components.get("dictation")
    if service is None:
        return unavailable(tr("page.dictation"))
    return DictationPage(h, bridge, service)
