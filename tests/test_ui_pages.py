"""The area settings pages build against a real harness (offscreen Qt), and degrade when a component is missing."""
from __future__ import annotations

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402

PAGES = {
    "ui.telegram": ("telegram_account", "telegram_permissions", "telegram_activity"),
    "ui.bot": ("bot",),
    "ui.dictation": ("dictation",),
    "ui.winctl": ("winctl",),
    "ui.memory": ("memory",),
    "ui.packs": ("packs",),
}


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _delete_later(qapp):
    """Outside an event loop deleteLater() never runs: without this every test's windows pile up and the later
    tests build theirs next to thousands of old widgets."""
    yield
    from PySide6.QtCore import QCoreApplication, QEvent

    qapp.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def harness(tmp_path, monkeypatch, qapp):
    monkeypatch.setenv("DICTATOR_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    from dictator.app import pages
    from dictator.app.wiring import build_harness

    h = build_harness(headless=True)
    pages.register(h)
    return h


@pytest.fixture
def bridge(harness):
    from dictator.app.bridge import Bridge

    return Bridge(harness)


def _texts(widget: QWidget) -> str:
    return "\n".join(lbl.text() for lbl in widget.findChildren(QLabel))


def test_register_sets_every_factory(harness):
    for key in PAGES:
        assert callable(harness.components[key])


def test_register_keeps_an_area_page(harness):
    from dictator.app import pages

    own = object()
    harness.components["ui.bot"] = own
    pages.register(harness)
    assert harness.components["ui.bot"] is own


@pytest.mark.parametrize("key", list(PAGES))
def test_page_builds(harness, bridge, qapp, key):
    for component in PAGES[key]:
        assert harness.components.get(component) is not None, f"{component} not installed"
    page = harness.components[key](harness, bridge)
    assert isinstance(page, QWidget)
    page.resize(900, 700)
    page.show()
    qapp.processEvents()
    page.close()
    page.deleteLater()
    qapp.processEvents()


@pytest.mark.parametrize("key", list(PAGES))
def test_page_without_component(harness, bridge, qapp, key):
    from dictator.app.i18n import tr

    for component in PAGES[key]:
        harness.components.pop(component, None)
    page = harness.components[key](harness, bridge)
    assert tr("area.unavailable") in _texts(page)
    page.deleteLater()
    qapp.processEvents()


def test_main_window_shows_area_pages(harness, bridge, qapp):
    from dictator.app.i18n import tr
    from dictator.app.window import MainWindow

    win = MainWindow(harness, bridge)
    for key in ("telegram", "bot", "dictation", "windows", "memory", "skills"):
        win.show_page(key)
        qapp.processEvents()
        assert win.stack.currentWidget() is win.settings
        assert win.settings.currentWidget() is win.settings.shells[key]
        assert tr("area.unavailable") not in _texts(win.settings.currentWidget()), key
    win.hide()
    win.deleteLater()
    qapp.processEvents()


def test_telegram_permission_tightening_saves_without_asking(harness, bridge):
    from dictator.app.pages.telegram import PermissionsTab

    store = harness.components["telegram_permissions"]
    tab = PermissionsTab(harness, store)
    action = next(a for a, r in store.load().actions.items() if r == "allow")
    assert tab.apply(["set", action, "deny"])
    assert store.load().rule(action) == "deny"
    assert tab.apply(["block", "@someone"])
    assert "@someone" in store.load().blockedChats
    tab.deleteLater()


def test_memory_page_lists_items(harness, bridge, qapp):
    from dictator.app.pages.memory import MemoryPage

    memory = harness.components["memory"]
    memory.remember("Likes green tea", "preference", "test")
    memory.remember("[[Anna]] is their sister", "person", "test")
    memory.remember("Anna lives in Berlin", "person", "test")
    page = MemoryPage(harness, bridge, memory)
    texts = [page.notes.list.item(i).text() for i in range(page.notes.list.count())]
    assert "Likes green tea" in texts
    assert any(t.startswith("Anna") for t in texts)                       # the page made by [[Anna]]
    page.notes.show_node("p:anna")
    html = page.notes.reader.toHtml()
    assert "Anna lives in Berlin" in html and "link:3:anna" in html          # unlinked mention, one click to link
    assert page.graph.view.nodes and any(e[2] == "mention" for e in page.graph.view.edges)
    page.notes.follow("link:3:anna")                                        # no harness loop here: an error note
    page.deleteLater()
    qapp.processEvents()


def test_graph_view_settles_and_stops(qapp):
    from PySide6.QtCore import QPointF

    from dictator.app.graph_view import GraphView

    view = GraphView()
    view.resize(500, 400)
    nodes = [{"id": f"n:{i}", "type": "note", "kind": "fact", "label": f"note {i}"} for i in range(30)]
    nodes.append({"id": "p:x", "type": "page", "kind": "page", "label": "X"})
    edges = [{"source": f"n:{i}", "target": "p:x", "type": "link"} for i in range(30)]
    view.set_data(nodes, edges)
    view.show()
    for _ in range(400):
        if not view.sim.moving:
            break
        view._frame()
    assert not view.sim.moving                                          # cools down by itself: no idle CPU
    xs, ys = view.sim.positions()
    hub = view.index["p:x"]
    pos = view.to_screen(xs[hub], ys[hub])
    assert view.node_at(QPointF(pos)) == hub
    picked = []
    view.selected.connect(picked.append)
    view.select("p:x", center=False)
    assert view.chosen == hub
    view.set_data(nodes[:10] + nodes[-1:], edges[:10])                   # reload keeps known positions
    assert abs(view.sim.positions()[0][view.index["p:x"]] - xs[hub]) < 1e-6
    view.grab()                                                          # paints without errors
    view.close()
    view.deleteLater()
    qapp.processEvents()


def test_new_chat_keeps_the_old_one(harness, bridge, qapp):
    from dictator.app.window import MainWindow

    harness.components["history"].append("local-1", "user", "Birinchi suhbat")
    win = MainWindow(harness, bridge)
    assert win.chat_ids() == ["local-1"]
    win.new_chat()
    ids = win.chat_ids()
    assert len(ids) == 2 and ids[1] == "local-1" and ids[0] != "local-1"
    win.new_chat()                                    # the empty new chat is reused, not stacked
    assert len(win.chat_ids()) == 2
    assert harness.components["history"].messages("local-1")[0]["text"] == "Birinchi suhbat"
    win.deleteLater()
    qapp.processEvents()


def test_messages_for_desktop_chats_are_delivered(harness, bridge, qapp):
    import asyncio

    from dictator.app.window import MainWindow
    from dictator.contracts import AssistantMessage

    win = MainWindow(harness, bridge)
    delivered = asyncio.run(win._deliver(AssistantMessage(chat="local-1", text="Ertalabki hisobot tayyor")))
    assert delivered
    qapp.processEvents()
    assert harness.components["history"].messages("local-1")[-1]["text"] == "Ertalabki hisobot tayyor"
    assert not asyncio.run(win._deliver(AssistantMessage(chat="-268268", text="bot")))
    win.deleteLater()
    qapp.processEvents()


def test_schedules_page_lists_jobs(harness, bridge, qapp):
    import datetime as dt

    from dictator.app.schedules import SchedulesPage

    hub = harness.components["automation"]
    hub.automations.schedule("Ertalabki hisobot", "Xabarlarni ko'rib chiq", every_minutes=1440,
                             at=dt.datetime.now().astimezone() + dt.timedelta(hours=1), report_to="local-1")
    page = SchedulesPage(harness, bridge, hub)
    assert page.tree.topLevelItemCount() == 1
    assert page.tree.topLevelItem(0).text(0) == "Ertalabki hisobot"
    page.deleteLater()
    qapp.processEvents()


def test_schedules_page_marks_an_acting_watch_and_can_calm_it(harness, bridge, qapp):
    from dictator.app.schedules import SchedulesPage

    hub = harness.components["automation"]
    item = hub.automations.watch("-100200", title="Hujjatlar", instructions="Havolani yuklab, javob qilib yubor.",
                                 report_to="local-1", act=True)
    page = SchedulesPage(harness, bridge, hub)
    row = page.tree.topLevelItem(0)
    assert row.text(0) == "⚡ Hujjatlar" and row.toolTip(0).startswith("⚡")
    page.tree.setCurrentItem(row)
    qapp.processEvents()
    assert not page.calm_btn.isHidden()
    page.calm_btn.click()
    qapp.processEvents()
    assert hub.automations.store.find(item.id).act is False
    assert page.tree.topLevelItem(0).text(0) == "👁 Hujjatlar" and page.calm_btn.isHidden()
    page.deleteLater()
    qapp.processEvents()


# --- UI review regressions ------------------------------------------------------------------------------------------


def _visit_all(win, qapp):
    for i in range(len(win.keys)):
        win.nav.setCurrentRow(i)
        qapp.processEvents()
    for key in ("settings", *win.settings.shells):
        win.show_page(key)
        qapp.processEvents()
    win.start_guide()
    for step in range(7):
        win.settings.guide_go(step)
        qapp.processEvents()
    win.settings.close_guide()


def test_window_can_shrink_to_its_minimum(harness, bridge, qapp):
    """No page (Telegram tabs, a long chat title, the agent cards) may push the window's minimum size up."""
    from dictator.app.window import MainWindow

    harness.components["history"].append("local-1", "user", "Juda uzun birinchi xabar " * 8)
    win = MainWindow(harness, bridge)
    win.resize(1400, 900)
    win.show()
    _visit_all(win, qapp)
    hint = win.minimumSizeHint()
    assert hint.width() <= 760 and hint.height() <= 520, hint
    win.hide()
    win.deleteLater()
    qapp.processEvents()


def test_side_panel_gives_way_on_a_narrow_window(harness, bridge, qapp):
    import time

    from dictator.app.window import MainWindow

    win = MainWindow(harness, bridge)
    win.resize(760, 520)
    win.show()
    for _ in range(5):
        qapp.processEvents()
        time.sleep(0.01)
    assert win.split.sizes()[0] == win.side.minimumWidth()
    win.resize(1300, 800)
    for _ in range(5):
        qapp.processEvents()
        time.sleep(0.01)
    assert win.split.sizes()[0] == win.side_width
    win.hide()
    win.deleteLater()
    qapp.processEvents()


def test_drawer_closes_on_escape_and_keeps_tab_inside(harness, bridge, qapp):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    from dictator.app.window import MainWindow

    win = MainWindow(harness, bridge)
    win.show()
    win.open_drawer()
    qapp.processEvents()
    assert win.drawer.isVisible()
    assert win.drawer.focusNextPrevChild(True)            # Tab is handled by the drawer, not the page behind
    QApplication.sendEvent(win.drawer, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                                 Qt.KeyboardModifier.NoModifier))
    assert win.drawer.closing or not win.drawer.isVisible()            # it slides out (150 ms), then hides
    QApplication.sendEvent(win.drawer, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                                 Qt.KeyboardModifier.NoModifier))   # a second Esc changes nothing
    deadline = time.monotonic() + 2
    while win.drawer.isVisible() and time.monotonic() < deadline:
        qapp.processEvents()
    assert not win.drawer.isVisible() and not win.drawer.closing
    win.open_drawer()                                                   # reopens from closed, fully shaded
    qapp.processEvents()
    assert win.drawer.isVisible() and not win.drawer.closing
    win.drawer.close_drawer()
    win.open_drawer()                                                   # reopened while sliding out: stays open
    deadline = time.monotonic() + 2
    while win.drawer._anim.state() == win.drawer._anim.State.Running and time.monotonic() < deadline:
        qapp.processEvents()
    assert win.drawer.isVisible() and win.drawer._shade == 1.0
    win.hide()
    win.deleteLater()
    qapp.processEvents()


