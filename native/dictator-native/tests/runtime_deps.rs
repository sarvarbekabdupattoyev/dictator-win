//! The shipped exe must start on a bare Windows, so it may import Windows' own DLLs only. On MSVC the C runtime is
//! linked statically (`native/.cargo/config.toml`, which cargo reads only when run from `native/`): never the VC++
//! redistributable (`vcruntime*`, `msvcp*`) or the UCRT (`ucrtbase`, `api-ms-win-crt-*`), which a PC may or may not
//! have in System32. On GNU, build.rs links libstdc++ and winpthread statically: a dev build that imported
//! libstdc++-6.dll started here (the compiler's folder was on PATH) and failed on a clean PC.
//! CI also runs this with `--release`, against the exe it uploads.

use std::path::PathBuf;

const EXE: &str = env!("CARGO_BIN_EXE_dictator-native");

#[test]
fn the_exe_imports_only_dlls_that_come_with_windows() {
    let exe = std::fs::read(EXE).expect("read the exe");
    let dlls = imported_dlls(&exe).expect("parse the exe's imports");
    let foreign: Vec<&String> = dlls.iter().filter(|d| !comes_with_windows(d)).collect();
    assert!(
        foreign.is_empty(),
        "the exe imports DLLs that are not part of Windows {foreign:?}: it would not start on a clean PC \
         (GNU builds link libstdc++ and winpthread statically in build.rs)"
    );
}

#[test]
fn windows_dlls_are_told_from_compiler_runtimes() {
    for dll in [
        "KERNEL32.dll",
        "msvcrt.dll",
        "api-ms-win-core-synch-l1-2-0.dll",
        "ext-ms-win-ntuser-window-l1-1-0.dll",
    ] {
        assert!(comes_with_windows(dll), "{dll}");
    }
    for dll in [
        "libstdc++-6.dll",
        "libwinpthread-1.dll",
        "libgcc_s_seh-1.dll",
        "not-a-windows-dll.dll",
    ] {
        assert!(!comes_with_windows(dll), "{dll}");
    }
}

/// An API set (resolved by the loader, no file) or a DLL in %SystemRoot%\System32.
fn comes_with_windows(dll: &str) -> bool {
    let lower = dll.to_ascii_lowercase();
    if lower.starts_with("api-ms-win-") || lower.starts_with("ext-ms-") {
        return true;
    }
    let root = std::env::var_os("SystemRoot").unwrap_or_else(|| r"C:\Windows".into());
    PathBuf::from(root).join("System32").join(dll).is_file()
}

#[test]
fn the_exe_needs_no_c_runtime_dll_where_it_ships() {
    let exe = std::fs::read(EXE).expect("read the exe");
    let dlls = imported_dlls(&exe).expect("parse the exe's imports");
    // The parser works: every Windows exe imports kernel32.
    assert!(dlls.iter().any(|d| d.eq_ignore_ascii_case("kernel32.dll")), "{dlls:?}");
    if cfg!(target_env = "gnu") {
        // Local dev builds use the GNU toolchain, whose C runtime is the system msvcrt.dll.
        assert!(dlls.iter().any(|d| d.eq_ignore_ascii_case("msvcrt.dll")), "{dlls:?}");
    }
    if cfg!(target_env = "msvc") && cfg!(feature = "gpu-vulkan") {
        // The GPU driver's Vulkan loader is delay-loaded (build.rs): the exe must start without it.
        assert!(
            !dlls.iter().any(|d| d.eq_ignore_ascii_case("vulkan-1.dll")),
            "vulkan-1.dll is a load-time import: {dlls:?}"
        );
    }
    if cfg!(target_env = "msvc") {
        let runtime: Vec<&String> = dlls.iter().filter(|d| is_c_runtime(d)).collect();
        assert!(
            runtime.is_empty(),
            "the exe needs C runtime DLLs {runtime:?}: build it from native/ so .cargo/config.toml (+crt-static) applies, \
             and don't set RUSTFLAGS (it replaces that setting)"
        );
    }
}

#[test]
fn c_runtime_names_are_recognized() {
    for dll in [
        "VCRUNTIME140.dll",
        "vcruntime140_1.dll",
        "MSVCP140.dll",
        "ucrtbase.dll",
        "api-ms-win-crt-heap-l1-1-0.dll",
    ] {
        assert!(is_c_runtime(dll), "{dll}");
    }
    for dll in [
        "KERNEL32.dll",
        "ntdll.dll",
        "bcryptprimitives.dll",
        "api-ms-win-core-synch-l1-2-0.dll",
    ] {
        assert!(!is_c_runtime(dll), "{dll}");
    }
}

fn is_c_runtime(dll: &str) -> bool {
    let dll = dll.to_ascii_lowercase();
    dll.starts_with("vcruntime")
        || dll.starts_with("msvcp")
        || dll.starts_with("api-ms-win-crt-")
        || dll == "ucrtbase.dll"
}

/// The DLL names in a PE32+ file's import directory (data directory 1).
fn imported_dlls(pe: &[u8]) -> Result<Vec<String>, String> {
    let u16_at = |at: usize| {
        pe.get(at..at + 2)
            .map(|b| u16::from_le_bytes([b[0], b[1]]))
            .ok_or("truncated")
    };
    let u32_at = |at: usize| {
        pe.get(at..at + 4)
            .map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]]))
            .ok_or("truncated")
    };
    let header = u32_at(0x3C)? as usize;
    if pe.get(header..header + 4) != Some(b"PE\0\0".as_slice()) {
        return Err("no PE signature".into());
    }
    let coff = header + 4;
    let sections = usize::from(u16_at(coff + 2)?);
    let optional = coff + 20;
    if u16_at(optional)? != 0x20B {
        return Err("not PE32+".into());
    }
    let import_rva = u32_at(optional + 112 + 8)?;
    let section_table = optional + usize::from(u16_at(coff + 16)?);
    let to_offset = |rva: u32| -> Result<usize, String> {
        for i in 0..sections {
            let s = section_table + i * 40;
            let (size, address, raw_size, raw) = (u32_at(s + 8)?, u32_at(s + 12)?, u32_at(s + 16)?, u32_at(s + 20)?);
            if rva >= address && rva < address + size.max(raw_size) {
                return Ok((rva - address + raw) as usize);
            }
        }
        Err(format!("rva {rva:#x} is in no section"))
    };
    let mut dlls = Vec::new();
    let mut descriptor = to_offset(import_rva)?;
    loop {
        let name_rva = u32_at(descriptor + 12)?;
        if name_rva == 0 {
            return Ok(dlls);
        }
        let name = to_offset(name_rva)?;
        let end = pe[name..].iter().position(|&b| b == 0).ok_or("unterminated name")?;
        dlls.push(String::from_utf8_lossy(&pe[name..name + end]).into_owned());
        descriptor += 20;
    }
}
