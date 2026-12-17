//! GPUs whisper.cpp can use in this build (T09): the devices of ggml's backend registry, and the rule that turns the
//! `device` of `whisper.load` into "on the GPU or not".
//!
//! A GPU build (cargo feature `gpu-vulkan` or `gpu-cuda`) still has the CPU backend; whisper.cpp runs the model on
//! the GPU device `gpu_device` (counted over GPUs and integrated GPUs, in the registry's order) when the context is
//! made with `use_gpu`, else on the CPU. [`preferred`] picks the first discrete GPU, so a laptop's integrated GPU is
//! used only when it is the only one. The device list is
//! read once, on the `whisper` thread only (the Vulkan backend creates an instance and asks the driver then, which can
//! take a moment or misbehave with a broken driver: never on the reader thread that answers pings). A CPU build never
//! touches the registry for this.

use std::ffi::{CStr, c_char};
use std::sync::OnceLock;

use serde_json::{Value, json};

/// The GPU backends compiled into this build.
pub const BACKENDS: &[&str] = &[
    #[cfg(feature = "gpu-vulkan")]
    "vulkan",
    #[cfg(feature = "gpu-cuda")]
    "cuda",
];

/// What `whisper.load` asked for.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Want {
    /// The CPU, always.
    Cpu,
    /// The GPU when this build has one to use, else the CPU.
    Auto,
    /// A GPU or nothing (`unavailable`): the person chose the GPU.
    Gpu,
}

impl Want {
    /// `cpu`, `auto`, `gpu`; `cuda` and `vulkan` are taken as `gpu` (the dictation setting says `cuda` for "the GPU").
    pub fn parse(device: &str) -> Option<Self> {
        match device {
            "cpu" => Some(Self::Cpu),
            "auto" => Some(Self::Auto),
            "gpu" | "cuda" | "vulkan" => Some(Self::Gpu),
            _ => None,
        }
    }
}

pub const NO_GPU: &str = "no GPU this Whisper build can use";
pub const NO_RUNTIME: &str =
    "this GPU build of Whisper needs the GPU driver's runtime (vulkan-1.dll), which is missing";

/// The DLLs a GPU build loads at run time: Vulkan's loader, installed by every GPU driver with Vulkan support.
/// (A CUDA build also needs the CUDA runtime and cuBLAS DLLs beside the exe: not shipped, see docs/NATIVE_HELPER.md.)
const RUNTIME_DLLS: &[&str] = &[
    #[cfg(feature = "gpu-vulkan")]
    "vulkan-1.dll",
    #[cfg(feature = "gpu-cuda")]
    "nvcuda.dll",
];

/// The GPU runtime this build needs is on the PC (always true for a CPU build). MSVC builds delay-load vulkan-1.dll
/// (build.rs), so a PC without it still runs the helper; then nothing may touch ggml (its backend registry starts the
/// Vulkan backend even for the CPU), so the `whisper` namespace stays off. Checked once.
pub fn runtime_present() -> bool {
    static PRESENT: OnceLock<bool> = OnceLock::new();
    *PRESENT.get_or_init(|| RUNTIME_DLLS.iter().all(|dll| system_dll_loads(dll)))
}

#[cfg(windows)]
fn system_dll_loads(name: &str) -> bool {
    use windows::Win32::System::LibraryLoader::{LOAD_LIBRARY_SEARCH_SYSTEM32, LoadLibraryExW};
    use windows::core::HSTRING;
    // SAFETY: loads a system DLL by name from System32 only (no planting); the module stays loaded for the
    // delay-load helper to find.
    unsafe { LoadLibraryExW(&HSTRING::from(name), None, LOAD_LIBRARY_SEARCH_SYSTEM32) }.is_ok()
}

#[cfg(not(windows))]
fn system_dll_loads(_name: &str) -> bool {
    true
}

/// Whether to run on the GPU, given what was asked and how many GPU devices this build sees.
pub fn resolve(want: Want, gpus: usize) -> Result<bool, &'static str> {
    match want {
        Want::Cpu => Ok(false),
        Want::Auto => Ok(gpus > 0),
        Want::Gpu if gpus > 0 => Ok(true),
        Want::Gpu => Err(NO_GPU),
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Device {
    /// ggml's device name ("Vulkan0").
    pub name: String,
    /// The backend ("Vulkan", "CUDA").
    pub backend: String,
    /// What the driver calls it ("NVIDIA GeForce RTX ...").
    pub description: String,
    pub memory_mb: u64,
    /// An integrated GPU (shares the system memory).
    pub integrated: bool,
}

impl Device {
    pub fn to_json(&self) -> Value {
        json!({
            "name": self.name,
            "backend": self.backend,
            "description": self.description,
            "memory_mb": self.memory_mb,
            "integrated": self.integrated,
        })
    }
}

static DEVICES: OnceLock<Vec<Device>> = OnceLock::new();

/// The GPU devices in whisper.cpp's order (index 0 is the one it uses). Enumerates on first call: call it on the
/// `whisper` thread only. A panic while enumerating counts as "no GPU" for good (a broken driver is not asked again).
pub fn devices() -> &'static [Device] {
    DEVICES.get_or_init(|| {
        if BACKENDS.is_empty() {
            return Vec::new();
        }
        std::panic::catch_unwind(enumerate).unwrap_or_else(|_| {
            log::warn!("looking for GPUs failed: Whisper stays on the CPU");
            Vec::new()
        })
    })
}