def test_deleting_another_chat_keeps_the_open_page(harness, bridge, qapp, monkeypatch):
    from dictator.app import window as w

    harness.components["history"].append("local-1", "user", "Birinchi")
    harness.components["history"].append("local-2", "user", "Ikkinchi")
    win = w.MainWindow(harness, bridge)
    win.show_page("model")
    win.delete_chat("local-2", ask=False)
    assert win.stack.currentWidget() is win.settings
    assert win.settings.currentWidget() is win.settings.shells["model"]
    assert "local-2" not in win.chat_ids()
    win.show_page("chat:local-1")
    win.delete_chat("local-2", ask=False)                 # already gone: nothing changes
    assert win.stack.currentWidget() is win.holders["local-1"]
    win.hide()
    win.deleteLater()
    qapp.processEvents()


def test_graph_view_drag_survives_reloads_and_hiding(qapp):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    from dictator.app.graph_view import GraphView

    def mouse(kind, pos, buttons=Qt.MouseButton.LeftButton):
        return QMouseEvent(kind, QPointF(pos), QPointF(pos), Qt.MouseButton.LeftButton, buttons,
                           Qt.KeyboardModifier.NoModifier)

    view = GraphView()
    view.resize(500, 400)
    nodes = [{"id": f"n:{i}", "type": "note", "kind": "fact", "label": f"note {i}"} for i in range(25)]
    edges = [{"source": f"n:{i}", "target": "n:0", "type": "link"} for i in range(1, 25)]
    view.set_data(nodes, edges)
    view.show()
    view._settle(2.0)
    xs, ys = view.sim.positions()
    last = view.index["n:24"]
    at = view.to_screen(xs[last], ys[last])
    view.mousePressEvent(mouse(QEvent.Type.MouseButtonPress, at))
    view.mouseMoveEvent(mouse(QEvent.Type.MouseMove, at + QPointF(30, 30)))
    assert view._drag == last and view.sim.target > 0
    view.set_data(nodes[:10], edges[:9])                     # memory changed mid-drag: the drag ends cleanly
    assert view._drag == -1 and view.sim.target == 0
    view.mouseMoveEvent(mouse(QEvent.Type.MouseMove, at + QPointF(40, 40)))
    view.grab()                                              # no stale index while painting
    sig = view._sig
    sim = view.sim
    view.set_data(nodes[:10], edges[:9])                     # the same data again changes nothing
    assert view.sim is sim and view._sig == sig

    xs, ys = view.sim.positions()
    at = view.to_screen(xs[1], ys[1])
    view.mousePressEvent(mouse(QEvent.Type.MouseButtonPress, at))
    view.mouseMoveEvent(mouse(QEvent.Type.MouseMove, at + QPointF(30, 30)))
    assert view._drag == 1
    view.hide()                                              # hidden mid-drag: the release never comes
    assert view._drag == -1 and view.sim.target == 0
    view.show()
    for _ in range(2000):
        if not view.sim.moving:
            break
        view._frame()
    assert not view.sim.moving                               # cools down: no endless 60 fps
    view.mousePressEvent(mouse(QEvent.Type.MouseButtonPress, at))
    view.mouseMoveEvent(mouse(QEvent.Type.MouseMove, at + QPointF(20, 0), Qt.MouseButton.NoButton))
    assert view._press is None                               # a release that went elsewhere doesn't keep dragging
    view.close()
    view.deleteLater()
    qapp.processEvents()


