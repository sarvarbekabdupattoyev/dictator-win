//! Link settings that depend on the target and the cargo features (docs/NATIVE_HELPER.md, "Whisper on the GPU").

use std::env;
use std::fs;
use std::path::PathBuf;
use std::process::Command;

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    let target_env = env::var("CARGO_CFG_TARGET_ENV").unwrap_or_default();
    let windows = env::var("CARGO_CFG_TARGET_OS").is_ok_and(|os| os == "windows");
    if target_env == "msvc" && env::var_os("CARGO_FEATURE_GPU_VULKAN").is_some() {
        // vulkan-1.dll comes with the GPU driver, not with Windows: delay-loaded, the helper starts on a PC without
        // it (whisper::gpu::runtime_present() then keeps the `whisper` namespace off) instead of failing to start.
        println!("cargo:rustc-link-arg=/DELAYLOAD:vulkan-1.dll");
        println!("cargo:rustc-link-lib=delayimp");
    }
    if windows && target_env == "gnu" {
        static_cxx_runtime();
    }
}

/// whisper-rs-sys links the C++ runtime as `dylib=stdc++`, so a GNU build needs libstdc++-6.dll (and, through it,
/// libwinpthread-1.dll) beside the exe, and a bare Windows has neither: the helper did not start there.
///
/// ld looks for `-lstdc++` in the -L folders before the compiler's own and, in each folder, takes libstdc++.dll.a
/// before libstdc++.a. A folder of ours that holds only a copy of the static archive therefore links libstdc++
/// statically whatever `-Bdynamic` rustc puts before it. libstdc++ (posix thread model) calls winpthread, which is
/// linked statically after it. tests/runtime_deps.rs fails if the exe still imports a DLL Windows lacks.
fn static_cxx_runtime() {
    let cxx = env::var("CXX_x86_64_pc_windows_gnu")
        .or_else(|_| env::var("CXX"))
        .unwrap_or_else(|_| "g++".into());
    println!("cargo:rerun-if-env-changed=CXX_x86_64_pc_windows_gnu");
    println!("cargo:rerun-if-env-changed=CXX");
    let archive = compiler_file(&cxx, "libstdc++.a");
    let folder = PathBuf::from(env::var_os("OUT_DIR").expect("OUT_DIR")).join("static-cxx");
    fs::create_dir_all(&folder).expect("create the static C++ runtime folder");
    fs::copy(&archive, folder.join("libstdc++.a")).expect("copy libstdc++.a");
    println!("cargo:rerun-if-changed={}", archive.display());
    println!("cargo:rustc-link-search=native={}", folder.display());
    println!("cargo:rustc-link-arg=-Wl,-Bstatic");
    println!("cargo:rustc-link-arg=-lwinpthread");
    println!("cargo:rustc-link-arg=-Wl,-Bdynamic");
}

/// The full path of one of the compiler's own files (`g++ -print-file-name=...`).
fn compiler_file(compiler: &str, name: &str) -> PathBuf {
    let out = Command::new(compiler)
        .arg(format!("-print-file-name={name}"))
        .output()
        .unwrap_or_else(|e| panic!("run {compiler} to find {name}: {e}"));
    let path = PathBuf::from(String::from_utf8_lossy(&out.stdout).trim());
    // The compiler echoes the bare name back when it has no such file.
    assert!(
        out.status.success() && path.is_absolute() && path.is_file(),
        "{compiler} has no {name} (got {path:?}): the GNU build links the C++ runtime statically from it"
    );
    path
}
