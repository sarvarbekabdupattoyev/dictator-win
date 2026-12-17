//! `dictator-native`: the helper process of Dictator for Windows (docs/NATIVE_HELPER.md).
//!
//! It speaks protocol v1, JSON lines on stdin/stdout, to exactly one client: Dictator's Python supervisor.
//! It is a hand, not a brain: policy decisions stay in Python. Logs go to stderr only.

pub mod audio;
pub mod clipboard;
pub mod clock;
pub mod dispatch;
pub mod framing;
pub mod hook;
pub mod input;
pub mod keys;
pub mod logging;
pub mod outbox;
pub mod paths;
pub mod protocol;
pub mod server;
pub mod sys;
pub mod uia;
#[cfg(feature = "whisper")]
pub mod whisper;
pub mod window;

pub use dispatch::{Ctx, Registry, Responder};
pub use protocol::{ErrorCode, MethodError};
pub use server::{Exit, serve};

/// The helper's version: the app version (workspace `Cargo.toml`, kept equal to `pyproject.toml`).
pub const VERSION: &str = env!("CARGO_PKG_VERSION");

/// Every namespace this build offers.
pub fn registry() -> Registry {
    let mut registry = Registry::new();
    sys::register(&mut registry);
    input::register(&mut registry);
    clipboard::register(&mut registry);
    window::register(&mut registry);
    hook::register(&mut registry);
    audio::register(&mut registry);
    uia::register(&mut registry);
    #[cfg(feature = "whisper")]
    whisper::register(&mut registry);
    registry
}