def test_newest_chat_is_the_latest_message_even_under_a_pin(harness, bridge, qapp):
    import time as _time

    from dictator.app.window import MainWindow

    hist = harness.components["history"]
    hist.append("local-1", "user", "Eski")
    _time.sleep(0.01)
    hist.append("local-2", "user", "Yangi")
    win = MainWindow(harness, bridge)
    win.pin_chat("local-1")
    assert win.chat_ids()[0] == "local-1"
    assert win._newest_chat() == "local-2"
    win.hide()
    win.deleteLater()
    qapp.processEvents()


def test_any_chat_can_be_pinned_on_top(harness, bridge, qapp):
    import json
    import time as _time

    from dictator.app.i18n import tr
    from dictator.app.window import ROW, MainWindow

    hist = harness.components["history"]
    for chat in ("local-1", "local-2", "local-3"):
        hist.append(chat, "user", f"Salom {chat}")
        _time.sleep(0.01)
    win = MainWindow(harness, bridge)
    assert win.chat_ids() == ["local-3", "local-2", "local-1"]
    win.show_page("chat:local-2")
    win.pin_chat("local-1")
    assert win.chat_ids() == ["local-1", "local-3", "local-2"]
    assert win.keys[len(win.PINNED)] == "chat:local-1"
    assert win.keys[win.nav.currentRow()] == "chat:local-2"           # the open chat stays selected
    assert win.nav.item(len(win.PINNED)).data(ROW)["pinned"]
    assert not win.nav.item(len(win.PINNED) + 1).data(ROW)["pinned"]
    win._chat_activity("local-3")                                       # activity never lifts above a pin
    win._chat_activity("local-1")
    assert win.chat_ids()[0] == "local-1"
    win.new_chat()                                                      # a new chat goes under the pins
    assert win.chat_ids()[0] == "local-1" and win.chat_ids()[1].startswith("local-")
    saved = json.loads(harness.paths.state_file("pinned-chats.json").read_text(encoding="utf-8"))
    assert saved == ["local-1"]
    win.toggle_pin("local-3")                                           # the newest pin goes first
    assert win.pins == ["local-3", "local-1"]
    assert win.chat_ids()[:2] == ["local-3", "local-1"]
    win.pin_chat("local-1", False)                                      # back among the others by its last message
    assert win.chat_ids()[0] == "local-3" and win.chat_ids()[-1] == "local-1"
    page = win._page("local-3")
    page._pin_look()
    assert page.pin_action.isVisible() and page.pin_action.text() == tr("chat.unpin")
    win.hide()
    win.deleteLater()
    qapp.processEvents()

    again = MainWindow(harness, bridge)                                 # pins survive a restart
    assert again.pins == ["local-3"] and again.chat_ids()[0] == "local-3"
    again.delete_chat("local-3", ask=False)                             # deleting a chat drops its pin
    assert again.pins == []
    assert json.loads(harness.paths.state_file("pinned-chats.json").read_text(encoding="utf-8")) == []
    again.hide()
    again.deleteLater()
    qapp.processEvents()


