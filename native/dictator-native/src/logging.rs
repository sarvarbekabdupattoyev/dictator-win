//! Logs go to stderr, one line each; stdout is reserved for the protocol. The supervisor journals them.
//! Level: `DICTATOR_NATIVE_LOG` = off | error | warn | info (default) | debug | trace.
//!
//! Never log user content (clipboard, dictated text, window titles, request params): the journal keeps logs.

use std::io::Write;

use log::{LevelFilter, Log, Metadata, Record};

struct StderrLogger;

impl Log for StderrLogger {
    fn enabled(&self, metadata: &Metadata<'_>) -> bool {
        metadata.level() <= log::max_level()
    }

    fn log(&self, record: &Record<'_>) {
        if !self.enabled(record.metadata()) {
            return;
        }
        let thread = std::thread::current();
        let thread = thread.name().unwrap_or("-");
        // A failed stderr write is ignored: logging must never take the helper down.
        let _ = writeln!(
            std::io::stderr().lock(),
            "{} [{thread}] {}: {}",
            record.level(),
            record.target(),
            record.args()
        );
    }

    fn flush(&self) {
        let _ = std::io::stderr().flush();
    }
}

static LOGGER: StderrLogger = StderrLogger;

/// The level named by `value` (case-insensitive); `None` for an unknown name.
pub fn parse_level(value: &str) -> Option<LevelFilter> {
    value.trim().parse().ok()
}

/// Installs the stderr logger at the level from `DICTATOR_NATIVE_LOG`. Safe to call more than once.
pub fn init() {
    let requested = std::env::var("DICTATOR_NATIVE_LOG").ok();
    let level = requested
        .as_deref()
        .and_then(parse_level)
        .unwrap_or(LevelFilter::Info);
    if log::set_logger(&LOGGER).is_ok() {
        log::set_max_level(level);
    }
    if let Some(value) = requested.filter(|v| parse_level(v).is_none()) {
        log::warn!("unknown DICTATOR_NATIVE_LOG {value:?}; using info");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn levels_parse_case_insensitively_and_unknown_names_do_not() {
        assert_eq!(parse_level("warn"), Some(LevelFilter::Warn));
        assert_eq!(parse_level(" DEBUG "), Some(LevelFilter::Debug));
        assert_eq!(parse_level("off"), Some(LevelFilter::Off));
        assert_eq!(parse_level("loud"), None);
    }
}
