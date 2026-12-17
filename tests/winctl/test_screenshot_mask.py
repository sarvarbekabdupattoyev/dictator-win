"""Password fields are blacked out of window screenshots before the picture goes to the model; when UI Automation
can't tell where they are, there is no picture at all (winctl/capture.py, uia.password_rects)."""
from __future__ import annotations

import struct
import subprocess
import sys
import time
import uuid
import zlib
from pathlib import Path

import pytest

from dictator.winctl import capture
from dictator.winctl.capture import blackout, window_rects
from dictator.winctl.desktop import DesktopError

WINDOW = Path(__file__).parent / "fixtures" / "uia_test_window.py"


def rgb_rows(png: bytes) -> tuple[int, int, list[bytes]]:
    """Decode the PNGs capture.png_bytes writes (8-bit RGB, filter 0 on every row)."""
    width, height = struct.unpack(">II", png[16:24])
    idat = struct.unpack(">I", png[33:37])[0]
    raw = zlib.decompress(png[41:41 + idat])
    stride = width * 3 + 1
    return width, height, [raw[y * stride + 1:(y + 1) * stride] for y in range(height)]


def pixel(rows: list[bytes], x: int, y: int) -> tuple[int, int, int]:
    return tuple(rows[y][x * 3:x * 3 + 3])  # type: ignore[return-value]


# --- the pure part ------------------------------------------------------------------------------------------------

def test_blackout_paints_only_inside_the_rectangles_and_clamps_to_the_picture():
    w, h = 6, 4
    bgra = bytearray(b"\xff\xff\xff\xff" * w * h)
    assert blackout(bgra, w, h, [(1, 1, 3, 3), (5, 3, 9, 9), (7, 7, 8, 8), (2, 2, 2, 5)]) == 2
    black = {(x, y) for y in range(h) for x in range(w) if bgra[(y * w + x) * 4:(y * w + x) * 4 + 3] == b"\0\0\0"}
    assert black == {(1, 1), (2, 1), (1, 2), (2, 2), (5, 3)}


def test_screen_rectangles_move_into_the_window_and_grow_by_the_pad():
    assert window_rects([(110, 220, 150, 240), (0, 0, 0, 0)], (100, 200), pad=3) == [(7, 17, 53, 43)]


@pytest.mark.skipif(sys.platform != "win32", reason="win32gui")
def test_both_lookups_are_masked_and_a_failed_lookup_gives_no_picture(monkeypatch):
    import win32gui
    w, h = 20, 10
    monkeypatch.setattr(capture, "window_pixels", lambda hwnd: (w, h, bytearray(b"\xff" * w * h * 4)))
    monkeypatch.setattr(win32gui, "GetWindowRect", lambda hwnd: (100, 100, 120, 110))
    a, b = (101, 101, 102, 102), (115, 105, 116, 106)
    answers = iter([[a], [a, b]])                                       # a field appears while the shot is taken
    width, height, png, masked = capture.capture_window(1, hide=lambda: next(answers))
    _, _, rows = rgb_rows(png)
    assert masked == 2 and pixel(rows, 1, 1) == (0, 0, 0) and pixel(rows, 15, 5) == (0, 0, 0)
    assert pixel(rows, 10, 9) == (255, 255, 255)

    def blind():
        raise DesktopError("can't tell")
    with pytest.raises(DesktopError):
        capture.capture_window(1, hide=blind)


@pytest.mark.skipif(sys.platform != "win32", reason="win32gui")
def test_a_window_that_moves_during_the_shot_gives_no_picture(monkeypatch):
    import win32gui
    spots = iter([(0, 0, 20, 10), (40, 0, 60, 10)])
    monkeypatch.setattr(capture, "window_pixels", lambda hwnd: (20, 10, bytearray(20 * 10 * 4)))
    monkeypatch.setattr(win32gui, "GetWindowRect", lambda hwnd: next(spots))
    with pytest.raises(OSError, match="moved"):
        capture.capture_window(1, hide=lambda: [])


def test_the_screenshot_command_refuses_when_uia_cannot_answer(monkeypatch, tmp_path):
    from dictator.winctl import uia

    class Broken:
        @staticmethod
        def instance():
            raise OSError("UI Automation is not answering")

    fake = type(sys)("uiautomation")
    fake.uiautomation = type(sys)("uiautomation.uiautomation")
    fake.uiautomation._AutomationClient = Broken
    monkeypatch.setitem(sys.modules, "uiautomation", fake)
    with pytest.raises(DesktopError) as e:
        uia.password_rects(1)
    assert "no screenshot" in str(e.value)