def test_slash_command_without_an_agent_explains_instead_of_crashing(harness, bridge, qapp, monkeypatch):
    from dictator.app import window as w

    shown: list[str] = []
    monkeypatch.setattr(w.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    harness.turns = None
    page = w.ChatPage(harness, bridge)
    page.input.setPlainText("/help")
    page.send()
    assert shown and not page.busy
    page.deleteLater()
    qapp.processEvents()



def test_chat_header_sets_this_chats_model_and_bypass(harness, bridge, qapp, monkeypatch):
    from dictator.app import window as w

    harness.components["seal"].migrate()                 # the app does this at start (bypass "on" is sealed)
    harness.config_store.set(provider="openrouter", model="anthropic/claude-sonnet-5.5")
    page = w.ChatPage(harness, bridge, "local-7")
    other = w.ChatPage(harness, bridge, "local-8")
    assert page.model_button.text() == "claude-sonnet-5.5"
    button = page.model_button
    button._models, button._loaded_for = [{"id": "openai/gpt-5.5"}, {"id": "google/gemini-3-pro"}], "openrouter"
    button._fill()
    texts = [a.text() for a in button.menu().actions()]
    assert any("anthropic/claude-sonnet-5.5" in t for t in texts) and "google/gemini-3-pro" in texts
    next(a for a in button.menu().actions() if a.text() == "openai/gpt-5.5").trigger()
    assert harness.chat_settings.model_for("local-7", "openrouter") == "openai/gpt-5.5"
    assert page.model_button.text() == "gpt-5.5" and other.model_button.text() == "claude-sonnet-5.5"

    asked: list[str] = []
    monkeypatch.setattr(w, "confirm_box", lambda *a, **k: asked.append(a[1]) or False)
    page.bypass_button.choose("on")                     # declined: nothing changes
    assert asked and harness.chat_settings.bypass_choice("local-7") == "default"
    monkeypatch.setattr(w, "confirm_box", lambda *a, **k: True)
    page.bypass_button.choose("on")
    assert harness.bypass_permissions("local-7") and page.bypass_button.text().startswith("⚡ ")
    assert not harness.bypass_permissions("local-8") and other.bypass_button.text() == "⚡"
    page.bypass_button.choose("default")
    assert not harness.bypass_permissions("local-7")
    for p in (page, other):
        p.deleteLater()
    qapp.processEvents()


def test_chat_header_texts_exist_in_every_language():
    from dictator.app.i18n import STRINGS

    keys = [k for k in STRINGS if k.startswith(("chat.model.", "chat.bypass."))]
    assert len(keys) > 15
    for key in keys:
        assert all(STRINGS[key].get(lang) for lang in ("uz", "en", "ru")), key

def test_windows_page_picks_which_chrome_and_keeps_the_token(harness, bridge, qapp, monkeypatch):
    from dictator.app.i18n import tr
    from dictator.winctl import chrome

    monkeypatch.setattr(chrome, "extension_profiles", lambda user_data: [])        # no extension in this test
    monkeypatch.setattr(chrome, "chrome_installed", lambda: True)
    page = harness.components["ui.winctl"](harness, bridge)
    page.show()
    qapp.processEvents()
    component = harness.components["chrome"]
    assert page.chrome_mode.count() == len(chrome.MODES) and page.chrome_mode.currentData() == "auto"
    assert tr("win.chrome.why.no_extension") in page.chrome_where.text()
    assert not page.chrome_store.isHidden() and page.chrome_retry.isHidden()
    page.chrome_mode.setCurrentIndex(page.chrome_mode.findData("incognito"))
    assert component.mode() == "incognito" and component.plan().kind == "incognito"
    assert page.chrome_store.isHidden()
    page.chrome_token.setText("abc-123")
    page.save_chrome_token()
    assert component.has_token() and page.chrome_token.text() == ""
    assert page.chrome_token.placeholderText() == tr("win.chrome.token.saved")
    page.clear_chrome_token()
    assert not component.has_token() and not page.chrome_token_clear.isEnabled()
    page.close()
    page.deleteLater()
    qapp.processEvents()


def test_chrome_texts_exist_in_every_language():
    from dictator.app.i18n import STRINGS

    keys = [k for k in STRINGS if k.startswith("win.chrome.")]
    assert len(keys) > 25
    for key in keys:
        assert all(STRINGS[key].get(lang) for lang in ("uz", "en", "ru")), key


def test_attachments_respect_the_message_limits(harness, bridge, qapp, monkeypatch, tmp_path):
    from dictator.app import window as w

    notices: list[str] = []
    monkeypatch.setattr(w.QMessageBox, "information", lambda *a, **k: notices.append(a[2]))
    monkeypatch.setattr(w, "MAX_FILE_BYTES", 10)
    small, big = tmp_path / "a.txt", tmp_path / "b.txt"
    small.write_bytes(b"12345")
    big.write_bytes(b"x" * 50)
    page = w.ChatPage(harness, bridge)
    page.add_files([str(small), str(big)])
    assert [a["name"] for a in page.attachments] == ["a.txt"]
    assert notices and "b.txt" in notices[0]
    page.deleteLater()
    qapp.processEvents()


def test_secret_names_are_validated(harness, bridge, qapp, monkeypatch):
    from dictator.app import window as w

    warnings: list[str] = []
    answers = iter(["my-key"])
    monkeypatch.setattr(w, "ask_text", lambda *a, **k: next(answers))
    monkeypatch.setattr(w.QMessageBox, "warning", lambda *a, **k: warnings.append(a[2]))
    page = w.SecretsPage(harness)
    page.add()
    assert warnings and harness.secrets.env_names() == []
    answers = iter(["github_token", "s3cret"])
    page.add()
    assert harness.secrets.env_names() == ["GITHUB_TOKEN"]
    page.deleteLater()
    qapp.processEvents()


def test_destructive_confirmations_default_to_cancel(qapp, monkeypatch):
    from dictator.app import window as w

    seen = {}

    def fake_exec(box):
        seen["default"] = box.defaultButton().text()
        seen["escape"] = box.escapeButton().text()
        seen["buttons"] = [b.text() for b in box.buttons()]
        return 0

    monkeypatch.setattr(w.QMessageBox, "exec", fake_exec)
    assert not w.confirm_box(None, "Delete?", "Remove", danger=True)
    assert seen["default"] == seen["escape"] == w.tr("btn.cancel")
    assert "Remove" in seen["buttons"] and not any(b.replace("&", "") in ("Yes", "No") for b in seen["buttons"])


def test_review_button_is_not_styled_as_destructive(harness, bridge, qapp):
    from PySide6.QtWidgets import QPushButton

    from dictator.app.i18n import tr
    from dictator.app.window import AreaPage

    page = AreaPage(harness, bridge, "memory", tr("page.memory"))
    review = next(b for b in page.findChildren(QPushButton) if b.text() == tr("mem.review"))
    assert review.property("danger") is not True
    page.deleteLater()
    qapp.processEvents()


# --- chat list, Settings, setup guide, conversations from the bot ---------------------------------------------------


def _wait(qapp, cond, seconds=5.0):
    import time

    deadline = time.time() + seconds
    while not cond() and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)


