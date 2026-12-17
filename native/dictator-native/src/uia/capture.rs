//! Window screenshots: `PrintWindow(PW_RENDERFULLCONTENT)` into a memory bitmap, read back as BGRA and written as a
//! PNG (port of `winctl/capture.py`). Works for windows behind others; a minimized window has no size.
//!
//! Password fields are blacked out before the picture is encoded: the picture goes to the model, and a password must
//! never reach it. When the fields can't be told, there is no picture.

use windows::Win32::Foundation::{HWND, RECT};
use windows::Win32::Graphics::Gdi::{
    BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, DIB_RGB_COLORS, DeleteDC,
    DeleteObject, GetDIBits, GetWindowDC, HBITMAP, HDC, MONITOR_DEFAULTTONEAREST, MonitorFromWindow, ReleaseDC,
    SRCCOPY, SelectObject,
};
use windows::Win32::Storage::Xps::{PRINT_WINDOW_FLAGS, PrintWindow};
use windows::Win32::UI::HiDpi::{GetDpiForMonitor, GetDpiForWindow, MDT_EFFECTIVE_DPI};
use windows::Win32::UI::WindowsAndMessaging::GetWindowRect;

/// Largest picture we take (pixels): 8K x 4K.
const MAX_PIXELS: u64 = 33_554_432;
/// Pixels added around a password field: its border, its caret, anti-aliasing (`capture.py` MASK_PAD).
pub const MASK_PAD: i32 = 3;

/// `(left, top, right, bottom)`; right and bottom exclusive.
pub type Rect = (i32, i32, i32, i32);

/// Paint `rects` (window pixels) opaque black in place; how many touched the picture.
pub fn blackout(bgra: &mut [u8], width: u32, height: u32, rects: &[Rect]) -> usize {
    let (w, h) = (width as i32, height as i32);
    let stride = width as usize * 4;
    let mut painted = 0;
    for &(left, top, right, bottom) in rects {
        let (left, top, right, bottom) = (left.max(0), top.max(0), right.min(w), bottom.min(h));
        if right <= left || bottom <= top {
            continue;
        }
        for y in top..bottom {
            let start = y as usize * stride + left as usize * 4;
            let end = y as usize * stride + right as usize * 4;
            if end > bgra.len() {
                break;
            }
            for px in bgra[start..end].as_chunks_mut::<4>().0 {
                px.copy_from_slice(&[0, 0, 0, 0xFF]);
            }
        }
        painted += 1;
    }
    painted
}

/// Screen rectangles -> the window picture's pixels, each grown by `pad`.
pub fn window_rects(screen: &[Rect], origin: (i32, i32), pad: i32) -> Vec<Rect> {
    screen
        .iter()
        .filter(|r| r.2 > r.0 && r.3 > r.1)
        .map(|&(l, t, r, b)| {
            (
                l - origin.0 - pad,
                t - origin.1 - pad,
                r - origin.0 + pad,
                b - origin.1 + pad,
            )
        })
        .collect()
}

/// Windows stretches this window's picture (a DPI-unaware or system-aware app on a monitor with another scale), so
/// UI Automation's physical rectangles don't match what the capture shows (`capture.scaled_by_windows`). Unknown
/// counts as scaled.
pub fn scaled_by_windows(hwnd: HWND) -> bool {
    // SAFETY: plain reads; the outputs outlive the call.
    unsafe {
        let window = GetDpiForWindow(hwnd);
        let monitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
        let (mut x, mut y) = (0u32, 0u32);
        if window == 0 || GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, &raw mut x, &raw mut y).is_err() {
            return true;
        }
        window != x
    }
}

fn window_rect(hwnd: HWND) -> Result<RECT, String> {
    let mut rect = RECT::default();
    // SAFETY: `rect` outlives the call.
    unsafe { GetWindowRect(hwnd, &raw mut rect) }.map_err(|e| e.to_string())?;
    Ok(rect)
}

/// `(width, height, png, masked fields)` of a window, with what `hide` names blacked out. `hide` gives the screen
/// rectangles of the password fields, or an error when they can't be told (then no picture comes back). It is asked
/// before and after the pixels are taken and both answers are masked; the window must not move meanwhile.
pub fn capture_masked(
    hwnd: HWND,
    mut hide: impl FnMut() -> Result<Vec<Rect>, String>,
) -> Result<(u32, u32, Vec<u8>, usize), String> {
    let mut secret = hide()?;
    let origin = window_rect(hwnd)?;
    let (width, height, mut pixels) = window_pixels(hwnd)?;
    let after = hide()?;
    let fields = secret.len().max(after.len());
    secret.extend(after);
    let now = window_rect(hwnd)?;
    if (now.left, now.top, now.right, now.bottom) != (origin.left, origin.top, origin.right, origin.bottom) {
        return Err("the window moved while it was captured; try again".into());
    }
    secret.sort_unstable();
    secret.dedup();
    let painted = blackout(
        &mut pixels,
        width,
        height,
        &window_rects(&secret, (origin.left, origin.top), MASK_PAD),
    );
    let png = png_bytes(width, height, &pixels)?;
    Ok((width, height, png, if painted > 0 { fields } else { 0 }))
}

