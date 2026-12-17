"""Windows control page: per-script Allow / Ask / Never, launch at login, keep awake, a test notification,
forgetting the apps the agent may operate this session, and which Chrome the agent uses (harness.components
["chrome"], winctl/chrome.py: the user's own Chrome through the Playwright Extension, else Dictator's profile or an
incognito-like window).

Uses harness.components["winctl"] (WinCtl): load_permissions / permissions.change, login, toast,
forget_app_approvals, keep_awake (with the config field `keepAwake`).
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core.harness import Harness
from .. import theme
from ..bridge import Bridge
from ..i18n import STRINGS, tr
from ..window import page_title
from .common import confirm, error_text, hint, note_label, run, run_blocking, scrolled, show_note, unavailable

RULES = ("allow", "confirm", "deny")
ORDER = {"deny": 0, "confirm": 1, "allow": 2}


def _script_title(name: str) -> str:
    key = f"win.script.{name}"
    return tr(key) if key in STRINGS else name.replace("_", " ")


class WindowsPage(QWidget):
    def __init__(self, h: Harness, bridge: Bridge, winctl: Any):
        super().__init__()
        self.h, self.bridge, self.winctl = h, bridge, winctl
        self._loading = False
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(page_title(tr("page.windows")))
        lay.addWidget(hint(tr("win.hint")))

        perm_box = QGroupBox(tr("win.perm.title"))
        pl = QVBoxLayout(perm_box)
        self.enabled = QCheckBox(tr("win.perm.enabled"))
        pl.addWidget(self.enabled)
        self.data_drives = QCheckBox(tr("win.perm.data_drives"))
        pl.addWidget(self.data_drives)
        self.grid = QGridLayout()
        self.grid.setColumnStretch(0, 1)
        pl.addLayout(self.grid)
        self.combos: dict[str, QComboBox] = {}
        prow = QHBoxLayout()
        save = QPushButton(tr("btn.save"))
        save.clicked.connect(self.save)
        reset = QPushButton(tr("win.perm.reset"))
        reset.clicked.connect(self.reset)
        prow.addWidget(save)
        prow.addWidget(reset)
        prow.addStretch()
        pl.addLayout(prow)
        self.perm_note = note_label()
        pl.addWidget(self.perm_note)
        lay.addWidget(perm_box)

        self.chrome = self.h.components.get("chrome")
        if self.chrome is not None:
            chrome_box = QGroupBox(tr("win.chrome.title"))
            cl = QVBoxLayout(chrome_box)
            cl.addWidget(hint(tr("win.chrome.hint")))
            self.chrome_on = QCheckBox(tr("win.chrome.enable"))
            self.chrome_on.setChecked(self.chrome.enabled())
            self.chrome_on.toggled.connect(self.toggle_chrome)
            cl.addWidget(self.chrome_on)
            mrow = QHBoxLayout()
            mrow.addWidget(QLabel(tr("win.chrome.mode")))
            self.chrome_mode = QComboBox()
            for mode in getattr(self.chrome, "modes", ()):
                self.chrome_mode.addItem(tr(f"win.chrome.mode.{mode}"), mode)
            self.chrome_mode.currentIndexChanged.connect(self.change_chrome_mode)
            mrow.addWidget(self.chrome_mode, 1)
            cl.addLayout(mrow)
            self.chrome_where = QLabel()
            self.chrome_where.setWordWrap(True)
            self.chrome_where.setTextFormat(Qt.TextFormat.PlainText)
            cl.addWidget(self.chrome_where)
            erow = QHBoxLayout()
            self.chrome_store = QPushButton(tr("win.chrome.store"))
            self.chrome_store.setToolTip(getattr(self.chrome, "extension_url", ""))
            self.chrome_store.clicked.connect(self.open_extension_store)
            self.chrome_retry = QPushButton(tr("win.chrome.retry"))
            self.chrome_retry.clicked.connect(self.retry_own_chrome)
            erow.addWidget(self.chrome_store)
            erow.addWidget(self.chrome_retry)
            erow.addStretch()
            cl.addLayout(erow)
            cl.addWidget(hint(tr("win.chrome.token.hint")))
            trow = QHBoxLayout()
            self.chrome_token = QLineEdit()
            self.chrome_token.setEchoMode(QLineEdit.EchoMode.Password)
            self.chrome_token.setPlaceholderText(tr("win.chrome.token.placeholder"))
            self.chrome_token.returnPressed.connect(self.save_chrome_token)
            self.chrome_token_save = QPushButton(tr("btn.save"))
            self.chrome_token_save.clicked.connect(self.save_chrome_token)
            self.chrome_token_clear = QPushButton(tr("win.chrome.token.clear"))
            self.chrome_token_clear.clicked.connect(self.clear_chrome_token)
            trow.addWidget(self.chrome_token, 1)
            trow.addWidget(self.chrome_token_save)
            trow.addWidget(self.chrome_token_clear)
            cl.addLayout(trow)
            crow = QHBoxLayout()
            self.chrome_test = QPushButton(tr("win.chrome.test"))
            self.chrome_test.clicked.connect(self.test_chrome)
            crow.addWidget(self.chrome_test)
            crow.addStretch()
            cl.addLayout(crow)
            self.chrome_note = note_label()
            cl.addWidget(self.chrome_note)
            lay.addWidget(chrome_box)
            self._chrome_state()

        acting_box = QGroupBox(tr("win.acting.title"))
        al = QVBoxLayout(acting_box)
        al.addWidget(hint(tr("win.acting.hint")))
        self.pause_on_input = QCheckBox(tr("win.acting.pause"))
        self.pause_on_input.toggled.connect(lambda on: self.toggle_switch("pause_on_input", on))
        al.addWidget(self.pause_on_input)
        self.instant_commands = QCheckBox(tr("win.acting.instant"))
        self.instant_commands.toggled.connect(lambda on: self.toggle_switch("instant_commands", on))
        al.addWidget(self.instant_commands)
        al.addWidget(hint(tr("win.acting.instant_hint")))
        self.acting_note = note_label()
        al.addWidget(self.acting_note)
        lay.addWidget(acting_box)

        locked_box = QGroupBox(tr("win.locked.title"))
        kl = QVBoxLayout(locked_box)
        kl.addWidget(hint(tr("win.locked.hint")))
        self.work_locked = QCheckBox(tr("win.locked.enable"))
        self.work_locked.toggled.connect(self.toggle_work_locked)
        kl.addWidget(self.work_locked)
        self.locked_checks = QLabel()
        self.locked_checks.setWordWrap(True)
        self.locked_checks.setTextFormat(Qt.TextFormat.RichText)
        kl.addWidget(self.locked_checks)
        lay.addWidget(locked_box)

        sys_box = QGroupBox(tr("win.system.title"))
        sl = QVBoxLayout(sys_box)
        self.login = QCheckBox(tr("win.login"))
        self.login.toggled.connect(self.toggle_login)
        sl.addWidget(self.login)
        self.login_note = QLabel()
        self.login_note.setWordWrap(True)
        self.login_note.setStyleSheet("color: #e67700; margin-left: 22px;")
        self.login_note.linkActivated.connect(lambda _l: self._open_startup())
        sl.addWidget(self.login_note)
        self.keep_awake = QCheckBox(tr("win.keep_awake"))
        self.keep_awake.toggled.connect(self.toggle_keep_awake)
        sl.addWidget(self.keep_awake)
        sl.addWidget(hint(tr("win.keep_awake.hint")))
        brow = QHBoxLayout()
        self.toast_btn = QPushButton(tr("win.toast.test"))
        self.toast_btn.clicked.connect(self.test_toast)
        forget = QPushButton(tr("win.forget_apps"))
        forget.clicked.connect(self.forget_apps)
        brow.addWidget(self.toast_btn)
        brow.addWidget(forget)
        brow.addStretch()
        sl.addLayout(brow)
        self.note = note_label()
        sl.addWidget(self.note)
        lay.addWidget(sys_box)
        lay.addStretch()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scrolled(inner))
        self.load()
        self.refresh_locked()
        # bypass or Lockdown switched elsewhere (they repaint through the theme signal): the checks follow
        theme.on_change(self, lambda _c: self.refresh_locked())

    # --- Chrome ---
    def _chrome_state(self) -> None:
        missing = []
        if not self.chrome.installed():
            missing.append("Google Chrome")
        if not self.chrome.node():
            missing.append("Node.js")
        if missing:
            show_note(self.chrome_note, tr("win.chrome.missing", what=", ".join(missing)), False)
        self.chrome_test.setEnabled(self.chrome.enabled() and not missing)
        self._chrome_where()

    def _chrome_where(self) -> None:
        """Which Chrome the agent uses now, and why (the mode, the extension, a failure in this run)."""
        if not hasattr(self.chrome, "plan"):
            for w in (self.chrome_mode, self.chrome_where, self.chrome_store, self.chrome_retry, self.chrome_token,
                      self.chrome_token_save, self.chrome_token_clear):
                w.hide()
            return
        mode = self.chrome.mode()
        self.chrome_mode.blockSignals(True)
        self.chrome_mode.setCurrentIndex(max(0, self.chrome_mode.findData(mode)))
        self.chrome_mode.blockSignals(False)
        plan, own = self.chrome.plan(), self.chrome.own()
        browser = "Microsoft Edge" if plan.browser == "msedge" else "Chrome"
        if plan.kind == "own":
            text = tr("win.chrome.where.own", browser=browser, profile=plan.profile, group=self.chrome.group_name)
        else:
            text = tr("win.chrome.where.incognito" if plan.kind == "incognito" else "win.chrome.where.profile",
                      browser=browser)
            if mode.startswith("auto"):
                if self.chrome.own_failed():
                    text += " " + tr("win.chrome.why.failed", error=self.chrome.own_failed()[:160])
                elif own is None:
                    text += " " + tr("win.chrome.why.no_extension")
        self.chrome_where.setText(text)
        auto = mode.startswith("auto")
        self.chrome_store.setVisible(auto and own is None)
        self.chrome_retry.setVisible(auto and bool(self.chrome.own_failed()))
        has = self.chrome.has_token()
        self.chrome_token.setPlaceholderText(tr("win.chrome.token.saved" if has else "win.chrome.token.placeholder"))
        self.chrome_token_clear.setEnabled(has)

    def change_chrome_mode(self, _index: int = 0) -> None:
        mode = self.chrome_mode.currentData()
        if not mode or mode == self.chrome.mode():
            return
        try:
            self.chrome.set_mode(mode)
        except Exception as e:  # noqa: BLE001
            show_note(self.chrome_note, error_text(e), False)
        self.h.log("winctl", f"Chrome mode {mode}")
        self._chrome_where()

    def open_extension_store(self) -> None:
        QDesktopServices.openUrl(QUrl(self.chrome.extension_url))
        show_note(self.chrome_note, tr("win.chrome.store.next"))

    def retry_own_chrome(self) -> None:
        self.chrome.retry_own()
        self._chrome_where()

    def save_chrome_token(self) -> None:
        value = self.chrome_token.text().strip()
        if not value:
            return
        try:
            self.chrome.set_token(value)
        except Exception as e:  # noqa: BLE001
            show_note(self.chrome_note, error_text(e), False)
            return
        self.chrome_token.clear()
        show_note(self.chrome_note, tr("win.chrome.token.ok"), True)
        self._chrome_where()

    def clear_chrome_token(self) -> None:
        try:
            self.chrome.clear_token()
        except Exception as e:  # noqa: BLE001
            show_note(self.chrome_note, error_text(e), False)
            return
        show_note(self.chrome_note, tr("win.chrome.token.cleared"))
        self._chrome_where()

    def toggle_chrome(self, on: bool) -> None:
        try:
            self.chrome.enable(on)
        except Exception as e:  # noqa: BLE001
            show_note(self.chrome_note, error_text(e), False)
            return
        self.h.log("winctl", f"Chrome for the agent {'on' if on else 'off'}")
        show_note(self.chrome_note, tr("win.chrome.on") if on else tr("win.chrome.off"), True if on else None)
        self._chrome_state()

    def test_chrome(self) -> None:
        self.chrome_test.setEnabled(False)
        show_note(self.chrome_note, tr("win.chrome.testing"))

        def done(result: Any) -> None:
            self.chrome_test.setEnabled(True)
            if isinstance(result, BaseException):
                show_note(self.chrome_note, tr("win.chrome.failed", error=error_text(result)), False)
            else:
                show_note(self.chrome_note, tr("win.chrome.ready", n=result), True)
            self._chrome_where()
        if hasattr(self.chrome, "sync"):
            self.chrome.sync()           # the extension may have been installed since the page opened
        run(self.bridge, self, self.chrome.check(), done)

    # --- permissions ---
    def load(self) -> None:
        self._loading = True
        try:
            try:
                perms = self.winctl.load_permissions()
            except Exception as e:  # noqa: BLE001
                show_note(self.perm_note, error_text(e), False)
                return
            self.enabled.setChecked(perms.enabled)
            self.data_drives.setChecked(perms.data_drives)
            self.pause_on_input.setChecked(perms.pause_on_input)
            self.instant_commands.setChecked(perms.instant_commands)
            for row, name in enumerate(perms.scripts):
                combo = self.combos.get(name)
                if combo is None:
                    title = QLabel(_script_title(name))
                    title.setToolTip(name)
                    combo = QComboBox()
                    for rule in RULES:
                        combo.addItem(tr("rule." + rule), rule)
                    self.grid.addWidget(title, row, 0)
                    self.grid.addWidget(combo, row, 1)
                    self.combos[name] = combo
                combo.setCurrentIndex(max(0, combo.findData(perms.scripts.get(name))))
            self.load_system()
        finally:
            self._loading = False

    def save(self) -> None:
        try:
            current = self.winctl.load_permissions()
        except Exception as e:  # noqa: BLE001
            show_note(self.perm_note, error_text(e), False)
            return
        wanted = {name: combo.currentData() for name, combo in self.combos.items()}
        enabled, drives = self.enabled.isChecked(), self.data_drives.isChecked()
        loosening = ((enabled and not current.enabled) or (drives and not current.data_drives)
                     or any(ORDER.get(rule, 0) > ORDER.get(current.scripts.get(name, "deny"), 0)
                            for name, rule in wanted.items()))
        if loosening and not confirm(self, tr("loosen.confirm"), tr("btn.loosen"), danger=True):
            self.load()
            return

        def change(perms: Any) -> None:
            perms.enabled, perms.data_drives = enabled, drives
            for name, rule in wanted.items():
                if name in perms.scripts and rule in RULES:
                    perms.scripts[name] = rule
        try:
            self.winctl.permissions.change(change)
        except Exception as e:  # noqa: BLE001
            show_note(self.perm_note, error_text(e), False)
            return
        self.h.log("settings", f"windows permissions: enabled {enabled}, data drives {drives}, "
                               + ", ".join(f"{n}={r}" for n, r in wanted.items()))
        show_note(self.perm_note, tr("ui.saved"), True)
        self.load()

    def toggle_switch(self, name: str, on: bool) -> None:
        """"While the agent works": pauseOnInput / instantCommands, saved at once."""
        if self._loading:
            return
        try:
            self.winctl.permissions.change(lambda perms: setattr(perms, name, on))
        except Exception as e:  # noqa: BLE001
            show_note(self.acting_note, error_text(e), False)
            return
        self.h.log("settings", f"windows {name} {'on' if on else 'off'}")
        show_note(self.acting_note, tr("ui.saved"), True)

    def reset(self) -> None:
        if not confirm(self, tr("win.perm.reset_confirm"), tr("win.perm.reset")):
            return
        try:
            before = self.winctl.load_permissions()
            after = type(before)()
            loosening = (after.enabled and not before.enabled) or any(
                ORDER.get(r, 0) > ORDER.get(before.scripts.get(n, "deny"), 0) for n, r in after.scripts.items())
            if loosening and not confirm(self, tr("loosen.confirm"), tr("btn.loosen"), danger=True):
                return
            self.winctl.permissions.change(lambda p: p.apply(["reset"]))
        except Exception as e:  # noqa: BLE001
            show_note(self.perm_note, error_text(e), False)
            return
        self.h.log("settings", "windows permissions reset")
        show_note(self.perm_note, tr("ui.saved"), True)
        self.load()

    # --- login / keep awake / toast ---
    def load_system(self) -> None:
        try:
            st = self.winctl.login.state()
            self.login.setChecked(bool(st.effective))
            self.login_note.setVisible(bool(st.needs_approval))
            self.login_note.setText(tr("win.login.blocked"))
        except Exception as e:  # noqa: BLE001
            self.login.setEnabled(False)
            self.login_note.setText(error_text(e))
        self.keep_awake.setChecked(bool(getattr(self.h.config, "keepAwake", False)))
        self.keep_awake.setEnabled(getattr(self.winctl, "keep_awake", None) is not None)

    def toggle_login(self, on: bool) -> None:
        if self._loading:
            return
        try:
            st = self.winctl.login.set_enabled(on)
            self.h.log("settings", f"launch at login {'on' if on else 'off'}")
            show_note(self.note, tr("ui.saved"), True)
            self._loading = True
            self.login.setChecked(bool(st.effective))
            self.login_note.setVisible(bool(st.needs_approval))
        except Exception as e:  # noqa: BLE001
            show_note(self.note, error_text(e), False)
        finally:
            self._loading = False

    def _open_startup(self) -> None:
        try:
            self.winctl.login.open_startup_settings()
        except Exception as e:  # noqa: BLE001
            show_note(self.note, error_text(e), False)

    # --- work while locked ---
    def toggle_work_locked(self, on: bool) -> None:
        if self._loading:
            return
        if on:   # both switches below do the work (and keep their own notes)
            self.keep_awake.setChecked(True)
            self.login.setChecked(True)
        else:
            self.keep_awake.setChecked(False)
        self.refresh_locked()

    def refresh_locked(self) -> None:
        from ...winctl.power import readiness

        def show(r: Any) -> None:
            if isinstance(r, BaseException):
                self.locked_checks.setText(error_text(r))
                return
            ok, warn = "<span style='color:#4fae4e'>✔</span>", "<span style='color:#e08a00'>⚠</span>"
            sleep = r.get("sleep_after_s")
            lines = []
            if r["keep_awake"]:
                lines.append(f"{ok} {tr('win.locked.awake')}")
            elif sleep == 0:
                lines.append(f"{ok} {tr('win.locked.never_sleeps')}")
            else:
                mins = (sleep or 0) // 60
                lines.append(f"{warn} {tr('win.locked.sleeps', n=mins) if sleep else tr('win.locked.may_sleep')}")
            lines.append(f"{ok if r['launch_at_login'] else warn} "
                         f"{tr('win.locked.autostart') if r['launch_at_login'] else tr('win.locked.no_autostart')}")
            lines.append(f"{ok} {tr('win.locked.works')}")
            lines.append(f"{warn} {tr('win.locked.keyboard')}")
            if r.get("laptop"):
                lines.append(f"{warn} {tr('win.locked.lid')}")
            lines.append(f"{warn} {tr('win.locked.reboot')}")
            bypass = getattr(self.h, "bypass_permissions", lambda: False)()
            bot = self.h.components.get("bot")
            if not bypass and not getattr(bot, "approve_all", False):
                # bypass switched on but held off by Lockdown: name the real reason, not "turn bypass on"
                lockdown = bool(getattr(self.h.config, "lockdown", False))
                lines.append(f"{warn} {tr('win.locked.lockdown' if lockdown else 'win.locked.approvals')}")
            self.locked_checks.setText("<br>".join(lines))
            self._loading = True
            self.work_locked.setChecked(bool(r["keep_awake"] and r["launch_at_login"]))
            self._loading = False

        login = bool(self.login.isChecked())
        run_blocking(self.bridge, self, readiness, bool(self.keep_awake.isChecked()), login, on_done=show)

    def toggle_keep_awake(self, on: bool) -> None:
        if self._loading:
            return
        try:
            self.h.config_store.set(keepAwake=on)
            self.winctl.keep_awake.set(on)
        except Exception as e:  # noqa: BLE001
            show_note(self.note, error_text(e), False)
            return
        self.h.log("settings", f"keep awake {'on' if on else 'off'}")
        if hasattr(self, "locked_checks"):
            self.refresh_locked()
        show_note(self.note, tr("ui.saved"), True)

    def test_toast(self) -> None:
        self.toast_btn.setEnabled(False)

        def done(result: Any) -> None:
            self.toast_btn.setEnabled(True)
            if isinstance(result, BaseException):
                show_note(self.note, tr("win.toast.failed", error=error_text(result)), False)
            else:
                show_note(self.note, tr("win.toast.sent"), True)
        run_blocking(self.bridge, self, self.winctl.toast.show, tr("app.name"), tr("win.toast.text"), on_done=done)

    def forget_apps(self) -> None:
        try:
            self.winctl.forget_app_approvals()
        except Exception as e:  # noqa: BLE001
            show_note(self.note, error_text(e), False)
            return
        self.h.log("settings", "forgot this session's app approvals")
        show_note(self.note, tr("win.forget_apps.done"), True)


def build(h: Harness, bridge: Bridge) -> QWidget:
    winctl = h.components.get("winctl")
    if winctl is None:
        return unavailable(tr("page.windows"))
    return WindowsPage(h, bridge, winctl)