def test_chat_list_holds_only_conversations_and_the_pinned_pages(harness, bridge, qapp):
    from dictator.app.window import MainWindow

    harness.components["history"].append("local-1", "user", "Salom")
    win = MainWindow(harness, bridge)
    assert win.keys[:2] == ["schedules", "activity"]
    assert all(k.startswith("chat:") for k in win.keys[2:])
    for key in ("home", "model", "agent", "telegram", "bot", "dictation", "windows", "memory", "secrets", "about"):
        assert key not in win.keys
    assert win.keys[win.nav.currentRow()] == "chat:local-1"   # opens on the newest chat, not a pinned page
    win.deleteLater()
    qapp.processEvents()


def test_settings_holds_every_section_and_goes_back(harness, bridge, qapp):
    from dictator.app.window import MainWindow

    win = MainWindow(harness, bridge)
    win.show_page("settings")
    assert win.stack.currentWidget() is win.settings
    assert win.settings.currentWidget() is win.settings.home
    assert win.nav.currentRow() == -1                           # no chat row looks selected meanwhile
    assert set(win.settings.shells) == {"model", "agent", "memory", "secrets", "telegram", "bot", "dictation",
                                        "windows", "skills", "about"}
    win.settings.home_page.rows["agent"].clicked.emit()
    assert win.settings.currentWidget() is win.settings.shells["agent"]
    win.settings.shells["agent"].top.back.click()
    assert win.settings.currentWidget() is win.settings.home
    win.show_page("home")                                       # the old home page is the settings home now
    assert win.settings.currentWidget() is win.settings.home
    win.nav.setCurrentRow(win.keys.index("schedules"))
    assert win.stack.currentWidget() is win.shells["schedules"]
    win.hide()
    win.deleteLater()
    qapp.processEvents()


def test_first_run_opens_the_setup_guide_once(harness, bridge, qapp):
    from dictator.app import settings_page as sp
    from dictator.app.window import MainWindow

    assert sp.needs_guide(harness)
    win = MainWindow(harness, bridge)
    win.start_guide()
    area = win.settings
    assert area.guiding and area.currentWidget() is area.welcome
    area.bars.next_btn.click()                                  # "Get started"
    assert area.currentWidget() is area.shells["model"]
    assert area.bars.stepper.current == 0
    assert area.bars.skip_btn.isVisibleTo(area.bars.foot) and not area.bars.next_btn.isVisibleTo(area.bars.foot)
    area.bars.skip_btn.click()                                  # the model is not set up yet: Skip, not Next
    assert area.currentWidget() is area.shells["agent"]
    win.show_page("telegram")                                   # a section of the guide opens as its step
    assert area.guide_step == sp.GUIDE.index("telegram") + 1
    area.guide_go(len(sp.GUIDE) + 1)
    assert area.currentWidget() is area.done
    area.bars.next_btn.click()                                  # "Open the chat"
    assert not area.guiding and win.stack.currentWidget() is not area
    assert sp.guide_finished(harness) and not sp.needs_guide(harness)
    assert area.shells["model"].top.back.isVisibleTo(area.shells["model"].top)   # the back arrows return
    win.hide()
    win.deleteLater()
    qapp.processEvents()