def fake_uia(monkeypatch, answers):
    """uiautomation whose FindAll gives `answers` one after another (None: no answer)."""
    class Rect:
        def __init__(self, r):
            self.left, self.top, self.right, self.bottom = r

    class Found:
        def __init__(self, rects):
            self.Length = len(rects)
            self._rects = rects

        def GetElement(self, i):
            return type("E", (), {"CurrentBoundingRectangle": Rect(self._rects[i])})()

    class IA:
        def CreatePropertyCondition(self, *a):
            return None

        def ElementFromHandle(self, hwnd):
            return self

        def FindAll(self, scope, cond):
            answer = next(answers)
            return None if answer is None else Found(answer)

    class Client:
        @staticmethod
        def instance():
            return type("C", (), {"IUIAutomation": IA()})()

    fake = type(sys)("uiautomation")
    fake.uiautomation = type(sys)("uiautomation.uiautomation")
    fake.uiautomation._AutomationClient = Client
    fake.PropertyId = type("PropertyId", (), {"IsPasswordProperty": 30019})
    monkeypatch.setitem(sys.modules, "uiautomation", fake)


@pytest.mark.skipif(sys.platform != "win32", reason="win32gui")
def test_no_answer_from_findall_is_blind_not_empty(monkeypatch):
    import win32gui

    from dictator.winctl import uia
    monkeypatch.setattr(win32gui, "GetClassName", lambda hwnd: "Notepad")
    fake_uia(monkeypatch, iter([None]))
    with pytest.raises(DesktopError, match="could not say"):
        uia.password_rects(1)


@pytest.mark.skipif(sys.platform != "win32", reason="win32gui")
def test_a_browser_that_builds_its_tree_late_is_asked_twice(monkeypatch):
    import win32gui

    from dictator.winctl import capture, uia
    monkeypatch.setattr(win32gui, "GetClassName", lambda hwnd: "Chrome_WidgetWin_1")
    monkeypatch.setattr(uia.time, "sleep", lambda s: None)
    monkeypatch.setattr(capture, "scaled_by_windows", lambda hwnd: False)
    fake_uia(monkeypatch, iter([[], [(1, 2, 3, 4)]]))
    assert uia.password_rects(1) == [(1, 2, 3, 4)]


@pytest.mark.skipif(sys.platform != "win32", reason="win32gui")
def test_a_window_windows_scales_gives_no_picture_when_it_has_password_fields(monkeypatch):
    import win32gui

    from dictator.winctl import capture, uia
    monkeypatch.setattr(win32gui, "GetClassName", lambda hwnd: "Notepad")
    monkeypatch.setattr(capture, "scaled_by_windows", lambda hwnd: True)
    fake_uia(monkeypatch, iter([[(1, 2, 3, 4)], []]))
    with pytest.raises(DesktopError, match="scales this window"):
        uia.password_rects(1)
    assert uia.password_rects(1) == []          # nothing to hide: a scaled picture is fine


# --- a real window (Windows only) ---------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def secret_window():
    if sys.platform != "win32":
        pytest.skip("Windows only")
    name = f"DictatorMask-{uuid.uuid4().hex[:8]}"
    proc = subprocess.Popen([sys.executable, str(WINDOW), name], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True)
    try:
        assert proc.stdout.readline().strip() == "ready"
        time.sleep(0.8)
        yield name
    finally:
        proc.stdin.close()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_a_real_password_field_is_black_in_the_picture(secret_window, tmp_path):
    import asyncio
    import ctypes

    from dictator.winctl.desktop import parse_args
    from dictator.winctl.uia import UIADriver
    from dictator.winctl.winutil import session_locked
    if session_locked():
        pytest.skip("the PC is locked")
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    driver = UIADriver(screenshot_dir=tmp_path)
    try:
        async def go(command, *args):
            parsed = parse_args(list(args))
            pinned = await driver.submit(lambda: driver.target(command, parsed))
            return await driver.submit(lambda: driver.run(command, parsed, None, pinned))

        if not any(w["title"] == secret_window for w in asyncio.run(go("list-windows"))["windows"]):
            pytest.skip("the test window is not visible")
        shot = asyncio.run(go("screenshot", "--window", secret_window))
        rects = asyncio.run(driver.submit(lambda: _password_rects_of(secret_window)))
    finally:
        driver.close()
    assert shot["masked"] == 1 and "blacked out" in shot["note"]
    png = Path(shot["path"]).read_bytes()
    width, height, rows = rgb_rows(png)
    (left, top, right, bottom), origin = rects
    cx, cy = (left + right) // 2 - origin[0], (top + bottom) // 2 - origin[1]
    assert pixel(rows, cx, cy) == (0, 0, 0)
    for x in range(max(0, left - origin[0]), min(width, right - origin[0])):
        assert pixel(rows, x, cy) == (0, 0, 0)           # the whole field's width, not only its middle


def _password_rects_of(title: str):
    import win32gui

    from dictator.winctl.uia import password_rects
    hwnd = win32gui.FindWindow(None, title)
    rects = password_rects(hwnd)
    assert len(rects) == 1
    return rects[0], win32gui.GetWindowRect(hwnd)[:2]
