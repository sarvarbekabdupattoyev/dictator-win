"""Window screenshots without third-party imaging: PrintWindow(PW_RENDERFULLCONTENT) -> BGRA -> PNG (zlib).

Password fields are blacked out before the picture is encoded (`capture_window(hwnd, hide=...)`): the picture goes
to the model, and a password must never reach it. The idea comes from Freefall (MIT), which masks secure fields on
macOS; on Windows UI Automation's IsPassword marks them.
"""
from __future__ import annotations

import struct
import zlib
from collections.abc import Callable, Iterable

Rect = tuple[int, int, int, int]        # left, top, right, bottom
MASK_PAD = 3                            # pixels added around a field: its border, its caret, anti-aliasing


def blackout(bgra: bytearray, width: int, height: int, rects: Iterable[Rect]) -> int:
    """Paint `rects` (window pixels, right/bottom exclusive) opaque black in place. Returns how many touched the
    picture."""
    stride = width * 4
    painted = 0
    for left, top, right, bottom in rects:
        left, top = max(0, left), max(0, top)
        right, bottom = min(width, right), min(height, bottom)
        if right <= left or bottom <= top:
            continue
        black = b"\x00\x00\x00\xff" * (right - left)
        for y in range(top, bottom):
            start = y * stride + left * 4
            bgra[start:start + len(black)] = black
        painted += 1
    return painted


def window_rects(screen: Iterable[Rect], origin: tuple[int, int], pad: int = MASK_PAD) -> list[Rect]:
    """Screen rectangles -> the window picture's pixels, each grown by `pad`."""
    ox, oy = origin
    return [(left - ox - pad, top - oy - pad, right - ox + pad, bottom - oy + pad)
            for left, top, right, bottom in screen if right > left and bottom > top]


def png_bytes(width: int, height: int, bgra: bytes) -> bytes:
    """Encode top-down BGRA pixels as an RGB PNG."""
    if len(bgra) < width * height * 4:
        raise ValueError("pixel buffer too small")
    rows = []
    stride = width * 4
    for y in range(height):
        row = bgra[y * stride:(y + 1) * stride]
        rgb = bytearray(width * 3)
        rgb[0::3] = row[2::4]
        rgb[1::3] = row[1::4]
        rgb[2::3] = row[0::4]
        rows.append(b"\x00" + bytes(rgb))
    raw = b"".join(rows)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def capture_window(hwnd: int, hide: Callable[[], list[Rect]]) -> tuple[int, int, bytes, int]:
    """(width, height, png, masked fields). Works for windows behind others; minimized windows must be restored
    first.

    `hide()` gives the screen rectangles to black out (password fields); it raises when they can't be told, and then
    no picture comes back. It is asked before and after the pixels are taken, and both answers are masked, so a field
    that appears or goes away meanwhile is still covered. The window must not move meanwhile."""
    import win32gui  # type: ignore[import-not-found]

    before = hide()
    origin = win32gui.GetWindowRect(hwnd)
    width, height, bgra = window_pixels(hwnd)
    after = hide()
    if win32gui.GetWindowRect(hwnd) != origin:
        raise OSError("the window moved while it was captured; try again")
    painted = blackout(bgra, width, height, window_rects(set(before) | set(after), origin[:2]))
    fields = max(len(before), len(after)) if painted else 0
    return width, height, png_bytes(width, height, bytes(bgra)), fields


def scaled_by_windows(hwnd: int) -> bool:
    """Windows stretches this window's picture (a DPI-unaware or system-aware app on a monitor with another scale),
    so UI Automation's physical rectangles don't match what the capture shows. Unknown counts as scaled."""
    import ctypes
    from ctypes import wintypes
    try:
        user32, shcore = ctypes.WinDLL("user32"), ctypes.WinDLL("shcore")
        user32.GetDpiForWindow.argtypes, user32.GetDpiForWindow.restype = [wintypes.HWND], wintypes.UINT
        user32.MonitorFromWindow.argtypes, user32.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], \
            wintypes.HMONITOR
        shcore.GetDpiForMonitor.argtypes = [wintypes.HMONITOR, ctypes.c_int, ctypes.POINTER(wintypes.UINT),
                                            ctypes.POINTER(wintypes.UINT)]
        shcore.GetDpiForMonitor.restype = ctypes.c_long
        window = user32.GetDpiForWindow(hwnd)
        monitor = user32.MonitorFromWindow(hwnd, 2)                      # MONITOR_DEFAULTTONEAREST
        x, y = wintypes.UINT(), wintypes.UINT()
        if not window or shcore.GetDpiForMonitor(monitor, 0, ctypes.byref(x), ctypes.byref(y)) != 0:
            return True
        return window != x.value
    except (OSError, AttributeError):
        return True


def window_pixels(hwnd: int) -> tuple[int, int, bytearray]:
    """(width, height, top-down BGRA pixels) of the whole window, frame included."""
    import ctypes
    from ctypes import wintypes

    import win32con  # type: ignore[import-not-found]
    import win32gui  # type: ignore[import-not-found]
    import win32ui  # type: ignore[import-not-found]

    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        raise ValueError("the window has no size (is it minimized?)")
    hwnd_dc = win32gui.GetWindowDC(hwnd)
    src = win32ui.CreateDCFromHandle(hwnd_dc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, width, height)
    mem.SelectObject(bmp)
    try:
        ok = ctypes.windll.user32.PrintWindow(wintypes.HWND(hwnd), wintypes.HDC(mem.GetSafeHdc()), 2)
        if not ok:
            mem.BitBlt((0, 0), (width, height), src, (0, 0), win32con.SRCCOPY)

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]

        info = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(width * height * 4)
        lines = ctypes.windll.gdi32.GetDIBits(wintypes.HDC(mem.GetSafeHdc()), wintypes.HBITMAP(bmp.GetHandle()), 0,
                                              height, buf, ctypes.byref(info), 0)
        if lines != height:
            raise OSError("GetDIBits failed")
        return width, height, bytearray(buf.raw)
    finally:
        win32gui.DeleteObject(bmp.GetHandle())
        mem.DeleteDC()
        src.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwnd_dc)