def test_guide_texts_exist_in_every_language():
    from dictator.app.i18n import STRINGS
    from dictator.app.settings_page import GUIDE

    keys = [f"{prefix}.{k}" for k in GUIDE for prefix in ("guide.why", "guide.what", "guide.short", "home.step")]
    keys += ["chat.src.bot_note", "chat.src.api_note", "page.settings"]
    for key in keys:
        assert set(STRINGS[key]) >= {"uz", "en", "ru"}, key


def test_bot_and_app_chats_are_listed_and_can_be_continued(harness, bridge, qapp, monkeypatch):
    from dictator.app import window as w
    from dictator.contracts import BOT_CHAT

    hist = harness.components["history"]
    hist.append("local-1", "user", "Desktop")
    hist.append(BOT_CHAT, "user", "Botdan salom")
    hist.append(BOT_CHAT, "assistant", "Salom!")
    hist.append("cli-7", "user", "CLI dan vazifa")

    def run_now(coro, on_done=None):                           # the turn runs right here, no harness thread
        import asyncio

        try:
            result = asyncio.run(coro)
        except BaseException as e:  # noqa: BLE001
            result = e
        if on_done is not None:
            on_done(result)

    monkeypatch.setattr(bridge, "run_async", run_now)
    win = w.MainWindow(harness, bridge)
    assert {"local-1", BOT_CHAT, "cli-7"} <= set(win.chat_ids())
    win.show_page("chat:" + BOT_CHAT)
    page = win.pages[BOT_CHAT]
    assert page.top.title.full_text() == w.tr("chat.src.bot") and page.banner is not None
    assert [m["text"] for m in page.messages] == ["Botdan salom", "Salom!"]
    sent: list[tuple[str, str]] = []

    class Turns:
        async def message(self, chat, text, **_kw):
            sent.append((chat, text))
            yield {"reply": "Davom etamiz"}

    monkeypatch.setattr(harness, "turns", Turns())
    monkeypatch.setattr(harness.status, "phase", "ready")
    page.input.setPlainText("Davom et")
    page.send()
    _wait(qapp, lambda: not page.busy)
    assert sent == [(BOT_CHAT, "Davom et")]                 # the same conversation, so the agent remembers it
    assert page.messages[-1]["text"] == "Davom etamiz"
    win.hide()
    win.deleteLater()
    qapp.processEvents()


def test_conversation_going_on_in_the_bot_shows_up(harness, bridge, qapp):
    import os

    from dictator.app.window import MainWindow
    from dictator.contracts import BOT_CHAT

    hist = harness.components["history"]
    hist.append("local-1", "user", "Desktop")
    win = MainWindow(harness, bridge)
    assert BOT_CHAT not in win.chat_ids()
    hist.append(BOT_CHAT, "user", "Telefondan yozdim")          # the bot talks while the window is open
    win._sync_chats()
    assert win.chat_ids()[0] == BOT_CHAT and win.unread.get(BOT_CHAT) is None   # the last message is the user's
    win.show_page("chat:" + BOT_CHAT)
    win.show_page("chat:local-1")
    entry = hist.append(BOT_CHAT, "assistant", "Javob tayyor")
    path = hist.folder / f"{BOT_CHAT}.json"
    os.utime(path, (entry["at"] + 5, entry["at"] + 5))            # a new mtime even on a coarse clock
    win._sync_chats()
    assert win.pages[BOT_CHAT].messages[-1]["text"] == "Javob tayyor"
    assert win.unread.get(BOT_CHAT) == 1
    win.hide()
    win.deleteLater()
    qapp.processEvents()


def test_idle_tick_leaves_unchanged_rows_and_the_hidden_window_alone(harness, bridge, qapp):
    from dictator.app.window import ROW, MainWindow

    harness.components["history"].append("local-1", "user", "Salom")
    win = MainWindow(harness, bridge)
    win.show()
    qapp.processEvents()
    changed: list[int] = []
    win.nav.model().dataChanged.connect(lambda top, _bottom, _roles=(): changed.append(top.row()))
    win._tick()
    assert changed == []                                       # nothing changed: no row is repainted
    win.unread["local-1"] = 2
    win._tick()
    assert changed                                             # a real change still updates its row
    win.hide()
    win.unread["local-1"] = 3
    changed.clear()
    win._tick()
    assert changed == []                                       # in the tray the tick doesn't touch the rows
    win.show()                                                 # ... and showing the window catches up at once
    qapp.processEvents()
    assert win.nav.item(win.keys.index("chat:local-1")).data(ROW)["badge"] == "3"
    win.hide()
    win.deleteLater()
    qapp.processEvents()


def test_setup_checks_are_not_restyled_when_nothing_changed(qapp, monkeypatch):
    from dictator.app.settings_page import CheckRow

    row = CheckRow("Model")
    calls: list[str] = []
    monkeypatch.setattr(row, "setStyleSheet", calls.append)
    row.set_done(False)
    row.set_done(False)
    assert len(calls) == 1
    row.set_done(True)
    assert len(calls) == 2 and row.done
    row.deleteLater()


@pytest.mark.parametrize("key", ["ui.bot", "ui.telegram"])
def test_page_polls_only_while_it_shows(harness, bridge, qapp, key):
    from PySide6.QtCore import QTimer

    page = harness.components[key](harness, bridge)
    timers = [t for t in page.findChildren(QTimer) if t.interval() in (1000, 1500)]
    assert timers
    assert not any(t.isActive() for t in timers)               # built but not shown: no polling
    page.show()
    qapp.processEvents()
    assert any(t.isActive() for t in timers)
    page.hide()
    qapp.processEvents()
    assert not any(t.isActive() for t in timers)
    page.deleteLater()
    qapp.processEvents()