/// The devices if they were enumerated already (for status answers on other threads), else None.
pub fn known() -> Option<&'static [Device]> {
    DEVICES.get().map(Vec::as_slice)
}

/// The index (whisper.cpp's `gpu_device`) of the GPU to use: the first discrete one, else the first.
pub fn preferred(devices: &[Device]) -> usize {
    devices.iter().position(|d| !d.integrated).unwrap_or(0)
}

/// `{"backends": [...], "devices": [...] | null}` (null: not looked at yet).
pub fn summary() -> Value {
    json!({
        "backends": BACKENDS,
        "devices": known().map(|d| d.iter().map(Device::to_json).collect::<Vec<_>>()),
    })
}

/// A short printable copy of a C string owned by ggml (null = empty).
fn text(ptr: *const c_char) -> String {
    if ptr.is_null() {
        return String::new();
    }
    // SAFETY: ggml returns NUL-terminated strings that live as long as the (static) device registry.
    let s = unsafe { CStr::from_ptr(ptr) }.to_string_lossy();
    s.chars().filter(|c| !c.is_control()).take(128).collect()
}

fn enumerate() -> Vec<Device> {
    use whisper_rs::whisper_rs_sys as sys;
    let mut found = Vec::new();
    // SAFETY: plain calls into ggml's backend registry (initialised on first use, thread-safe static); every handle
    // comes from the registry itself and stays valid for the life of the process.
    unsafe {
        for i in 0..sys::ggml_backend_dev_count() {
            let dev = sys::ggml_backend_dev_get(i);
            if dev.is_null() {
                continue;
            }
            let kind = sys::ggml_backend_dev_type(dev);
            let integrated = kind == sys::ggml_backend_dev_type_GGML_BACKEND_DEVICE_TYPE_IGPU;
            if kind != sys::ggml_backend_dev_type_GGML_BACKEND_DEVICE_TYPE_GPU && !integrated {
                continue;
            }
            let (mut free, mut total) = (0usize, 0usize);
            sys::ggml_backend_dev_memory(dev, &raw mut free, &raw mut total);
            let reg = sys::ggml_backend_dev_backend_reg(dev);
            found.push(Device {
                name: text(sys::ggml_backend_dev_name(dev)),
                backend: if reg.is_null() {
                    String::new()
                } else {
                    text(sys::ggml_backend_reg_name(reg))
                },
                description: text(sys::ggml_backend_dev_description(dev)),
                memory_mb: (total / (1024 * 1024)) as u64,
                integrated,
            });
        }
    }
    found
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn devices_parse() {
        assert_eq!(Want::parse("cpu"), Some(Want::Cpu));
        assert_eq!(Want::parse("auto"), Some(Want::Auto));
        for gpu in ["gpu", "cuda", "vulkan"] {
            assert_eq!(Want::parse(gpu), Some(Want::Gpu));
        }
        for bad in ["", "CPU", "tpu", "metal"] {
            assert_eq!(Want::parse(bad), None);
        }
    }

    #[test]
    fn the_gpu_only_when_there_is_one() {
        assert_eq!(resolve(Want::Cpu, 0), Ok(false));
        assert_eq!(resolve(Want::Cpu, 2), Ok(false));
        assert_eq!(resolve(Want::Auto, 0), Ok(false));
        assert_eq!(resolve(Want::Auto, 1), Ok(true));
        assert_eq!(resolve(Want::Gpu, 1), Ok(true));
        assert_eq!(resolve(Want::Gpu, 0), Err(NO_GPU));
    }

    #[test]
    fn a_cpu_build_has_no_gpu_and_never_asks_the_driver() {
        if BACKENDS.is_empty() {
            assert!(devices().is_empty());
            assert!(runtime_present());
        }
        let summary = summary();
        assert_eq!(summary["backends"].as_array().map(Vec::len), Some(BACKENDS.len()));
    }

    #[test]
    fn a_discrete_gpu_wins_over_an_integrated_one() {
        let gpu = |integrated| Device {
            name: String::new(),
            backend: "Vulkan".into(),
            description: String::new(),
            memory_mb: 0,
            integrated,
        };
        assert_eq!(preferred(&[]), 0);
        assert_eq!(preferred(&[gpu(false), gpu(true)]), 0);
        assert_eq!(preferred(&[gpu(true), gpu(false)]), 1);
        assert_eq!(preferred(&[gpu(true), gpu(true)]), 0);
    }

    #[test]
    fn null_strings_are_empty() {
        assert_eq!(text(std::ptr::null()), "");
        assert_eq!(text(c"Vulkan0\n".as_ptr()), "Vulkan0");
    }
}
