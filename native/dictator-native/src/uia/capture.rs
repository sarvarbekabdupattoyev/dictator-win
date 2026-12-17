//! Window screenshots: `PrintWindow(PW_RENDERFULLCONTENT)` into a memory bitmap, read back as BGRA and written as a
//! PNG (port of `winctl/capture.py`). Works for windows behind others; a minimized window has no size.

use windows::Win32::Foundation::{HWND, RECT};
use windows::Win32::Graphics::Gdi::{
    BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, DIB_RGB_COLORS, DeleteDC,
    DeleteObject, GetDIBits, GetWindowDC, HBITMAP, HDC, ReleaseDC, SRCCOPY, SelectObject,
};
use windows::Win32::Storage::Xps::{PRINT_WINDOW_FLAGS, PrintWindow};
use windows::Win32::UI::WindowsAndMessaging::GetWindowRect;

/// Largest picture we take (pixels): 8K x 4K.
const MAX_PIXELS: u64 = 33_554_432;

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

/// `(width, height, png)` of a window.
pub fn capture_window(hwnd: HWND) -> Result<(u32, u32, Vec<u8>), String> {
    let mut rect = RECT::default();
    // SAFETY: `rect` outlives the call.
    unsafe { GetWindowRect(hwnd, &raw mut rect) }.map_err(|e| e.to_string())?;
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
        let png = png_bytes(width as u32, height as u32, &pixels)?;
        Ok((width as u32, height as u32, png))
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
}