MODELS = {"models": [{"id": "gpt-6.2-sol", "name": "GPT-6.2 Sol", "efforts": ["low", "medium", "high"],
                      "default_effort": "medium", "context": 400000},
                     {"id": "gpt-6-luna", "name": "GPT-6 Luna"}], "source": "live", "error": "", "current": ""}
USAGE = {"provider": "chatgpt", "source": "live", "plan": "plus", "account": "me@example.com", "error": "",
         "windows": [{"key": "5h", "label": "", "used_percent": 62.0, "resets_at": 1900000000.0, "window_minutes": 300,
                      "used": None, "limit": None, "unit": ""},
                     {"key": "week", "label": "", "used_percent": 18.0, "resets_at": 1900500000.0,
                      "window_minutes": 10080, "used": None, "limit": None, "unit": ""}],
         "credits": {"has_credits": True, "unlimited": False, "balance": "0"}, "limit_reached": False, "notes": [],
         "fetched_at": 1800000000.0, "extra": {}, "dictator": {"active": True, "requests": 37}}


def test_model_page_lists_models_and_draws_usage(harness, bridge, qapp):
    from dictator.app.model_page import ModelPage, UsageBar

    harness.config_store.set(provider="chatgpt", model="gpt-6-luna")
    page = ModelPage(harness, bridge)
    page._fill_models("chatgpt", MODELS)
    assert [page.model.itemText(i) for i in range(page.model.count())] == ["gpt-6.2-sol", "gpt-6-luna"]
    assert page.model.currentText() == "gpt-6-luna"                       # the configured model stays chosen
    page.model.setEditText("gpt-6.2-sol")
    info = page.model_info.text()
    assert "GPT-6.2 Sol" in info and "low, medium, high" in info and "400K" in info
    page._render_usage("chatgpt", USAGE)
    bars = page.windows.findChildren(UsageBar)
    assert [b.value for b in bars] == [62.0, 18.0]
    text = _texts(page)
    assert "62% " in text and "38% " in text and "Plus" in text and "bugun: 37 " in text and " / " not in text.split("bugun:")[1]
    assert not page.bridge_row.isVisibleTo(page) and not page.tokens.isVisibleTo(page)
    page.deleteLater()
    qapp.processEvents()


def test_model_page_claude_code_option(harness, bridge, qapp):
    from dictator.app.i18n import tr
    from dictator.app.model_page import CLAUDE_CODE, ModelPage

    page = ModelPage(harness, bridge)
    page.provider.setCurrentIndex(page.provider.findData(CLAUDE_CODE))
    assert page.cc_notice.isVisibleTo(page) and page.use_api.isVisibleTo(page)
    assert not page.form.isRowVisible(page.key) and not page.form.isRowVisible(page.base)   # no key, no address
    assert page.save_button.text() == tr("cc.save")
    page._fill_models(CLAUDE_CODE, {"models": [{"id": "default", "name": "Account default", "tag": "alias"},
                                               {"id": "opus", "name": "Opus", "tag": "alias"},
                                               {"id": "claude-opus-5-5", "name": "Claude Opus 5.5"}],
                                    "current": "opus", "source": "builtin", "error": "", "where": "settings"})
    assert page.model.currentText() == "opus"
    page._cc_status = {"installed": True, "version": "2.1.302", "model": "opus"}
    page._render_usage(CLAUDE_CODE, {
        "provider": CLAUDE_CODE, "source": "local", "windows": [], "credits": None, "notes": [], "error": "",
        "plan": "", "account": "", "limit_reached": False, "fetched_at": 1800000000.0,
        "extra": {"bridge": {"connected": False, "other": ""}, "tokens": {"files": 1, "5h": [], "7d": [], "today": [
            {"model": "claude-opus-5-5", "requests": 12, "input": 1200, "output": 34000, "cache_write": 1,
             "cache_read": 2_500_000, "cost": 1.25}]}},
        "dictator": {"active": False, "requests": 0, "limit": 0}})
    assert page.connect_btn.isVisibleTo(page) and not page.disconnect_btn.isVisibleTo(page)
    text = _texts(page)
    assert "2.1.302" in text and "claude-opus-5-5" in text and "34K" in text and "$1.25" in text
    page.model.setEditText("sonnet")
    page.claude_with_api_key()
    assert page.provider.currentData() == "anthropic" and page.model.currentText() == "claude-sonnet-5-5"
    page.deleteLater()
    qapp.processEvents()


def test_model_page_texts_exist_in_every_language():
    from dictator.app.i18n import STRINGS

    keys = [k for k in STRINGS if k.startswith(("usage.", "cc.", "model."))]
    assert len(keys) > 50
    for key in keys:
        assert all(STRINGS[key].get(lang) for lang in ("uz", "en", "ru")), key


def test_model_page_forgets_a_typed_key_when_the_provider_changes(harness, bridge, qapp):
    from dictator.app.model_page import CLAUDE_CODE, ModelPage

    harness.config_store.set(provider="openai", model="gpt-5.5")
    page = ModelPage(harness, bridge)
    page._fill_models("openai", MODELS)
    page.key.setText("sk-typed-for-openai")
    page.provider.setCurrentIndex(page.provider.findData("xai"))
    assert page.key.text() == ""                                          # never sent to xAI's listing
    assert page.model.count() == 0                                        # OpenAI's ids aren't offered for xAI
    page.provider.setCurrentIndex(page.provider.findData(CLAUDE_CODE))
    page.model.setEditText("")
    page.save_claude_code()                                               # list not loaded: nothing is written
    assert harness.config.provider == "openai"
    page.deleteLater()
    qapp.processEvents()


