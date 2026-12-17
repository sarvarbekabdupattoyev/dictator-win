//! Link settings that depend on the cargo features (docs/NATIVE_HELPER.md, "Whisper on the GPU").

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    let msvc = std::env::var("CARGO_CFG_TARGET_ENV").is_ok_and(|env| env == "msvc");
    if msvc && std::env::var_os("CARGO_FEATURE_GPU_VULKAN").is_some() {
        // vulkan-1.dll comes with the GPU driver, not with Windows: delay-loaded, the helper starts on a PC without
        // it (whisper::gpu::runtime_present() then keeps the `whisper` namespace off) instead of failing to start.
        println!("cargo:rustc-link-arg=/DELAYLOAD:vulkan-1.dll");
        println!("cargo:rustc-link-lib=delayimp");
    }
}
