"""The "Native engine" box of the Dictation page: the Rust helper's switch, status, Retry and per-capability modes.

Uses harness.components["native"] (NativeHelperLike): status / switches / configure / retry and the
`native.state` event. The box is not shown when the component is missing (an old install without the helper).
"""
from __future__ import annotations

from html import escape
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...contracts import NATIVE_CAPABILITIES, NATIVE_STATE_EVENT
from ...core.harness import Harness
from .. import theme
from ..bridge import Bridge
from ..i18n import tr
from .common import alive, error_text, hint, muted_style, note_label, run_blocking, show_note

MODES = ("auto", "on", "off")
STATE_COLOURS = {"ready": "#2f9e44", "starting": "#f08c00", "restarting": "#f08c00", "failed": "#e03131"}


class NativeEngineBox(QGroupBox):
    def __init__(self, h: Harness, bridge: Bridge, helper: Any):
        super().__init__(tr("native.title"))
        self.h, self.bridge, self.helper = h, bridge, helper
        lay = QVBoxLayout(self)
        lay.addWidget(hint(tr("native.hint")))
        self.enabled = QCheckBox(tr("native.enabled"))
        lay.addWidget(self.enabled)
        row = QHBoxLayout()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.RichText)
        self.retry_btn = QPushButton(tr("native.retry"))
        self.retry_btn.clicked.connect(self.retry)
        row.addWidget(self.status, 1)
        row.addWidget(self.retry_btn, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(row)

        self.fold = QToolButton()
        self.fold.setCheckable(True)
        self.fold.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.fold.setAutoRaise(True)
        self.fold.toggled.connect(self._fold)
        lay.addWidget(self.fold, 0, Qt.AlignmentFlag.AlignLeft)
        self.advanced = QWidget()
        form = QFormLayout(self.advanced)
        form.setContentsMargins(0, 0, 0, 0)
        self.modes: dict[str, QComboBox] = {}
        for cap in NATIVE_CAPABILITIES:
            box = QComboBox()
            for m in MODES:
                box.addItem(tr("native.mode." + m), m)
            box.activated.connect(lambda _i, c=cap: self.mode_chosen(c))
            self.modes[cap] = box
            form.addRow(tr("native.cap." + cap), box)
        form.addRow(hint(tr("native.advanced.hint")))
        lay.addWidget(self.advanced)
        self.note = note_label()
        lay.addWidget(self.note)
        self._fold(False)

        self.load()
        self.enabled.toggled.connect(self.toggle_enabled)
        self.show_status(helper.status())
        self._off = helper.on(NATIVE_STATE_EVENT, lambda st: bridge.ui(lambda: self.show_status(st)
                                                                       if alive(self) else None))
        self.destroyed.connect(lambda *_, off=self._off: off())
        theme.on_change(self, lambda _c: alive(self) and self.show_status(helper.status()))

    # --- fold ---
    def _fold(self, open_: bool) -> None:
        self.fold.setText(tr("native.advanced"))
        self.fold.setArrowType(Qt.ArrowType.DownArrow if open_ else Qt.ArrowType.RightArrow)
        self.advanced.setVisible(open_)

    # --- switches ---
    def load(self) -> None:
        sw = self.helper.switches()
        caps = sw.get("capabilities", {})
        self.enabled.blockSignals(True)
        self.enabled.setChecked(bool(sw.get("enabled")))
        self.enabled.blockSignals(False)
        for cap, box in self.modes.items():
            box.setCurrentIndex(max(0, box.findData(caps.get(cap, "auto"))))
            box.setEnabled(self.enabled.isChecked())

    def _configure(self, log: str, **changes: Any) -> None:
        self.h.log("settings", f"native: {log}")

        def done(result: Any) -> None:
            if isinstance(result, BaseException):
                show_note(self.note, error_text(result), False)
            else:
                show_note(self.note, "")
            self.load()
            self.show_status(self.helper.status())
        # configure() starts or stops the helper (it waits for the child): off the UI thread
        run_blocking(self.bridge, self, lambda: self.helper.configure(**changes), on_done=done)

    def toggle_enabled(self, on: bool) -> None:
        self._configure(f"enabled={on}", enabled=on)

    def mode_chosen(self, cap: str) -> None:
        mode = self.modes[cap].currentData()
        self._configure(f"{cap}={mode}", **{cap: mode})

    def retry(self) -> None:
        self.h.log("settings", "native: retry")
        run_blocking(self.bridge, self, self.helper.retry, on_done=lambda _r: self.show_status(self.helper.status()))

    # --- status ---
    def show_status(self, st: Any) -> None:
        state = getattr(st, "state", "off")
        wanted = self.enabled.isChecked()
        label = tr("native.state." + (state if wanted or state != "off" else "disabled"))
        colour = STATE_COLOURS.get(state, "gray")
        text = f"<span style='color:{colour}'>●</span> <b>{escape(label)}</b>"
        version = getattr(st, "version", "")
        if version and state in ("ready", "restarting"):
            text += f" <span style='{muted_style()}'>v{escape(version)}</span>"
        error = getattr(st, "error", "")
        if error:
            text += f"<br><span style='color:#e03131'>{tr('native.error')}: {escape(error)}</span>"
        self.status.setText(text)
        self.retry_btn.setVisible(wanted and state == "failed")
        for box in self.modes.values():
            box.setEnabled(wanted)