def test_update_button_dialog_and_about_card(harness, bridge, qapp):
    from dictator.app.i18n import tr
    from dictator.app.update_ui import UpdateDialog, outcome_message
    from dictator.app.window import MainWindow
    from dictator.update import Release, Updater

    updater = Updater(harness, current="0.2.0")
    harness.components["updater"] = updater
    win = MainWindow(harness, bridge)
    assert not win.side.update_btn.isVisibleTo(win)
    release = Release("0.3.0", "v0.3.0", "https://github.com/o/r/releases/tag/v0.3.0", "Dictator-Setup-0.3.0.exe",
                      "u", 10, "s", notes="## New\n- model list")
    updater.state.latest = release.to_json()
    win.show_update(updater.status())
    assert win.side.update_btn.isVisibleTo(win) and "0.3.0" in win.side.update_btn.text()
    from dictator.app.update_ui import UpdatesCard

    card = win.findChildren(UpdatesCard)[0]                  # About → Updates
    card.render(updater.status())
    assert "0.3.0" in card.line.text() and not card.install_btn.isHidden()
    updater.state.latest = None
    card.render(updater.status())
    assert tr("update.uptodate") in card.line.text() and card.install_btn.isHidden()
    updater.state.latest = release.to_json()
    dialog = UpdateDialog(win, harness, bridge)
    assert "model list" in dialog.notes.toPlainText()
    assert not dialog.go_btn.isVisibleTo(dialog)            # a dev checkout can't run Setup: link only
    assert tr("update.not_installed") in dialog.state.text()
    dialog.skip()
    assert updater.status()["skipped"]
    win.show_update(updater.status())
    assert not win.side.update_btn.isVisibleTo(win)          # a skipped version stays out of the way
    assert outcome_message({"ok": True, "version": "0.3.0"})[2] is True
    assert outcome_message({"ok": False, "version": "0.3.0", "log": "x.log"})[1].endswith("x.log")
    assert outcome_message(None) is None
    dialog.deleteLater()
    win.hide()
    win.deleteLater()
    qapp.processEvents()


def test_update_texts_exist_in_every_language():
    from dictator.app.i18n import STRINGS

    keys = [k for k in STRINGS if k.startswith("update.")]
    assert len(keys) > 25
    for key in keys:
        assert all(STRINGS[key].get(lang) for lang in ("uz", "en", "ru")), key


# --- native engine box (Dictation page) ---

class _FakeNative:
    def __init__(self, enabled=False, state="off", error=""):
        from dictator.contracts import NATIVE_CAPABILITIES, NativeHelperStatus

        self.sw = {"enabled": enabled, "capabilities": {c: "auto" for c in NATIVE_CAPABILITIES}}
        self.st = NativeHelperStatus(state=state, error=error)
        self.calls = []

    def status(self):
        return self.st

    def switches(self):
        return self.sw

    def configure(self, *, enabled=None, **modes):
        self.calls.append((enabled, modes))
        if enabled is not None:
            self.sw["enabled"] = enabled
        self.sw["capabilities"].update(modes)

    def retry(self):
        self.calls.append("retry")

    def on(self, event, fn):
        return lambda: None


def test_native_box_shows_state_and_retry_only_when_failed(harness, bridge):
    from dictator.app.pages.native_engine import NativeEngineBox

    helper = _FakeNative(enabled=True, state="failed", error="exited 5 times")
    box = NativeEngineBox(harness, bridge, helper)
    assert "exited 5 times" in box.status.text()
    assert not box.retry_btn.isHidden()
    helper.st = type(helper.st)(state="ready", version="0.1.0")
    box.show_status(helper.st)
    assert box.retry_btn.isHidden()
    assert "v0.1.0" in box.status.text()


def test_native_box_modes_follow_the_switch_and_hide_in_a_fold(harness, bridge):
    from dictator.app.pages.native_engine import NativeEngineBox

    box = NativeEngineBox(harness, bridge, _FakeNative(enabled=False))
    assert box.advanced.isHidden()
    box.fold.setChecked(True)
    assert not box.advanced.isHidden()
    assert not any(c.isEnabled() for c in box.modes.values())
    assert set(box.modes) == {"hook", "audio", "whisper", "paste", "input", "uia"}


def test_native_strings_exist_in_every_language():
    from dictator.app import i18n
    from dictator.contracts import NATIVE_CAPABILITIES

    keys = [k for k in i18n.STRINGS if k.startswith("native.")]
    assert {f"native.cap.{c}" for c in NATIVE_CAPABILITIES} <= set(keys)
    for k in keys:
        assert set(i18n.STRINGS[k]) == {"uz", "en", "ru"}, k


def test_windows_page_switches_for_while_the_agent_works(harness, bridge, qapp):
    from dictator.app.i18n import STRINGS

    page = harness.components["ui.winctl"](harness, bridge)
    page.show()
    qapp.processEvents()
    store = harness.components["winctl"].permissions
    assert page.pause_on_input.isChecked() and page.instant_commands.isChecked()      # both on by default
    page.pause_on_input.setChecked(False)
    page.instant_commands.setChecked(False)
    perms = store.load()
    assert perms.pause_on_input is False and perms.instant_commands is False
    page.load()
    assert not page.pause_on_input.isChecked() and not page.instant_commands.isChecked()
    for key in [k for k in STRINGS if k.startswith("win.acting.")]:
        assert all(STRINGS[key].get(lang) for lang in ("uz", "en", "ru")), key
    page.close()
    page.deleteLater()
    qapp.processEvents()