/// RGB PNG bytes of top-down BGRA pixels.
pub fn png_bytes(width: u32, height: u32, bgra: &[u8]) -> Result<Vec<u8>, String> {
    let need = u64::from(width) * u64::from(height) * 4;
    if (bgra.len() as u64) < need {
        return Err("pixel buffer too small".into());
    }
    let mut rgb = Vec::with_capacity((need / 4 * 3) as usize);
    for px in bgra[..need as usize].as_chunks::<4>().0 {
        rgb.extend_from_slice(&[px[2], px[1], px[0]]);
    }
    let mut out = Vec::new();
    {
        let mut encoder = png::Encoder::new(&mut out, width, height);
        encoder.set_color(png::ColorType::Rgb);
        encoder.set_depth(png::BitDepth::Eight);
        let mut writer = encoder.write_header().map_err(|e| e.to_string())?;
        writer.write_image_data(&rgb).map_err(|e| e.to_string())?;
    }
    Ok(out)
}

/// `(width, height, top-down BGRA)` of a whole window, frame included.
fn window_pixels(hwnd: HWND) -> Result<(u32, u32, Vec<u8>), String> {
    let rect = window_rect(hwnd)?;
    let (width, height) = (rect.right - rect.left, rect.bottom - rect.top);
    if width <= 0 || height <= 0 {
        return Err("the window has no size (is it minimized?)".into());
    }
    if (width as u64) * (height as u64) > MAX_PIXELS {
        return Err("the window is too large to capture".into());
    }
    // SAFETY: plain GDI calls; every object created below is released on every path by `Gdi`'s drop.
    unsafe {
        let gdi = Gdi::open(hwnd, width, height)?;
        let printed = PrintWindow(hwnd, gdi.mem, PRINT_WINDOW_FLAGS(2)).as_bool();
        if !printed {
            let _ = BitBlt(gdi.mem, 0, 0, width, height, Some(gdi.src), 0, 0, SRCCOPY);
        }
        let mut info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: width,
                biHeight: -height,
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..BITMAPINFOHEADER::default()
            },
            ..BITMAPINFO::default()
        };
        let mut pixels = vec![0u8; width as usize * height as usize * 4];
        let lines = GetDIBits(
            gdi.mem,
            gdi.bitmap,
            0,
            height as u32,
            Some(pixels.as_mut_ptr().cast()),
            &raw mut info,
            DIB_RGB_COLORS,
        );
        if lines != height {
            return Err("GetDIBits failed".into());
        }
        Ok((width as u32, height as u32, pixels))
    }
}

/// The window DC, a memory DC and its bitmap, freed together.
struct Gdi {
    hwnd: HWND,
    src: HDC,
    mem: HDC,
    bitmap: HBITMAP,
}

impl Gdi {
    /// # Safety
    /// `hwnd` may be stale (the calls then fail); nothing else is required.
    unsafe fn open(hwnd: HWND, width: i32, height: i32) -> Result<Self, String> {
        // SAFETY: plain GDI calls; partial failures release what was made.
        unsafe {
            let src = GetWindowDC(Some(hwnd));
            if src.is_invalid() {
                return Err("cannot read the window".into());
            }
            let mem = CreateCompatibleDC(Some(src));
            let bitmap = CreateCompatibleBitmap(src, width, height);
            if mem.is_invalid() || bitmap.is_invalid() {
                if !bitmap.is_invalid() {
                    let _ = DeleteObject(bitmap.into());
                }
                if !mem.is_invalid() {
                    let _ = DeleteDC(mem);
                }
                ReleaseDC(Some(hwnd), src);
                return Err("not enough graphics memory for the screenshot".into());
            }
            SelectObject(mem, bitmap.into());
            Ok(Self { hwnd, src, mem, bitmap })
        }
    }
}

impl Drop for Gdi {
    fn drop(&mut self) {
        // SAFETY: the handles came from `open` and are freed once.
        unsafe {
            let _ = DeleteObject(self.bitmap.into());
            let _ = DeleteDC(self.mem);
            ReleaseDC(Some(self.hwnd), self.src);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_png_has_the_signature_and_the_size() {
        let bgra = vec![10u8; 2 * 3 * 4];
        let png = png_bytes(2, 3, &bgra).unwrap();
        assert_eq!(&png[..8], b"\x89PNG\r\n\x1a\n");
        assert_eq!(&png[16..24], &[0, 0, 0, 2, 0, 0, 0, 3]);
    }

    #[test]
    fn a_short_buffer_is_refused() {
        assert!(png_bytes(4, 4, &[0; 8]).is_err());
    }

    #[test]
    fn blackout_paints_only_inside_and_clamps() {
        let (w, h) = (6u32, 4u32);
        let mut bgra = vec![0xFFu8; (w * h * 4) as usize];
        assert_eq!(
            blackout(
                &mut bgra,
                w,
                h,
                &[(1, 1, 3, 3), (5, 3, 9, 9), (7, 7, 8, 8), (2, 2, 2, 5)]
            ),
            2
        );
        let black: Vec<(u32, u32)> = (0..h)
            .flat_map(|y| (0..w).map(move |x| (x, y)))
            .filter(|&(x, y)| bgra[((y * w + x) * 4) as usize..][..3] == [0, 0, 0])
            .collect();
        assert_eq!(black, vec![(1, 1), (2, 1), (1, 2), (2, 2), (5, 3)]);
    }

    #[test]
    fn screen_rects_move_into_the_window_and_grow() {
        assert_eq!(
            window_rects(&[(110, 220, 150, 240), (0, 0, 0, 0)], (100, 200), 3),
            vec![(7, 17, 53, 43)]
        );
    }
}
