"""The main window in a messenger layout (port of AgentHarnessApp's settings window + the AI Assistant chat).

Left: a menu button, a search field and a chat list (one row per page: avatar, title, live preview, time, badge).
Right: the open page under a header bar — the assistant chat on a wallpaper, or a settings page made of cards.
The ☰ button slides in a drawer with night mode, language, start/stop and "about".
"""
from __future__ import annotations

import asyncio
import base64
import mimetypes
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QModelIndex,
    QPoint,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter, QPaintEvent, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from ..contracts import BOT_CHAT, LOCAL_CHAT
from ..core.harness import Harness
from ..core.jsonstore import atomic_write_json, load_json
from . import icons, theme
from .bridge import Bridge
from .chat_controls import ChatBypassButton, ChatModelButton
from .chatview import AttachStrip, InputBar, MessageView, recolor, tool_button
from .i18n import language, tr
from .keys import has_model_key
from .logo import LogoBadge

PROVIDERS = [
    # id, title, default base URL, default model
    ("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "anthropic/claude-sonnet-5.5"),
    ("anthropic", "Anthropic", "https://api.anthropic.com/v1", "claude-sonnet-5-5"),
    ("openai", "OpenAI", "https://api.openai.com/v1", "gpt-5.5"),
    ("chatgpt", "ChatGPT (obuna)", "https://chatgpt.com/backend-api/codex", "gpt-5.5"),
    ("xai", "xAI", "https://api.x.ai/v1", "grok-5"),
    ("ollama", "Ollama (lokal)", "http://localhost:11434/v1", "qwen3:32b"),
    ("lmstudio", "LM Studio (lokal)", "http://localhost:1234/v1", "local-model"),
    ("custom", "Boshqa (OpenAI-mos)", "", ""),
]

# page key → (avatar colour, glyph or "" for a letter avatar)
PAGE_LOOK = {
    "chat": ("blue", ""), "home": ("green", "home"), "model": ("violet", "spark"), "agent": ("orange", "chip"),
    "telegram": ("blue", "plane"), "bot": ("cyan", "bot"), "dictation": ("red", "mic"),
    "windows": ("violet", "monitor"), "memory": ("pink", "brain"), "secrets": ("orange", "key"),
    "skills": ("cyan", "bolt"),
    "activity": ("green", "list"), "about": ("blue", "info"), "schedules": ("red", "clock"),
    "settings": ("blue", "settings"),
}
RUNNING = ("starting", "ready", "provisioning")
ROW = Qt.ItemDataRole.UserRole
# attachment limits of one message (the same as dictator.api.uploads: MAX_FILES, MAX_BYTES)
MAX_FILES = 10
MAX_FILE_BYTES = 40 * 1024 * 1024
SECRET_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")


def provider_rows() -> list[tuple[str, str, str, str, str]]:
    """(id, title, base URL, default model, key page) from the proxy's catalog, or the built-in list."""
    try:
        from ..proxy.providers import PROVIDERS as CATALOG

        return [(p.id, p.title, p.base_url, p.default_model, p.key_page) for p in CATALOG.values()]
    except ImportError:
        return [(pid, title, url, model, "") for pid, title, url, model in PROVIDERS]


def page_title(text: str) -> QLabel:
    """Pages used to start with a big title; the header bar shows it now, so this label stays hidden."""
    lbl = QLabel(text)
    lbl.setObjectName("BigTitle")
    lbl.setVisible(False)
    return lbl


def card(title: str = "") -> tuple[QWidget, QVBoxLayout]:
    """A white rounded settings block; with a title it is a QGroupBox whose caption is drawn in the accent colour."""
    if title:
        box: QWidget = QGroupBox(title)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(4, 0, 4, 2)
    else:
        box = QFrame()
        box.setObjectName("Card")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(18, 16, 18, 14)
    return box, lay


def muted_label(text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("Muted")
    lbl.setWordWrap(True)
    return lbl


def ask_bypass(parent: QWidget, h: Harness, on: bool) -> bool:
    """Turn bypass permissions on (after a clear warning) or off. Returns the state now in effect.

    Lockdown keeps bypass off everywhere, so turning bypass on under Lockdown turns Lockdown off too (the question
    says so); otherwise the switch would just jump back off."""
    lockdown = on and h.config.lockdown
    text = tr("bypass.confirm") + ("\n\n" + tr("bypass.lockdown_off") if lockdown else "")
    if on and not confirm_box(parent, text, tr("bypass.turn_on"), danger=True):
        return h.bypass_permissions()
    try:
        if lockdown:
            h.set_lockdown(False)
        h.set_bypass_permissions(on)
    except Exception as e:  # noqa: BLE001 - e.g. the seal key is unreadable
        QMessageBox.warning(parent, tr("app.name"), str(e) or e.__class__.__name__)
    theme.signals.changed.emit(theme.current())     # badges and toggles repaint
    return h.bypass_permissions()


def chat_title(messages: list[dict]) -> str:
    """A chat is named after its first message, like a new conversation in a messenger."""
    for m in messages:
        if m.get("role") == "user":
            text = plain(str(m.get("text", "")).replace("📎", ""), 48)
            if text:
                return text
    return tr("chat.new_title")


CHAT_COLORS = ("blue", "violet", "green", "orange", "cyan", "pink", "red")


def chat_color(chat: str) -> str:
    source = chat_source(chat)
    if source == "bot":
        return "cyan"
    if source == "api":
        return "orange"
    return "blue" if chat == LOCAL_CHAT else CHAT_COLORS[sum(map(ord, chat)) % len(CHAT_COLORS)]


def chat_source(chat: str) -> str:
    """Where a conversation happened: "desktop" (this window), "bot" (the Telegram bot), "api" (another app)."""
    if chat.startswith("local-"):
        return "desktop"
    return "bot" if chat == BOT_CHAT else "api"


def chat_name(chat: str, messages: list[dict]) -> str:
    """The row title: the bot chat is one long conversation, the others are named after their first message."""
    if chat_source(chat) == "bot":
        return tr("chat.src.bot")
    return chat_title(messages)


def chat_glyph(chat: str) -> str:
    return {"bot": "bot", "api": "link"}.get(chat_source(chat), "")


def plain(text: str, limit: int = 120) -> str:
    """One line of preview text from Markdown."""
    text = re.sub(r"[`*_>#~\[\]]|\(https?://[^)]*\)", "", text or "")
    return " ".join(text.split())[:limit]


# --------------------------------------------------------------------------------------------------------------------
# small widgets


class Avatar(QWidget):
    def __init__(self, color: str, glyph: str = "", letter: str = "", size: int = 42):
        super().__init__()
        self.color, self.glyph, self.letter = color, glyph, letter
        self.setFixedSize(size, size)

    def set_look(self, color: str, letter: str, glyph: str | None = None) -> None:
        glyph = self.glyph if glyph is None else glyph
        if (color, letter, glyph) != (self.color, self.letter, self.glyph):
            self.color, self.letter, self.glyph = color, letter, glyph
            self.update()

    def paintEvent(self, _e: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        theme.paint_avatar(p, QRectF(self.rect()), self.color, self.glyph, self.letter)
        p.end()


class ElidedLabel(QLabel):
    """One line that shortens itself with "…" to the room the layout gives it.

    A plain QLabel asks for the width of its whole text, so a long title (or a subtitle elided to the current width)
    became the window's minimum width and the window could no longer be made narrower.
    """

    def __init__(self, text: str = ""):
        super().__init__()
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 - QLabel API
        self._full = text or ""
        self._elide()

    def full_text(self) -> str:
        return self._full

    def _elide(self) -> None:
        shown = QFontMetrics(self.font()).elidedText(self._full, Qt.TextElideMode.ElideRight, max(0, self.width()))
        super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._elide()

    def changeEvent(self, e) -> None:  # noqa: N802 - the style sheet sets the font after construction
        super().changeEvent(e)
        if e.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._elide()


class TopBar(QWidget):
    """The header above a page: [back arrow], avatar, title, subtitle (accent when "active"), then action buttons."""

    def __init__(self, key: str, title: str, back: Callable[[], None] | None = None):
        super().__init__()
        self.setObjectName("TopBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedHeight(56)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16 if back is None else 6, 0, 10, 0)
        lay.setSpacing(12)
        self.back: QWidget | None = None
        if back is not None:
            self.back = tool_button("back", tr("guide.back"), 22, 40)
            self.back.clicked.connect(back)
            QShortcut(QKeySequence("Alt+Left"), self.back, activated=back)
            theme.on_change(self, lambda _c: alive(self) and recolor(self.back))
            lay.addWidget(self.back)
        color, glyph = PAGE_LOOK.get(key, ("blue", "info"))
        self.avatar = Avatar(color, glyph, "D" if not glyph else "", 40)
        lay.addWidget(self.avatar)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addStretch()
        self.title = ElidedLabel(title)
        self.title.setObjectName("TopTitle")
        self.subtitle = ElidedLabel()
        self.subtitle.setObjectName("TopSubtitle")
        col.addWidget(self.title)
        col.addWidget(self.subtitle)
        col.addStretch()
        lay.addLayout(col, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(2)
        lay.addLayout(self.actions)

    def set_subtitle(self, text: str, active: bool = False) -> None:
        if self.subtitle.full_text() != text:
            self.subtitle.setText(text)
        if self.subtitle.property("active") != active:
            theme.mark(self.subtitle, active=active)


class SettingsShell(QWidget):
    """Header bar + grey page with a centred column; the page's own widgets (cards) sit in the column, which
    scrolls when the window is shorter than the page (so no page dictates the window's minimum size)."""

    def __init__(self, key: str, title: str, content: QWidget, back: Callable[[], None] | None = None):
        super().__init__()
        self.top = TopBar(key, title, back)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.top)
        self.head_slot = QVBoxLayout()              # the setup guide's stepper goes here while it runs
        self.head_slot.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(self.head_slot)
        page = QFrame()
        page.setObjectName("SettingsPage")
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(12, 12, 12, 8)
        hl.addStretch()
        content.setMaximumWidth(760)
        hl.addWidget(content, 100)
        hl.addStretch()
        scroll.setWidget(holder)
        pl.addWidget(scroll)
        lay.addWidget(page, 1)
        self.foot_slot = QVBoxLayout()              # … and its Back / Skip / Next bar here
        self.foot_slot.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(self.foot_slot)
        self.scroll = scroll
        self.content = content

    def set_guide(self, head: QWidget | None, foot: QWidget | None) -> None:
        """Put the guide's bars around this page (or take them away); the back arrow hides meanwhile."""
        for slot, bar in ((self.head_slot, head), (self.foot_slot, foot)):
            while slot.count():
                w = slot.takeAt(0).widget()
                if w is not None and w is not bar:
                    w.hide()
            if bar is not None:
                slot.addWidget(bar)
        if self.top.back is not None:
            self.top.back.setVisible(head is None)

    def scroll_to_top(self) -> None:
        self.scroll.verticalScrollBar().setValue(0)


# --------------------------------------------------------------------------------------------------------------------
# pages


class ChatPage(QWidget):
    """The desktop "AI Assistant" chat (chat id local-1)."""

    def __init__(self, h: Harness, bridge: Bridge, chat: str = LOCAL_CHAT,
                 on_activity: Callable[[], None] | None = None, on_new: Callable[[], None] | None = None,
                 on_delete: Callable[[], None] | None = None, on_pin: Callable[[], None] | None = None,
                 is_pinned: Callable[[], bool] | None = None):
        super().__init__()
        self.h, self.bridge, self.chat = h, bridge, chat
        self.on_activity = on_activity or (lambda: None)
        self.on_new = on_new
        self.on_delete = on_delete
        self.on_pin = on_pin
        self.is_pinned = is_pinned or (lambda: False)
        self.messages: list[dict] = []
        self.live = ""
        self.progress = ""
        self.busy = False
        self.attachments: list[dict] = []
        self.turn_over: asyncio.Event | None = None   # set on the harness loop when this page's turn has ended
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.top = TopBar("chat", tr("app.name"))
        self.more = tool_button("more", tr("chat.more"))
        menu = QMenu(self)
        self.new_action = menu.addAction(tr("btn.new_chat"), self.new_chat)
        self.attach_action = menu.addAction(tr("btn.attach"), self.attach)
        self.pin_action = menu.addAction(tr("chat.pin"), lambda: self.on_pin and self.on_pin())
        self.pin_action.setVisible(on_pin is not None)
        self.delete_action = menu.addAction(tr("chat.delete"), lambda: self.on_delete and self.on_delete())
        self.delete_action.setVisible(on_delete is not None)
        menu.aboutToShow.connect(self._pin_look)
        self.more.setMenu(menu)
        self.more.setPopupMode(self.more.ToolButtonPopupMode.InstantPopup)
        # this chat's own settings: its model and its bypass permissions (core.chat_settings)
        self.model_button = ChatModelButton(h, bridge, chat)
        self.bypass_button = ChatBypassButton(h, chat)
        self.top.actions.addWidget(self.model_button)
        self.top.actions.addSpacing(4)
        self.top.actions.addWidget(self.bypass_button)
        self.top.actions.addSpacing(2)
        self.top.actions.addWidget(self.more)
        lay.addWidget(self.top)
        self.source = chat_source(chat)
        self.banner = QLabel(tr(f"chat.src.{self.source}_note")) if self.source != "desktop" else None
        if self.banner is not None:
            self.banner.setObjectName("SourceBanner")
            self.banner.setWordWrap(True)
            self.banner.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            lay.addWidget(self.banner)
        if self.source != "desktop":
            self.top.avatar.set_look(chat_color(chat), "", chat_glyph(chat))
        self.view = MessageView()
        lay.addWidget(self.view, 1)
        self.strip = AttachStrip()
        self.strip.cleared.connect(self.clear_attachments)
        lay.addWidget(self.strip)
        self.bar = InputBar(self.send, self.attach)
        self.bar.input.files.connect(self.add_files)
        lay.addWidget(self.bar)
        self.input = self.bar.input
        self._render_timer = QTimer(self, interval=80, singleShot=True)
        self._render_timer.timeout.connect(self._flush_live)
        hist = h.components.get("history")
        if hist:
            self.messages = hist.messages(chat)[-100:]
        self.view.set_messages(self.messages)
        self.top.title.setText(self.title())
        bridge.status_changed.connect(self._status_changed)    # a bound slot: dropped when the page is deleted
        theme.on_change(self, lambda _c: (self._menu_icons(), self.show_header()))
        # a /model or /bypass command (here, in the bot, from another app) changes the header too
        self._unwatch = h.chat_settings.on_change(
            lambda changed: changed in (self.chat, "*") and bridge.ui(lambda: alive(self) and self.show_header()))
        self.destroyed.connect(lambda *_: self._unwatch())
        self._menu_icons()
        self.show_header()

    def showEvent(self, e) -> None:  # noqa: N802 - the default model may have changed on the Model page
        super().showEvent(e)
        self.show_header()

    def _status_changed(self, _status: object) -> None:
        if self.isVisible():                      # a hidden page refreshes in showEvent
            self.show_header()

    def _pin_look(self) -> None:
        pinned = self.is_pinned()
        self.pin_action.setText(tr("chat.unpin" if pinned else "chat.pin"))
        self.pin_action.setIcon(icons.icon("unpin" if pinned else "pin", theme.current().muted, 20))

    def _menu_icons(self) -> None:
        c = theme.current()
        self.new_action.setIcon(icons.icon("edit", c.muted, 20))
        self.attach_action.setIcon(icons.icon("attach", c.muted, 20))
        self.delete_action.setIcon(icons.icon("trash", c.danger, 20))
        self._pin_look()
        recolor(self.more)
        if self.banner is not None:
            self.banner.setStyleSheet(f"#SourceBanner {{ background: {c.accent_soft}; color: {c.text}; "
                                      f"border-bottom: 1px solid {c.divider}; padding: 8px 16px; }}")

    def reload(self, messages: list[dict]) -> None:
        """The conversation went on elsewhere (the bot, another app): add what's new at the end. Only a rewritten
        history (cleared, edited) is shown again from scratch: that re-parses every bubble and loses the reader's
        place, which took most of a second on every bot message."""
        new = appended(self.messages, messages)
        if new is None:
            self.messages = messages[-100:]
            self.view.set_messages(self.messages)
            return
        for m in new:
            self.messages.append(m)
            self.view.add(m, scroll=False)

    def show_header(self) -> None:
        self.model_button.refresh()
        self.bypass_button.refresh()
        st = self.h.status
        if self.busy:
            self.top.set_subtitle(self.progress or tr("chat.typing"), True)
        elif st.phase == "ready":
            self.top.set_subtitle(tr("chat.online"), True)
        else:
            self.top.set_subtitle(tr("phase." + st.phase).lower())

    # kept for callers of the old page: re-render everything
    def render(self) -> None:
        self.view.set_messages(self.messages)
        self.show_header()

    # attachments ------------------------------------------------------------------------------------------------
    def attach(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, tr("btn.attach"))
        self.add_files(paths)

    def add_files(self, paths: list[str]) -> None:
        """Attach files up to the message limits (count and total size); the rest are named in a notice."""
        total = sum(a.get("size", 0) for a in self.attachments)
        skipped: list[str] = []
        for p in paths:
            path = Path(p)
            try:
                if not path.is_file():
                    continue
                size = path.stat().st_size
                if len(self.attachments) >= MAX_FILES or total + size > MAX_FILE_BYTES:
                    skipped.append(path.name)
                    continue
                data = path.read_bytes()
            except OSError:
                skipped.append(path.name)
                continue
            total += size
            self.attachments.append({"name": path.name, "mime_type": mimetypes.guess_type(p)[0] or "",
                                     "data": base64.b64encode(data).decode(), "size": size})
        self.strip.show_files([a["name"] for a in self.attachments])
        self.input.setFocus()
        if skipped:
            QMessageBox.information(self, tr("app.name"), tr("chat.files_skipped", n=MAX_FILES,
                                                             mb=MAX_FILE_BYTES // (1024 * 1024),
                                                             names=", ".join(skipped[:8])))

    def clear_attachments(self) -> None:
        self.attachments = []
        self.strip.show_files([])

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        self.add_files([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])

    # sending ----------------------------------------------------------------------------------------------------
    def title(self) -> str:
        return chat_name(self.chat, self.messages)

    def new_chat(self) -> None:
        """Start another chat; this one stays in the list. Without a window, fall back to clearing this one."""
        if self.on_new is not None:
            self.on_new()
            return
        if self.h.turns:
            self.bridge.run_async(self.h.turns.reset(self.chat))
        self.messages = []
        self.view.set_messages([])
        self.on_activity()

    def receive(self, entry: dict) -> None:
        """A message posted to this chat from outside a turn (scheduled job, background task)."""
        self.messages.append(entry)
        self.view.add(entry)
        self.on_activity()

    def send(self) -> None:
        if self.busy:
            if self.h.turns:
                self.bridge.run_async(self.h.turns.cancel(self.chat))
            return
        text = self.input.toPlainText().strip()
        if not text and not self.attachments:
            return
        if text.lower() in ("/new", "/reset") and self.on_new is not None:
            self.input.clear()
            self.on_new()
            return
        # chat commands (/help, /model …) work while the agent is off; anything else needs it ready
        if self.h.turns is None or (self.h.status.phase != "ready" and not text.startswith("/")):
            QMessageBox.information(self, tr("app.name"), tr("chat.not_ready"))
            return
        files = [{k: v for k, v in f.items() if k != "size"} for f in self.attachments]
        self.attachments = []
        self.strip.show_files([])
        self.input.clear()
        names = "\n".join(f"📎 {f['name']}" for f in files)
        shown = "\n\n".join(x for x in (names, text) if x)
        msg = {"role": "user", "text": shown, "at": time.time()}
        self.messages.append(msg)
        self.view.add(msg)
        self.top.title.setText(self.title())
        self.view.scroll_to_bottom()
        self.busy, self.live, self.progress = True, "", ""
        self.bar.set_busy(True)
        self.view.set_live("")
        self.show_header()
        self.on_activity()
        self.turn_over = asyncio.Event()
        self.bridge.run_async(self._consume(text, files, self.turn_over), self._done)

    async def _consume(self, text: str, files: list[dict], over: asyncio.Event) -> None:
        try:
            async for line in self.h.turns.message(self.chat, text, files=files or None, instant=True):
                self.bridge.ui(lambda line=line: alive(self) and self._line(line))
        finally:
            over.set()

    def _done(self, result: object) -> None:
        """The turn ended; a failure that never reached the stream (agent gone, loop stopped) shows as a reply."""
        if not alive(self):
            return
        if isinstance(result, Exception):          # not CancelledError: a stopped turn already said so
            self._reply(f"⚠️ {str(result) or result.__class__.__name__}")
        self._finished()
        self.on_activity()

    def _reply(self, text: str) -> None:
        self.view.set_live(None)
        msg = {"role": "assistant", "text": text, "at": time.time()}
        self.messages.append(msg)
        self.view.add(msg)
        self.live = ""
        self.on_activity()

    def _line(self, line: dict) -> None:
        if "delta" in line:
            self.live += line["delta"]
            self._render_timer.start()
        elif "progress" in line:
            p = line["progress"]
            self.progress = f"{p.get('emoji', '')} {p.get('label') or p.get('text') or p.get('tool', '')}".strip()
            self.show_header()
        elif "reply" in line:
            if line["reply"]:
                self._reply(line["reply"])
        elif "error" in line:
            self._reply(f"⚠️ {line['error']}")
        elif line.get("stopped"):
            self._reply((line.get("partial") or "") + "\n\n_(" + tr("chat.stopped") + ")_")

    def _flush_live(self) -> None:
        if self.busy and self.live:
            self.view.set_live(self.live)

    def _finished(self) -> None:
        self.busy, self.live, self.progress = False, "", ""
        self.view.set_live(None)
        self.bar.set_busy(False)
        self.show_header()

    def last_preview(self) -> tuple[str, float | None, bool]:
        if self.busy:
            return tr("chat.typing"), time.time(), False
        if not self.messages:
            return tr("chat.empty.title"), None, False
        m = self.messages[-1]
        return plain(str(m.get("text", ""))), m.get("at"), m.get("role") == "user"


class AgentPage(QWidget):
    def __init__(self, h: Harness, bridge: Bridge):
        super().__init__()
        self.h, self.bridge = h, bridge
        cfg = h.config
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(page_title(tr("page.agent")))
        mode_box, ml = card(tr("agent.mode"))
        self.native = QRadioButton(tr("agent.mode.native"))
        self.docker = QRadioButton(tr("agent.mode.docker"))
        (self.native if cfg.runMode == "native" else self.docker).setChecked(True)
        ml.addWidget(self.native)
        warn = QLabel(tr("agent.mode.native_warning"))
        warn.setWordWrap(True)
        warn.setStyleSheet(f"color: {theme.current().warn}; margin-left: 34px;")
        ml.addWidget(warn)
        ml.addWidget(self.docker)
        lay.addWidget(mode_box)
        opts, ol = card(tr("agent.options"))
        self.internet = QCheckBox(tr("agent.internet"))
        self.internet.setChecked(cfg.internet)
        self.auto = QCheckBox(tr("agent.auto_approve"))
        self.auto.setChecked(cfg.autoApprove)
        ol.addWidget(self.internet)
        ol.addWidget(self.auto)
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        self.cpus = QSpinBox(minimum=1, maximum=64, value=cfg.cpus)
        self.mem = QSpinBox(minimum=2048, maximum=65536, singleStep=512, value=cfg.memoryMB)
        self.cpus.setMaximumWidth(120)
        self.mem.setMaximumWidth(120)
        form.addRow(tr("agent.cpus"), self.cpus)
        form.addRow(tr("agent.memory"), self.mem)
        ol.addLayout(form)
        self.note = muted_label()
        ol.addWidget(self.note)
        row = QHBoxLayout()
        reset = theme.mark(QPushButton(tr("btn.reset_agent")), danger=True)
        reset.clicked.connect(self.reset)
        save = theme.mark(QPushButton(tr("btn.save")), primary=True)
        save.clicked.connect(self.save)
        row.addWidget(reset)
        row.addStretch()
        row.addWidget(save)
        ol.addLayout(row)
        lay.addWidget(opts)
        lock_box, lol = card(tr("lockdown.title"))
        lol.addWidget(muted_label(tr("lockdown.hint")))
        self.lockdown = QCheckBox(tr("lockdown.toggle"))
        self.lockdown.toggled.connect(self._lockdown_toggled)
        lol.addWidget(self.lockdown)
        lay.addWidget(lock_box)
        bypass_box, byl = card(tr("bypass.title"))
        byl.addWidget(muted_label(tr("bypass.hint")))
        self.bypass = QCheckBox(tr("bypass.toggle"))
        self.bypass.toggled.connect(self._bypass_toggled)
        byl.addWidget(self.bypass)
        self.bypass_note = muted_label(tr("bypass.lockdown_note"))
        self.bypass_note.setStyleSheet(f"color: {theme.current().warn};")
        byl.addWidget(self.bypass_note)
        lay.addWidget(bypass_box)
        self._sync_guards()
        theme.on_change(self, lambda _c: self._sync_guards())
        lay.addStretch()

    def _bypass_toggled(self, on: bool) -> None:
        state = ask_bypass(self, self.h, on)
        if state != on:
            self._sync_guards()

    def _lockdown_toggled(self, on: bool) -> None:
        if not on and not confirm_box(self, tr("lockdown.off_confirm"), tr("lockdown.turn_off")):
            self._sync_guards()
            return
        try:
            self.h.set_lockdown(on)
        except Exception as e:  # noqa: BLE001 - e.g. the seal key is unreadable
            QMessageBox.warning(self, tr("app.name"), str(e) or e.__class__.__name__)
        self.note.setText(tr("agent.restart_needed"))
        theme.signals.changed.emit(theme.current())     # this page, chat badges and the Windows checks repaint

    def _sync_guards(self) -> None:
        """Lockdown, internet, auto-approve and bypass as they are in effect now (they move each other)."""
        cfg = self.h.config
        for box, value in ((self.lockdown, cfg.lockdown), (self.internet, cfg.internet),
                           (self.auto, cfg.autoApprove), (self.bypass, self.h.bypass_permissions())):
            box.blockSignals(True)
            box.setChecked(bool(value))
            box.blockSignals(False)
        # Lockdown keeps both off; the bypass switch stays usable and offers to end Lockdown (ask_bypass)
        self.internet.setEnabled(not cfg.lockdown)
        self.auto.setEnabled(not cfg.lockdown)
        self.bypass_note.setVisible(bool(cfg.lockdown))
        self.bypass_note.setStyleSheet(f"color: {theme.current().warn};")

    def save(self) -> None:
        cfg = self.h.config
        mode = "native" if self.native.isChecked() else "docker"
        loosening = ((self.internet.isChecked() and not cfg.internet) or (self.auto.isChecked() and not cfg.autoApprove)
                     or (mode == "native" and cfg.runMode != "native"))
        if loosening and not confirm_box(self, tr("loosen.confirm"), tr("btn.loosen"), danger=True):
            return
        guarded: dict[str, bool] = {}
        if not cfg.lockdown:     # under Lockdown both stay off (their switches are disabled)
            guarded = {"internet": self.internet.isChecked(), "autoApprove": self.auto.isChecked()}
        try:
            # sealed settings go through the seal, or its next check would take a loosening back
            if guarded:
                self.h.save_guarded(**guarded)
        except Exception as e:  # noqa: BLE001 - e.g. the seal key is unreadable
            QMessageBox.warning(self, tr("app.name"), str(e) or e.__class__.__name__)
            return
        self.h.config_store.set(runMode=mode, cpus=self.cpus.value(), memoryMB=self.mem.value())
        self.h.log("settings", f"agent: mode {mode}, internet {self.internet.isChecked()}, "
                               f"autoApprove {self.auto.isChecked()}")
        note = tr("agent.restart_needed")
        if mode != getattr(self.h.components.get("runtime"), "mode", mode):
            note += " " + tr("agent.reopen_for_mode")
        self.note.setText(note)

    def reset(self) -> None:
        runtime = self.h.components.get("runtime")
        if runtime is None:
            self.note.setText(tr("area.unavailable"))
            return
        if confirm_box(self, tr("agent.reset_confirm"), tr("btn.reset_agent"), danger=True):
            self.h.log("settings", "agent reset requested from the app")
            self.bridge.run_async(runtime.reset())


class SecretsPage(QWidget):
    def __init__(self, h: Harness):
        super().__init__()
        self.h = h
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(page_title(tr("page.secrets")))
        box, bl = card(tr("page.secrets"))
        bl.addWidget(muted_label(tr("secrets.hint")))
        self.list = QListWidget()
        self.list.setIconSize(QSize(22, 22))
        self.list.itemSelectionChanged.connect(self._selection)
        bl.addWidget(self.list, 1)
        self.empty = muted_label(tr("secrets.empty"))
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bl.addWidget(self.empty, 1)
        row = QHBoxLayout()
        self.rm = theme.mark(QPushButton(tr("btn.remove")), danger=True)
        self.rm.clicked.connect(self.remove)
        add = theme.mark(QPushButton(tr("btn.add")), primary=True)
        add.clicked.connect(self.add)
        row.addWidget(self.rm)
        row.addStretch()
        row.addWidget(add)
        bl.addLayout(row)
        lay.addWidget(box, 1)
        theme.on_change(self, lambda _c: self.refresh())
        self.refresh()

    def refresh(self) -> None:
        self.list.clear()
        glyph = icons.icon("key", theme.current().accent, 22)
        try:
            names = self.h.secrets.env_names()
        except Exception as e:  # noqa: BLE001 - e.g. the secret store is unreadable
            names = []
            self.empty.setText(str(e) or e.__class__.__name__)
        for name in names:
            QListWidgetItem(glyph, name, self.list)
        self.list.setVisible(bool(names))
        self.empty.setVisible(not names)
        self._selection()

    def _selection(self) -> None:
        self.rm.setEnabled(self.list.currentItem() is not None and bool(self.list.selectedItems()))

    def add(self) -> None:
        name = ask_text(self, tr("page.secrets"), tr("secrets.name"), ok=tr("btn.add"))
        if name is None:
            return
        name = name.strip().upper()
        if not SECRET_NAME.match(name):
            QMessageBox.warning(self, tr("page.secrets"), tr("secrets.bad_name"))
            return
        value = ask_text(self, tr("page.secrets"), f"{name}\n{tr('secrets.value')}", password=True)
        if value:
            self.h.secrets.set("env:" + name, value)
            self.h.log("secrets", f"secret {name} saved")
            self.refresh()

    def remove(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        name = item.text()
        if not confirm_box(self, tr("secrets.remove_confirm", name=name), tr("btn.remove"), danger=True):
            return
        if self.h.secrets.delete("env:" + name):
            self.h.log("secrets", f"secret {name} removed")
        self.refresh()


class ActivityPage(QWidget):
    def __init__(self, h: Harness, bridge: Bridge):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 12)
        lay.addWidget(page_title(tr("page.activity")))
        box, bl = card(tr("page.activity"))
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(5000)
        self.view.setStyleSheet("QPlainTextEdit { font-family: Consolas, monospace; font-size: 9pt; border: none; "
                                "padding: 0; }")
        bl.addWidget(self.view)
        lay.addWidget(box, 1)
        for line in h.journal.tail(500):
            self.view.appendPlainText(line)
        bridge.journal_line.connect(self.view.appendPlainText)


class AreaPage(QWidget):
    """A page provided by an area: harness.components["ui.<key>"] = callable(harness, bridge) -> QWidget."""

    def __init__(self, h: Harness, bridge: Bridge, key: str, title: str):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        factory = h.components.get(f"ui.{key}")
        if factory is not None:
            try:
                page = factory(h, bridge)
                polish_buttons(page)
                lay.addWidget(page)
                return
            except Exception as e:  # noqa: BLE001
                h.log("ui", f"{key} page failed: {e!r}")
        lay.addWidget(page_title(title))
        box, bl = card()
        bl.addWidget(muted_label(tr("area.unavailable")))
        lay.addWidget(box)
        lay.addStretch()


# destructive verbs (not bare "chiqish": "Hozir ko'rib chiqish" is "Review now", not "Sign out")
DANGER_WORDS = ("o'chir", "remove", "delete", "удал", "tozala", "clear", "очист", "unut", "forget", "забы",
                "sign out", "log out", "выйти", "uzish", "unpair", "отвяз")


def polish_buttons(root: QWidget) -> None:
    """Area pages build plain buttons; give the main actions the filled style and destructive ones red text."""
    primary = {tr(k) for k in ("btn.save", "btn.start", "btn.add", "tg.login.send_code", "tg.login.confirm",
                               "tg.login.sign_in", "btn.allow")}
    danger = {tr(k) for k in ("btn.remove", "btn.reset_agent", "btn.stop", "tg.ready.logout")}
    for b in root.findChildren(QPushButton):
        text = b.text().replace("&", "")
        if text in primary:
            theme.mark(b, primary=True)
        elif text in danger or any(w in text.lower() for w in DANGER_WORDS):
            theme.mark(b, danger=True)
        b.setCursor(Qt.CursorShape.PointingHandCursor)


class AboutPage(QWidget):
    def __init__(self, h: Harness, bridge: Bridge | None = None):
        super().__init__()
        from .. import WEBSITE, __version__

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(page_title(tr("page.about")))
        box, bl = card()
        head = QVBoxLayout()
        head.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        av = LogoBadge(96)
        head.addWidget(av, 0, Qt.AlignmentFlag.AlignHCenter)
        name = QLabel(tr("app.name"))
        name.setObjectName("BigTitle")
        head.addWidget(name, 0, Qt.AlignmentFlag.AlignHCenter)
        ver = muted_label(f"{tr('about.version')} {__version__} · {h.config.runMode}")
        ver.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        head.addWidget(ver)
        site = QLabel(f'<a href="{WEBSITE}">{WEBSITE.split("//", 1)[1]}</a>')
        site.setObjectName("AboutWebsite")
        site.setOpenExternalLinks(True)
        site.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        head.addWidget(site)
        bl.addSpacing(10)
        bl.addLayout(head)
        text = QLabel(tr("about.text"))
        text.setWordWrap(True)
        text.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bl.addSpacing(8)
        bl.addWidget(text)
        lay.addWidget(box)
        if bridge is not None:
            from .update_ui import UpdatesCard

            updates, ul = card(tr("update.section"))
            self.updates = UpdatesCard(h, bridge)
            ul.addWidget(self.updates)
            lay.addWidget(updates)
        info, il = card(tr("about.data"))
        path = QLabel(str(h.paths.home))
        path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        il.addWidget(path)
        lay.addWidget(info)
        lay.addStretch()


# --------------------------------------------------------------------------------------------------------------------
# chat list


class ChatRowDelegate(QStyledItemDelegate):
    """Paints a chat-list row: avatar, title, one-line preview, time (with checks), pin or badge."""

    HEIGHT, AVATAR = 64, 48

    def sizeHint(self, _option: QStyleOptionViewItem, _index: QModelIndex) -> QSize:  # noqa: N802
        return QSize(200, self.HEIGHT)

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        c = theme.current()
        d: dict = index.data(ROW) or {}
        r = QRectF(option.rect)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        bg = QRectF(r.left() + 6, r.top() + 1, r.width() - 12, r.height() - 2)
        if selected or hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c.selected if selected else c.hover))
            p.drawRoundedRect(bg, 10, 10)
        a = self.AVATAR
        av = QRectF(r.left() + 14, r.top() + (r.height() - a) / 2, a, a)
        theme.paint_avatar(p, av, d.get("color", "blue"), d.get("glyph", ""), d.get("letter", ""))
        if d.get("online"):
            dot = QRectF(av.right() - 13, av.bottom() - 13, 14, 14)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c.selected if selected else (c.window if not hover else c.hover)))
            p.drawEllipse(dot)
            p.setBrush(QColor("#ffffff" if selected else "#0ac630"))
            p.drawEllipse(dot.adjusted(2.5, 2.5, -2.5, -2.5))
        x = av.right() + 12
        right = r.right() - 16
        title_color = QColor(c.selected_text if selected else c.text)
        sub_color = QColor(c.selected_muted if selected else c.muted)
        # time + checks
        tf = theme.font(8.5)
        p.setFont(tf)
        fm = QFontMetrics(tf)
        when = d.get("time", "")
        tw = fm.horizontalAdvance(when) if when else 0
        if when:
            p.setPen(sub_color)
            p.drawText(QRectF(right - tw, r.top() + 12, tw + 1, 18), Qt.AlignmentFlag.AlignRight, when)
        if d.get("checks"):
            icons.paint(p, "checks", c.selected_text if selected else c.ok, QRectF(right - tw - 22, r.top() + 12, 18, 18))
            tw += 22
        # title
        f = theme.font(10.5, QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(title_color)
        fmt = QFontMetrics(f)
        title = fmt.elidedText(d.get("title", ""), Qt.TextElideMode.ElideRight, int(right - x - tw - 8))
        p.drawText(QRectF(x, r.top() + 9, right - x - tw - 6, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
        # badge / pin
        badge = d.get("badge", "")
        bw = 0
        if badge:
            bf = theme.font(8.5, QFont.Weight.DemiBold)
            p.setFont(bf)
            bw = max(22, QFontMetrics(bf).horizontalAdvance(badge) + 14)
            br = QRectF(right - bw, r.top() + 35, bw, 22)
            p.setPen(Qt.PenStyle.NoPen)
            fill = c.danger if d.get("alert") else c.badge
            p.setBrush(QColor("#ffffff" if selected else fill))
            p.drawRoundedRect(br, 11, 11)
            p.setPen(QColor(c.selected if selected else "#ffffff"))
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, badge)
        elif d.get("pinned"):
            bw = 20
            icons.paint(p, "pin", c.selected_muted if selected else c.muted, QRectF(right - 18, r.top() + 37, 18, 18))
        # preview
        sf = theme.font(9.5)
        p.setFont(sf)
        p.setPen(sub_color)
        prev = QFontMetrics(sf).elidedText(d.get("subtitle", ""), Qt.TextElideMode.ElideRight,
                                           int(right - x - bw - 8))
        p.drawText(QRectF(x, r.top() + 34, right - x - bw - 6, 22),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, prev)
        p.restore()


class ChatList(QListWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("ChatList")
        self.setItemDelegate(ChatRowDelegate(self))
        self.setMouseTracking(True)
        self.setUniformItemSizes(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setSpacing(0)
        theme.on_change(self, lambda _c: self.viewport().update())


class SidePanel(QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("SidePanel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(8, 8, 12, 6)
        top.setSpacing(6)
        self.menu_btn = tool_button("menu", tr("menu.title"), 24, 42)
        top.addWidget(self.menu_btn)
        self.search = QLineEdit()
        self.search.setObjectName("Search")
        self.search.setPlaceholderText(tr("search.placeholder"))
        self.search.setClearButtonEnabled(True)
        self.search_action = self.search.addAction(icons.icon("search", theme.current().muted, 18),
                                                   QLineEdit.ActionPosition.LeadingPosition)
        top.addWidget(self.search, 1)
        lay.addLayout(top)
        self.list = ChatList()
        lay.addWidget(self.list, 1)
        from .update_ui import UpdateButton

        self.update_btn = UpdateButton()             # "Update Dictator to x.y.z", as Telegram Desktop shows it
        bottom = QHBoxLayout()
        bottom.setContentsMargins(12, 8, 12, 12)
        bottom.addWidget(self.update_btn)
        lay.addLayout(bottom)
        theme.on_change(self, lambda _c: self._icons())

    def _icons(self) -> None:
        recolor(self.menu_btn)
        self.search_action.setIcon(icons.icon("search", theme.current().muted, 18))


# --------------------------------------------------------------------------------------------------------------------
# drawer


class DrawerRow(QPushButton):
    def __init__(self, glyph: str, text: str):
        super().__init__(text)
        self.glyph = glyph
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(22, 22))
        self.setMinimumHeight(44)
        self.restyle()
        theme.on_change(self, lambda _c: self.restyle())

    def restyle(self) -> None:
        c = theme.current()
        self.setIcon(icons.icon(self.glyph, c.muted, 22))
        self.setStyleSheet(f"QPushButton {{ text-align: left; color: {c.text}; font-weight: 600; padding: 8px 20px; "
                           f"border: none; border-radius: 0; }} QPushButton:hover {{ background: {c.hover}; }}"
                           f"QPushButton[focusVisible=\"true\"] {{ background: {c.hover}; border: none; "
                           f"border-left: 3px solid {c.accent}; padding-left: 17px; }}")


class Drawer(QWidget):
    """Slide-in menu over the window with a dimmed backdrop; a click outside or Esc closes it. It slides in over
    200 ms (ease-out) and back out over 150 ms (ease-in) while the backdrop fades; with Windows animations off it
    just appears and goes."""

    OPEN_MS, CLOSE_MS = 200, 150

    WIDTH = 300

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.hide()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)    # so Esc reaches keyPressEvent right after opening
        self.trigger: QWidget | None = None                # focus goes back here when the drawer closes
        self.panel = QFrame(self)
        self.panel.setObjectName("Drawer")
        self.panel.setFixedWidth(self.WIDTH)
        self.lay = QVBoxLayout(self.panel)
        self.lay.setContentsMargins(0, 0, 0, 12)
        self.lay.setSpacing(0)
        head = QWidget()
        hl = QVBoxLayout(head)
        hl.setContentsMargins(20, 22, 16, 14)
        hl.addWidget(LogoBadge(54))
        hl.addSpacing(10)
        self.name = QLabel(tr("app.name"))
        self.name.setObjectName("TopTitle")
        self.status = muted_label()
        hl.addWidget(self.name)
        hl.addWidget(self.status)
        self.lay.addWidget(head)
        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setObjectName("Sep")
        self.lay.addWidget(sep)
        self.lay.addSpacing(6)
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._step)
        self._anim.finished.connect(self._settled)
        self._shade = 0.0                                  # 0 = closed, 1 = open: panel offset and backdrop alpha
        self.closing = False
        theme.on_change(self, lambda _c: self._restyle())
        self._restyle()

    def _restyle(self) -> None:
        c = theme.current()
        self.panel.setStyleSheet(f"#Drawer {{ background: {c.window}; }} #Sep {{ background: {c.divider}; }}")

    def add_row(self, row: QWidget) -> None:
        self.lay.addWidget(row)

    def finish(self, footer: str) -> None:
        self.lay.addStretch()
        foot = muted_label(footer)
        foot.setContentsMargins(20, 0, 20, 0)
        self.lay.addWidget(foot)

    def _step(self, value) -> None:
        self._shade = float(value)
        self.panel.move(round(-self.WIDTH * (1.0 - self._shade)), 0)
        self.update()

    def _settled(self) -> None:
        if self.closing:
            self.closing = False
            self.hide()

    def _slide(self, to: float, ms: int, curve: QEasingCurve.Type) -> None:
        self._anim.stop()
        if theme.reduced_motion():
            self._step(to)
            self._settled()
            return
        self._anim.setDuration(ms)
        self._anim.setEasingCurve(curve)
        self._anim.setStartValue(self._shade)
        self._anim.setEndValue(to)
        self._anim.start()

    def open(self) -> None:
        if not self.isVisible():
            self._step(0.0)
        self.closing = False
        self.setGeometry(self.parentWidget().rect())
        self.panel.setFixedHeight(self.height())
        self.show()
        self.raise_()
        self._slide(1.0, self.OPEN_MS, QEasingCurve.Type.OutCubic)
        self.setFocus(Qt.FocusReason.PopupFocusReason)

    def close_drawer(self) -> None:
        if not self.isVisible() or self.closing:
            return
        self.closing = True
        if self.trigger is not None and self.trigger.isVisible():
            self.trigger.setFocus(Qt.FocusReason.PopupFocusReason)
        self._slide(0.0, self.CLOSE_MS, QEasingCurve.Type.InCubic)

    def _focusable(self) -> list[QWidget]:
        return [w for w in self.panel.findChildren(QWidget)
                if w.isVisible() and w.isEnabled() and w.focusPolicy() & Qt.FocusPolicy.TabFocus]

    def focusNextPrevChild(self, forward: bool) -> bool:  # noqa: N802 - Tab stays inside the open drawer
        items = self._focusable()
        if not items:
            return True
        current = QApplication.focusWidget()
        i = items.index(current) if current in items else (-1 if forward else 0)
        items[(i + (1 if forward else -1)) % len(items)].setFocus(Qt.FocusReason.TabFocusReason)
        return True

    def paintEvent(self, _e: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, round(90 * self._shade)))
        p.end()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if not self.panel.geometry().contains(e.position().toPoint()):
            self.close_drawer()

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_Escape:
            self.close_drawer()
        else:
            super().keyPressEvent(e)


class ToggleRow(QWidget):
    """A drawer row with a switch on the right (night mode)."""

    def __init__(self, glyph: str, text: str, checked: bool, on_toggle: Callable[[bool], None]):
        super().__init__()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(44)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(24, 0, 18, 0)
        lay.setSpacing(0)
        self.glyph = QLabel()
        self.glyph_name = glyph
        lay.addWidget(self.glyph)
        lay.addSpacing(6)
        lbl = QLabel(text)
        lbl.setStyleSheet("font-weight: 600;")
        lay.addWidget(lbl, 1)
        self.box = QCheckBox()
        self.box.setChecked(checked)
        self.box.toggled.connect(on_toggle)
        lay.addWidget(self.box)
        theme.on_change(self, lambda _c: self._icon())
        self._icon()

    def _icon(self) -> None:
        self.glyph.setPixmap(icons.pixmap(self.glyph_name, theme.current().muted, 22, self.devicePixelRatioF() or 1))

    def mousePressEvent(self, _e) -> None:  # noqa: N802
        self.box.toggle()


# --------------------------------------------------------------------------------------------------------------------
# window


class MainWindow(QMainWindow):
    """Conversations on the left — desktop chats, the Telegram bot chat and chats from other apps, newest first —
    under the pinned "Scheduled tasks" and "Activity" rows. Any chat can be pinned too: pinned chats sit right under
    those rows, newest pin first, and stay there whatever comes in. Every setting lives in Settings (☰ → Settings),
    which also runs the step-by-step setup guide."""

    PINNED = ("schedules", "activity")
    SETTINGS = ("settings", "home", "model", "agent", "telegram", "bot", "dictation", "windows", "memory", "skills",
                "secrets", "about")

    def __init__(self, h: Harness, bridge: Bridge):
        super().__init__()
        self.h, self.bridge = h, bridge
        self.setWindowTitle(tr("app.name"))
        self.resize(1180, 780)
        self.setMinimumSize(760, 520)
        app = QApplication.instance()
        if app is not None and not app.styleSheet():
            theme.apply(app)
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        split.setHandleWidth(1)
        self.split = split
        self.side = SidePanel()
        self.side.setMinimumWidth(260)
        self.side.setMaximumWidth(480)
        self.side_width = 350                          # what the user chose (dragging the divider)
        self.nav = self.side.list
        self.stack = QStackedWidget()
        split.addWidget(self.side)
        split.addWidget(self.stack)
        split.setStretchFactor(1, 1)
        split.setSizes([350, 830])
        split.splitterMoved.connect(lambda pos, _i: setattr(self, "side_width", pos))
        root.addWidget(split)
        self.setCentralWidget(central)
        self.last_journal = ("", 0.0)
        self.keys: list[str] = []                     # one per chat-list row: the pinned pages, then "chat:<id>"
        self.titles: dict[str, str] = {}
        self.shells: dict[str, SettingsShell] = {}    # the pinned pages
        self.pages: dict[str, ChatPage] = {}          # chat id -> page (built when first opened)
        self.holders: dict[str, QWidget] = {}
        self.unread: dict[str, int] = {}
        self._saved: dict[str, list[dict]] = {}       # history of chats not opened yet (read once, not every tick)
        self._mtimes: dict[str, float] = {}           # chat id -> its history file's mtime (talks that go on elsewhere)
        self.history = h.components.get("history")
        self.pins: list[str] = self._load_pins()      # pinned chats, top first (pinned-chats.json)
        pinned: list[tuple[str, str, QWidget]] = [
            ("schedules", tr("page.schedules"), _schedules_page(h, bridge, self)),
            ("activity", tr("page.activity"), ActivityPage(h, bridge)),
        ]
        for key, title, widget in pinned:
            item = QListWidgetItem(title, self.nav)
            color, glyph = PAGE_LOOK[key]
            item.setData(ROW, {"title": title, "color": color, "glyph": glyph, "letter": "", "pinned": True})
            shell = SettingsShell(key, title, widget)
            self.shells[key] = shell
            self.stack.addWidget(shell)
            self.keys.append(key)
            self.titles[key] = title
        from .model_page import ModelPage
        from .settings_page import SettingsArea

        sections: list[tuple[str, str, QWidget]] = [
            ("model", tr("page.model"), ModelPage(h, bridge)),
            ("agent", tr("page.agent"), AgentPage(h, bridge)),
            ("memory", tr("page.memory"), AreaPage(h, bridge, "memory", tr("page.memory"))),
            ("skills", tr("page.skills"), AreaPage(h, bridge, "packs", tr("page.skills"))),
            ("secrets", tr("page.secrets"), SecretsPage(h)),
            ("telegram", tr("page.telegram"), AreaPage(h, bridge, "telegram", tr("page.telegram"))),
            ("bot", tr("page.bot"), AreaPage(h, bridge, "bot", tr("page.bot"))),
            ("dictation", tr("page.dictation"), AreaPage(h, bridge, "dictation", tr("page.dictation"))),
            ("windows", tr("page.windows"), AreaPage(h, bridge, "winctl", tr("page.windows"))),
            ("about", tr("page.about"), AboutPage(h, bridge)),
        ]
        self.settings = SettingsArea(self, h, bridge, sections)
        self.stack.addWidget(self.settings)
        self.side.update_btn.clicked.connect(self.open_update)
        self._mtimes = self._scan_chats()
        for chat in reversed(self._saved_chats() or [LOCAL_CHAT]):
            self._insert_chat(chat)
        if any("chat:" + c not in self.keys for c in self.pins):   # a pinned chat's history is gone
            self.pins = [c for c in self.pins if "chat:" + c in self.keys]
            self._save_pins()
        self.nav.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.nav.customContextMenuRequested.connect(self._row_menu)
        self.nav.currentRowChanged.connect(self._row_changed)
        self.side.search.textChanged.connect(self._filter)
        self.side.menu_btn.clicked.connect(self.open_drawer)
        self.drawer = Drawer(central)
        self.drawer.trigger = self.side.menu_btn
        self._build_drawer()
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.side.search.setFocus)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=self.new_chat)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=lambda: self.show_page("settings"))
        QShortcut(QKeySequence("Esc"), self.side.search, activated=self.side.search.clear,
                  context=Qt.ShortcutContext.WidgetShortcut)
        bridge.status_changed.connect(lambda _st: self.refresh_rows())
        bridge.journal_line.connect(self._journal)
        theme.on_change(self, lambda c: theme.dark_title_bar(self, c.night))
        h.deliverers.append(self._deliver)
        self._timer = QTimer(self, interval=3000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self.nav.setCurrentRow(self.keys.index("chat:" + self._newest_chat()))
        self.refresh_rows()

    # chats ----------------------------------------------------------------------------------------------------------
    @property
    def chat(self) -> ChatPage:
        """The open chat, or the newest desktop one (older callers used a single chat page)."""
        row = self.nav.currentRow()
        key = self.keys[row] if 0 <= row < len(self.keys) else ""
        return self._page(key[5:] if key.startswith("chat:") else self._newest_chat())

    def chat_ids(self) -> list[str]:
        return [k[5:] for k in self.keys if k.startswith("chat:")]

    def _newest_chat(self) -> str:
        """The newest desktop chat by its last message, pinned or not (a new one when only bot or app chats are
        left). Rows of equal age keep their order, so it is the top one of those."""
        local = [c for c in self.chat_ids() if chat_source(c) == "desktop"]
        if local:
            return max(local, key=self._last_at)
        chat = f"local-{int(time.time() * 1000)}"
        self._insert_chat(chat)
        return chat

    def _insert_chat(self, chat: str, row: int | None = None) -> None:
        """A row (newest first, under the pinned pages and chats) and an empty holder; the page is built when first
        opened."""
        row = self._slot(chat) if row is None else row
        holder = QWidget()
        QVBoxLayout(holder).setContentsMargins(0, 0, 0, 0)
        self.holders[chat] = holder
        item = QListWidgetItem()
        glyph = chat_glyph(chat)
        item.setData(ROW, {"title": "", "color": chat_color(chat), "glyph": glyph, "letter": "" if glyph else "D"})
        self.nav.insertItem(row, item)
        self.stack.addWidget(holder)
        self.keys.insert(row, "chat:" + chat)

    def _page(self, chat: str) -> ChatPage:
        page = self.pages.get(chat)
        if page is None:
            page = ChatPage(self.h, self.bridge, chat, on_activity=lambda c=chat: self._chat_activity(c),
                            on_new=self.new_chat, on_delete=lambda c=chat: self.delete_chat(c),
                            on_pin=lambda c=chat: self.toggle_pin(c), is_pinned=lambda c=chat: c in self.pins)
            self.pages[chat] = page
            self.holders[chat].layout().addWidget(page)
        return page

    def _messages(self, chat: str) -> list[dict]:
        page = self.pages.get(chat)
        if page is not None:
            return page.messages
        if chat not in self._saved:
            self._saved[chat] = self.history.messages(chat) if self.history else []
        return self._saved[chat]

    def _scan_chats(self) -> dict[str, float]:
        """Saved conversations on disk: chat id -> mtime of its history file (a cheap look, no file is read)."""
        folder = getattr(self.history, "folder", None)
        out: dict[str, float] = {}
        if folder is None:
            return out
        try:
            with os.scandir(folder) as entries:
                for e in entries:
                    if e.name.endswith(".json") and e.is_file():
                        out[e.name[:-5]] = e.stat().st_mtime
        except OSError:
            pass
        return out

    def _file_mtime(self, chat: str) -> float | None:
        folder = getattr(self.history, "folder", None)
        try:
            return os.stat(os.path.join(folder, chat + ".json")).st_mtime if folder is not None else None
        except OSError:
            return None

    def _saved_chats(self) -> list[str]:
        """Every saved conversation, newest first: the desktop ones and those held through the bot or another app."""
        found: list[tuple[str, float]] = []
        for chat, mtime in self._mtimes.items():
            msgs = self.history.messages(chat) if self.history else []
            if msgs:
                self._saved[chat] = msgs
                found.append((chat, float(msgs[-1].get("at") or mtime)))
        return [c for c, _at in sorted(found, key=lambda x: x[1], reverse=True)]

    def _sync_chats(self) -> None:
        """A conversation went on outside this window (the Telegram bot, another app): show what changed on disk."""
        if not self.history:
            return
        seen = self._scan_chats()
        for chat, mtime in seen.items():
            if self._mtimes.get(chat) == mtime:
                continue
            page = self.pages.get(chat)
            if page is not None and page.busy:            # our own turn is writing it; the page reports when done
                continue
            self._mtimes[chat] = mtime
            msgs = self.history.messages(chat)
            if not msgs:                                  # cleared or being deleted
                continue
            self._saved[chat] = msgs
            if chat not in self.holders:
                self._insert_chat(chat)
            elif page is not None:
                page.reload(msgs)
            self._chat_activity(chat)
        for chat in set(self._mtimes) - set(seen):
            self._mtimes.pop(chat, None)

    def _tick(self) -> None:
        self._sync_chats()
        if self.isVisible() and not self.isMinimized():  # in the tray nothing shows; showEvent catches up
            self.refresh_rows()

    def new_chat(self) -> None:
        """Open a fresh desktop chat at the top; an untouched empty one is reused instead of piling up."""
        for chat in self.chat_ids():
            page = self.pages.get(chat)
            if chat_source(chat) == "desktop" and not self._messages(chat) and not (page and page.busy):
                self.show_page("chat:" + chat)
                return
        chat = f"local-{int(time.time() * 1000)}"
        self._insert_chat(chat)
        self.show_page("chat:" + chat)

    def delete_chat(self, chat: str, ask: bool = True) -> None:
        if ask and not confirm_box(self, tr("chat.delete.confirm"), tr("chat.delete"), danger=True):
            return
        key = "chat:" + chat
        if key not in self.keys:
            return
        page = self.pages.pop(chat, None)
        over = page.turn_over if page is not None and page.busy else None
        if self.h.turns is not None:
            self.bridge.run_async(self._forget(chat, over))
        elif self.history:
            self.history.delete(chat)
        try:
            self.h.chat_settings.forget(chat)             # its model and bypass go with it
        except Exception as e:  # noqa: BLE001 - e.g. the protected key can't be read; the chat still goes
            self.h.log("chat", f"couldn't drop the settings of {chat}: {e}")
        showing = self.stack.currentWidget()
        current_row = self.nav.currentRow()
        current = self.keys[current_row] if 0 <= current_row < len(self.keys) else ""
        row = self.keys.index(key)
        holder = self.holders.pop(chat)
        self.nav.blockSignals(True)
        self.nav.takeItem(row)
        self.stack.removeWidget(holder)
        del self.keys[row]
        self.nav.blockSignals(False)
        holder.deleteLater()
        if page is not None:
            page.deleteLater()
        self.unread.pop(chat, None)
        self._saved.pop(chat, None)
        if chat in self.pins:
            self.pins.remove(chat)
            self._save_pins()
        mtime = self._file_mtime(chat)                    # only a later change (a new bot message) brings it back
        if mtime is not None:
            self._mtimes[chat] = mtime
        if not any(chat_source(c) == "desktop" for c in self.chat_ids()):
            self._insert_chat(f"local-{int(time.time() * 1000)}")
        if showing is not holder:                         # deleted from the context menu: stay where we were
            self.nav.blockSignals(True)
            self.nav.setCurrentRow(self.keys.index(current) if current in self.keys else -1)
            self.nav.blockSignals(False)
            self.refresh_rows()
            return
        rows = [i for i, k in enumerate(self.keys) if k.startswith("chat:")]
        target = next((i for i in rows if i >= row), rows[-1])   # deleted the open chat: open the next one
        self.nav.blockSignals(True)
        self.nav.setCurrentRow(target)
        self.nav.blockSignals(False)
        self._row_changed(target)

    async def _forget(self, chat: str, over: asyncio.Event | None = None) -> None:
        """Delete a chat's conversation. A running turn is stopped first and waited for: a stopped turn saves its
        partial reply, and saving it after the delete wrote the file again and brought the chat back."""
        if over is not None:
            await self.h.turns.cancel(chat)
            try:
                await asyncio.wait_for(over.wait(), 15)
            except asyncio.TimeoutError:
                self.h.log("chat", f"the turn in {chat} didn't stop in time; deleting anyway")
        await self.h.turns.reset(chat)
        if self.history:
            self.history.delete(chat)

    def _move_to_top(self, chat: str) -> None:
        """New activity lifts a chat to the top of the unpinned ones; a pinned chat keeps its place."""
        if chat not in self.pins:
            self._move_row(self.keys.index("chat:" + chat), self._slot(chat))

    def _move_row(self, row: int, to: int) -> None:
        """Move a chat-list row (to = its index once taken out), keeping the selection where it was."""
        if row == to:
            return
        current = self.keys[self.nav.currentRow()] if self.nav.currentRow() >= 0 else ""
        self.nav.blockSignals(True)
        item = self.nav.takeItem(row)
        self.nav.insertItem(to, item)
        self.keys.insert(to, self.keys.pop(row))
        if current:
            self.nav.setCurrentRow(self.keys.index(current))
        else:
            self.nav.setCurrentRow(-1)
            self.nav.clearSelection()
        self.nav.blockSignals(False)

    # pins -----------------------------------------------------------------------------------------------------------
    def _pins_file(self) -> Path:
        return self.h.paths.state_file("pinned-chats.json")

    def _load_pins(self) -> list[str]:
        try:
            raw = load_json(self._pins_file(), list)
        except OSError:
            return []
        if not isinstance(raw, list):
            return []
        return list(dict.fromkeys(c for c in raw if isinstance(c, str) and c))

    def _save_pins(self) -> None:
        try:
            atomic_write_json(self._pins_file(), self.pins, sort_keys=False)
        except OSError as e:
            self.h.log("chat", f"couldn't save the pinned chats: {e}")

    def _slot(self, chat: str) -> int:
        """Where a chat's row belongs: a pinned chat in pin order under the pinned pages, any other chat at the top
        of the unpinned ones. Counted without the chat's own row, so it is also the target of _move_row."""
        base = len(self.PINNED)
        pins = self.pins[:self.pins.index(chat)] if chat in self.pins else self.pins
        return base + sum(1 for c in pins if c != chat and "chat:" + c in self.keys)

    def _last_at(self, chat: str) -> float:
        """When a chat last had a message; an empty new chat counts from when it was made (local-<ms>)."""
        msgs = self._messages(chat)
        if msgs and msgs[-1].get("at"):
            return float(msgs[-1]["at"])
        made = chat.removeprefix("local-")
        if not msgs and made.isdigit() and len(made) >= 12:
            return int(made) / 1000
        return float(self._mtimes.get(chat) or 0)

    def pin_chat(self, chat: str, pinned: bool = True) -> None:
        """Pin a chat on top of the others (the newest pin first), or put it back among them by its last message."""
        key = "chat:" + chat
        if key not in self.keys or pinned == (chat in self.pins):
            return
        row = self.keys.index(key)
        if pinned:
            self.pins.insert(0, chat)
            to = self._slot(chat)
        else:
            self.pins.remove(chat)
            at = self._last_at(chat)
            rest = [k for k in self.keys if k != key]
            to = self._slot(chat)
            while to < len(rest) and rest[to].startswith("chat:") and self._last_at(rest[to][5:]) > at:
                to += 1
        self._save_pins()
        self._move_row(row, to)
        self.refresh_rows()

    def toggle_pin(self, chat: str) -> None:
        self.pin_chat(chat, chat not in self.pins)

    def _chat_activity(self, chat: str) -> None:
        if chat not in self.holders:
            return
        mtime = self._file_mtime(chat)                    # this window knows the file's latest state now
        if mtime is not None:
            self._mtimes[chat] = mtime
        self._move_to_top(chat)
        msgs = self._messages(chat)
        row = self.nav.currentRow()
        open_now = (self.isVisible() and self.isActiveWindow() and 0 <= row < len(self.keys)
                    and self.keys[row] == "chat:" + chat)
        page = self.pages.get(chat)
        if not open_now and msgs and msgs[-1].get("role") != "user" and not (page and page.busy):
            self.unread[chat] = self.unread.get(chat, 0) + 1
        self.refresh_rows()

    async def _deliver(self, message) -> bool:
        """harness.deliverers: messages for desktop chats (scheduled jobs, tasks) land in that chat."""
        chat = getattr(message, "chat", "") or ""
        if not chat.startswith("local-") or not alive(self):
            return False
        text = message.text or ""
        if message.file:
            text = (text + "\n\n" if text else "") + f"📎 {message.file.get('name', 'file')}"
        entry = (self.history.append(chat, "assistant", text) if self.history
                 else {"role": "assistant", "text": text, "at": time.time()})
        self.bridge.ui(lambda: alive(self) and self.incoming(chat, entry))
        return True

    def incoming(self, chat: str, entry: dict) -> None:
        page = self.pages.get(chat)
        known = page.messages if page is not None else self._saved.get(chat, [])
        shown = any(m.get("at") == entry.get("at") and m.get("text") == entry.get("text") for m in known[-5:])
        if not shown:                                    # (the disk scan may have shown it already)
            self._saved.pop(chat, None)                  # the history file has the new message now
            if chat not in self.holders:
                self._insert_chat(chat)
            if page is not None:
                page.receive(entry)
            else:
                self._chat_activity(chat)
        if not self.isActiveWindow():
            tray = self.h.components.get("tray")
            if tray is not None:
                tray.showMessage(chat_name(chat, self._messages(chat)), plain(entry.get("text", ""), 200))

    def _row_menu(self, pos: QPoint) -> None:
        item = self.nav.itemAt(pos)
        if item is None:
            return
        key = self.keys[self.nav.row(item)]
        if not key.startswith("chat:"):
            return
        c = theme.current()
        chat = key[5:]
        pinned = chat in self.pins
        menu = QMenu(self)
        menu.addAction(icons.icon("edit", c.muted, 20), tr("btn.new_chat"), self.new_chat)
        menu.addAction(icons.icon("unpin" if pinned else "pin", c.muted, 20),
                       tr("chat.unpin" if pinned else "chat.pin"), lambda: self.pin_chat(chat, not pinned))
        menu.addAction(icons.icon("trash", c.danger, 20), tr("chat.delete"), lambda: self.delete_chat(chat))
        menu.exec(self.nav.viewport().mapToGlobal(pos))

    # drawer ---------------------------------------------------------------------------------------------------------
    def _build_drawer(self) -> None:
        """Actions and the night switch; everything else that is a setting is in Settings."""
        d = self.drawer
        for glyph, text, action in (
            ("edit", tr("btn.new_chat"), self.new_chat),
            ("clock", tr("page.schedules"), lambda: self.show_page("schedules")),
            (PAGE_LOOK["memory"][1], tr("page.memory"), lambda: self.show_page("memory")),
            ("settings", tr("page.settings"), lambda: self.show_page("settings")),
        ):
            row = DrawerRow(glyph, text)
            row.clicked.connect(lambda _=False, a=action: (d.close_drawer(), a()))
            d.add_row(row)
        self.power_row = DrawerRow("power", tr("tray.start"))
        self.power_row.clicked.connect(lambda: (d.close_drawer(), self.toggle_agent()))
        d.add_row(self.power_row)
        self.night_row = ToggleRow("moon", tr("menu.night"), theme.current().night, self.set_night)
        d.add_row(self.night_row)
        theme.on_change(self, lambda c: alive(self) and self._sync_night(c.night))
        from .. import __version__

        d.finish(f"{tr('app.name')} for Windows\n{tr('about.version')} {__version__}")

    def _sync_night(self, night: bool) -> None:
        self.night_row.box.blockSignals(True)
        self.night_row.box.setChecked(night)
        self.night_row.box.blockSignals(False)

    def open_drawer(self) -> None:
        st = self.h.status
        self.drawer.status.setText(tr("phase." + st.phase))
        self.power_row.setText(tr("tray.stop") if st.phase in RUNNING else tr("tray.start"))
        self.drawer.open()

    def language_menu(self, anchor: QWidget) -> None:
        from .settings_page import language_menu

        language_menu(self, anchor, self.set_language)

    def set_language(self, code: str) -> None:
        """Save the language; the window is built in one language, so offer to reopen Dictator now."""
        self.drawer.close_drawer()
        if code != self.h.config.language:
            self.h.config_store.set(language=code)
        if code == language():                          # back to the language on screen: nothing to reopen
            return
        restart = self.h.components.get("restart_app")
        if restart is None:
            QMessageBox.information(self, tr("app.name"), tr("lang.restart"))
            return
        box = QMessageBox(self)
        box.setWindowTitle(tr("app.name"))
        box.setText(tr("lang.restart"))
        now = theme.mark(box.addButton(tr("lang.restart_now"), QMessageBox.ButtonRole.AcceptRole), primary=True)
        box.addButton(tr("lang.later"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is now:
            restart()

    def set_night(self, night: bool) -> None:
        app = QApplication.instance()
        if app is not None and night != theme.current().night:
            theme.apply(app, night)

    def toggle_agent(self) -> None:
        rt = self.h.components.get("runtime")
        if rt is None:
            return
        self.bridge.run_async(rt.stop() if self.h.status.phase in RUNNING else rt.start())

    # list -----------------------------------------------------------------------------------------------------------
    def _row_changed(self, row: int) -> None:
        if row < 0 or row >= len(self.keys):
            return
        key = self.keys[row]
        if key.startswith("chat:"):
            chat = key[5:]
            page = self._page(chat)
            self.unread.pop(chat, None)
            self.stack.setCurrentWidget(self.holders[chat])
            page.input.setFocus()
        else:
            self.stack.setCurrentWidget(self.shells[key])
        self.refresh_rows()

    def _filter(self, text: str) -> None:
        q = text.strip().lower()
        for i in range(self.nav.count()):
            d = self.nav.item(i).data(ROW) or {}
            hay = f"{d.get('title', '')} {d.get('subtitle', '')}".lower()
            self.nav.setRowHidden(i, bool(q) and q not in hay)

    def _journal(self, line: str) -> None:
        self.last_journal = (line, time.time())

    def subtitles(self) -> dict[str, tuple[str, bool]]:
        """Live preview line per page (the pinned rows and the settings rows); the flag marks an alert."""
        h, st, cfg = self.h, self.h.status, self.h.config
        out: dict[str, tuple[str, bool]] = {}

        def put(key: str, fn: Callable[[], tuple[str, bool]]) -> None:
            try:
                out[key] = fn()
            except Exception:  # noqa: BLE001 - a broken area must not break the list
                out[key] = ("", False)

        put("model", lambda: (f"{cfg.provider} · {cfg.model}" if cfg.providerConfigured else tr("sub.model.none"),
                              not (cfg.providerConfigured or self._slow("key", lambda: has_model_key(h)))))
        put("agent", lambda: (f"{tr('phase.' + st.phase)} · {cfg.runMode}", st.phase == "failed"))
        put("telegram", lambda: (tr("tg.state.ready") if h.telegram and h.telegram.connected
                                 else tr("tg.state.signed_out"), False))

        def bot() -> tuple[str, bool]:
            b = h.components.get("bot")
            if b is None:
                return tr("area.unavailable"), False
            ident = b.identity() or {}
            name = f"@{ident['username']}" if ident.get("username") else tr("sub.bot.none")
            return (f"{name} · {tr('sub.bot.paired')}" if ident.get("paired") else name), False

        def schedules() -> tuple[str, bool]:
            hub = h.components.get("automation")
            items = [a for a in hub.automations.all if not a.paused] if hub else []
            return (tr("sub.schedules", n=len(items)) if items else tr("sub.schedules.none")), False

        put("bot", bot)
        put("schedules", schedules)
        put("dictation", lambda: (tr("sub.dictation"), False))
        put("windows", lambda: (tr("sub.windows"), False))
        put("memory", lambda: (tr("sub.memory"), False))
        put("skills", lambda: self._skills_sub())
        put("secrets", lambda: (tr("sub.secrets", n=self._slow("env", lambda: len(h.secrets.env_names()))), False))
        put("activity", lambda: (self.last_journal[0] or tr("sub.activity"), False))
        put("about", lambda: (tr("sub.about"), False))
        return out

    def _skills_sub(self) -> tuple[str, bool]:
        mgr = self.h.components.get("packs")
        on = mgr.enabled_total() if mgr is not None else 0
        return (tr("sub.skills", n=on) if on else tr("sub.skills.none")), False

    SLOW_TTL = 15.0

    def _slow(self, key: str, fn: Callable[[], object]) -> object:
        """A lookup that reads protected files (a key check, the secret store's folder): the rows refresh every 3 s,
        so its answer is reused for SLOW_TTL seconds."""
        cache = self.__dict__.setdefault("_slow_cache", {})
        hit = cache.get(key)
        now = time.monotonic()
        if hit is None or now - hit[0] > self.SLOW_TTL:
            hit = cache[key] = (now, fn())
        return hit[1]

    def refresh_rows(self) -> None:
        subs = self.subtitles()
        st = self.h.status
        for i, key in enumerate(self.keys):
            item = self.nav.item(i)
            old = item.data(ROW) or {}
            d = dict(old)
            if key.startswith("chat:"):
                chat = key[5:]
                page = self.pages.get(chat)
                msgs = self._messages(chat)
                if page is not None:
                    text, at, mine = page.last_preview()
                elif msgs:
                    m = msgs[-1]
                    text, at, mine = plain(str(m.get("text", ""))), m.get("at"), m.get("role") == "user"
                else:
                    text, at, mine = tr("chat.empty.title"), None, False
                title = chat_name(chat, msgs)
                glyph = chat_glyph(chat)
                n = self.unread.get(chat, 0)
                letter = "" if glyph else (title[:1].upper() if msgs else "D")
                d.update(title=title, letter=letter, glyph=glyph, subtitle=text,
                         time=_when(at), checks=mine, pinned=chat in self.pins, online=st.phase == "ready",
                         badge=str(n) if n else "", alert=False)
                if page is not None:
                    if page.top.title.full_text() != title:
                        page.top.title.setText(title)
                    page.top.avatar.set_look(d.get("color", "blue"), letter, glyph)
            else:
                text, alert = subs.get(key, ("", False))
                when = ""
                if key == "activity" and self.last_journal[1]:
                    when = _when(self.last_journal[1])
                d.update(subtitle=text, time=when, badge="!" if alert else "", alert=alert, pinned=True)
                shell = self.shells.get(key)
                if shell is not None:
                    shell.top.set_subtitle(text)
            if d != old:                                  # an unchanged row needs no repaint (this runs every 3 s)
                item.setData(ROW, d)
        self.settings.refresh(subs)
        if self.side.search.text():
            self._filter(self.side.search.text())

    # window ---------------------------------------------------------------------------------------------------------
    def show_update(self, status: dict) -> None:
        """Show or hide "Update Dictator to x.y.z" under the chat list (a skipped version stays hidden)."""
        release = status.get("available") or {}
        self.side.update_btn.show_version(None if status.get("skipped") else release.get("version"))

    def open_update(self) -> None:
        from .update_ui import open_update_dialog

        if self.isHidden() or self.isMinimized():
            self.showNormal()
        open_update_dialog(self, self.h, self.bridge)

    def show_page(self, key: str) -> None:
        """Open a row ("chat" = the newest desktop chat, "chat:<id>", "schedules", "activity") or Settings
        ("settings", or one of its sections; the old "home" page is the settings home now)."""
        if key == "chat":
            key = "chat:" + self._newest_chat()
        elif key.startswith("local-") or key == BOT_CHAT:
            key = "chat:" + key
        if key in self.keys:
            self.side.search.clear()
            row = self.keys.index(key)
            if self.nav.currentRow() == row:
                self._row_changed(row)
            else:
                self.nav.setCurrentRow(row)
        elif key in self.SETTINGS:
            self.open_settings(None if key in ("settings", "home") else key)
        self.show()
        self.raise_()
        self.activateWindow()

    def open_settings(self, section: str | None = None) -> None:
        self.settings.open(section)
        self.open_settings_view()

    def open_settings_view(self) -> None:
        """Settings fills the right pane; no chat-list row is selected meanwhile."""
        self.nav.blockSignals(True)
        self.nav.setCurrentRow(-1)
        self.nav.clearSelection()
        self.nav.blockSignals(False)
        self.stack.setCurrentWidget(self.settings)
        self.refresh_rows()

    def start_guide(self) -> None:
        """The step-by-step setup (first run, or the "Setup guide" row)."""
        self.settings.start_guide()
        self.show()
        self.raise_()
        self.activateWindow()

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        theme.dark_title_bar(self, theme.current().night)
        QTimer.singleShot(0, self._fit_side)
        if hasattr(self, "_timer"):
            self.refresh_rows()                           # the tick skips the rows while the window is hidden

    PAGE_ROOM = 500        # the chat list gives way (down to its minimum) before the page gets narrower than this

    def _fit_side(self) -> None:
        if not alive(self) or not self.split.isVisible():
            return
        total = self.split.width() - self.split.handleWidth()
        want = max(self.side.minimumWidth(), min(self.side_width, total - self.PAGE_ROOM))
        if total > 0 and self.split.sizes()[0] != want:
            self.split.setSizes([want, total - want])

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        if not hasattr(self, "drawer"):
            return
        QTimer.singleShot(0, self._fit_side)          # after the layout has given the splitter its new width
        if self.drawer.isVisible():
            self.drawer.setGeometry(self.centralWidget().rect())
            self.drawer.panel.setFixedHeight(self.drawer.height())

    def changeEvent(self, e) -> None:  # noqa: N802
        super().changeEvent(e)
        if e.type() == QEvent.Type.WindowStateChange and hasattr(self, "_timer") and not self.isMinimized():
            self.refresh_rows()                           # restored: the tick skipped the rows while minimized
        if e.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            row = self.nav.currentRow()
            key = self.keys[row] if 0 <= row < len(self.keys) else ""
            if key.startswith("chat:") and self.unread.pop(key[5:], None):
                self.refresh_rows()

    def closeEvent(self, e) -> None:  # noqa: N802 - hide to the tray, like the macOS menu bar app
        e.ignore()
        self.hide()


def _when(at: float | None) -> str:
    """Row time like a messenger: HH:MM today, a weekday this week, else the date."""
    if not at:
        return ""
    t = time.localtime(at)
    if time.strftime("%Y%m%d", t) == time.strftime("%Y%m%d"):
        return time.strftime("%H:%M", t)
    if (time.time() - at) / 86400 < 6:
        return tr("weekday." + str(t.tm_wday))
    return time.strftime("%d.%m.%y", t)


def alive(obj) -> bool:
    try:
        import shiboken6

        return shiboken6.isValid(obj)
    except Exception:  # noqa: BLE001
        return False


def _msg_key(m: dict) -> tuple:
    return m.get("role"), m.get("text"), m.get("at")


def appended(old: list[dict], new: list[dict]) -> list[dict] | None:
    """The messages `new` adds after `old` when the saved history only grew; None when it was rewritten."""
    if not old or len(new) < len(old):
        return None
    keys = [_msg_key(m) for m in old]
    for end in range(len(new), len(old) - 1, -1):            # newest first: usually a message or two were added
        if _msg_key(new[end - 1]) == keys[-1] and [_msg_key(m) for m in new[end - len(old):end]] == keys:
            return new[end:]
    return None


def confirm_box(parent: QWidget, text: str, action: str, danger: bool = False) -> bool:
    """A question with a verb on the button ("Remove", "Sign out") and Cancel — translated, unlike Qt's Yes/No.
    For a destructive action Enter picks Cancel; Esc always cancels."""
    box = QMessageBox(parent)
    box.setWindowTitle(tr("app.name"))
    box.setIcon(QMessageBox.Icon.Warning if danger else QMessageBox.Icon.Question)
    box.setText(text)
    yes = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(tr("btn.cancel"), QMessageBox.ButtonRole.RejectRole)
    box.setEscapeButton(cancel)
    if danger:
        theme.mark(yes, danger=True)
        box.setDefaultButton(cancel)
    else:
        theme.mark(yes, primary=True)
        box.setDefaultButton(yes)
    box.exec()
    chosen = box.clickedButton() is yes
    box.deleteLater()
    return chosen


def ask_text(parent: QWidget, title: str, label: str, text: str = "", password: bool = False,
             ok: str | None = None) -> str | None:
    """QInputDialog with translated buttons; None when cancelled."""
    dlg = QInputDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setLabelText(label)
    dlg.setTextValue(text)
    dlg.setOkButtonText(ok or tr("btn.save"))
    dlg.setCancelButtonText(tr("btn.cancel"))
    if password:
        dlg.setTextEchoMode(QLineEdit.EchoMode.Password)
    dlg.setMinimumWidth(380)
    value = dlg.textValue() if dlg.exec() == QDialog.DialogCode.Accepted else None
    if password:
        dlg.setTextValue("")                      # don't leave a secret in the field until Qt frees it
    dlg.deleteLater()
    return value


def _schedules_page(h: Harness, bridge: Bridge, window: MainWindow) -> QWidget:
    from .schedules import build

    return build(h, bridge, window)
