//! Paths Python hands the helper (WAV files, model files, the screenshot folder) are untrusted input. Only a plain
//! local path is taken: a drive letter and a root, no UNC or device namespace (`\\server\share`, `\\.\`, `\\?\`,
//! `//`: they reach the network or a device), no DOS device name in any part (`CON`, `NUL`, `COM1`, ...: a read may
//! block forever), no `:` after the drive (an NTFS alternate stream), no NUL, at most `MAX_PATH_BYTES` bytes. `..` is
//! allowed: the paths are not confined to a folder (Python chooses them), so it would protect nothing.

use std::ffi::OsStr;
use std::path::{Component, Path, PathBuf};

/// Windows' own limit for a long path is 32 767 UTF-16 units.
pub const MAX_PATH_BYTES: usize = 32 * 1024;

/// `path` when it is a plain local absolute path (with `extension`, compared without case, when one is given).
pub fn local_path(path: &str, extension: Option<&str>) -> Option<PathBuf> {
    let b = path.as_bytes();
    if b.len() > MAX_PATH_BYTES
        || b.len() < 3
        || !b[0].is_ascii_alphabetic()
        || b[1] != b':'
        || !(b[2] == b'\\' || b[2] == b'/')
        || path.contains('\0')
    {
        return None;
    }
    let p = Path::new(path);
    for part in p.components() {
        match part {
            Component::Prefix(_) | Component::RootDir | Component::CurDir | Component::ParentDir => {}
            Component::Normal(name) => {
                if is_device_name(name) || name.to_string_lossy().contains(':') {
                    return None;
                }
            }
        }
    }
    if let Some(ext) = extension
        && !p.extension().is_some_and(|e| e.eq_ignore_ascii_case(ext))
    {
        return None;
    }
    Some(p.to_path_buf())
}

/// A DOS device name, which Windows resolves to the device whatever the folder and extension (`C:\x\nul.wav`).
fn is_device_name(name: &OsStr) -> bool {
    let name = name.to_string_lossy();
    let stem = name
        .split('.')
        .next()
        .unwrap_or("")
        .trim_end_matches(' ')
        .to_ascii_uppercase();
    matches!(stem.as_str(), "CON" | "PRN" | "AUX" | "NUL" | "CONIN$" | "CONOUT$")
        || (stem.len() == 4
            && (stem.starts_with("COM") || stem.starts_with("LPT"))
            && stem.as_bytes()[3].is_ascii_digit())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn plain_local_paths_are_taken() {
        assert!(local_path("C:\\Users\\a\\tmp\\audio-1f.wav", Some("wav")).is_some());
        assert!(local_path("d:/x/y.WAV", Some("wav")).is_some());
        assert!(local_path("C:\\x\\.\\y.bin", Some("bin")).is_some());
        assert!(local_path("D:\\repo\\native\\..\\tests\\a.wav", Some("wav")).is_some());
        assert!(local_path("C:\\Temp\\shots", None).is_some());
        assert!(local_path("C:\\x\\console.wav", Some("wav")).is_some());
        assert!(local_path("C:\\x\\com10.wav", Some("wav")).is_some());
    }

    #[test]
    fn network_device_relative_and_odd_paths_are_refused() {
        for bad in [
            "\\\\server\\share\\a.wav",
            "\\\\127.0.0.1\\c$\\x.wav",
            "\\\\.\\pipe\\x.wav",
            "\\\\?\\C:\\x.wav",
            "//./NUL",
            "//server/share/a.wav",
            "relative.wav",
            "C:a.wav",
            "\\x\\a.wav",
            "C:\\a\\CON.wav",
            "C:\\a\\nul",
            "C:\\nul\\a.wav",
            "C:\\a\\com1.wav",
            "C:\\a\\LPT9.txt.wav",
            "C:\\a\\conout$.wav",
            "C:\\a\\aux .wav",
            "C:\\a\\b.wav:stream",
            "C:\\a\\b\0.wav",
            "",
            "C:",
        ] {
            assert!(local_path(bad, Some("wav")).is_none(), "{bad:?} was taken");
        }
        assert!(local_path("C:\\a\\b.txt", Some("wav")).is_none());
        let long = format!("C:\\{}.wav", "a".repeat(MAX_PATH_BYTES));
        assert!(local_path(&long, Some("wav")).is_none());
    }
}
