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
        let Some(level) = shown_level(record.target(), record.level()) else {
            return;
        };
        if level > log::max_level() {
            return;
        }
        let thread = std::thread::current();
        let thread = thread.name().unwrap_or("-");
        // A failed stderr write is ignored: logging must never take the helper down.
        let _ = writeln!(
            std::io::stderr().lock(),
            "{} [{thread}] {}: {}",
            level,
            record.target(),
            record.args()
        );
    }

    fn flush(&self) {
        let _ = std::io::stderr().flush();
    }
}

/// whisper.cpp's own messages (forwarded by whisper-rs under `whisper_rs::*` targets) are chatty: its info lines
/// (model parameters, buffer sizes) count as debug here, and its debug and trace lines (which may quote decoded
/// tokens in a debug build) are never written, since logs must not carry dictated text.
fn shown_level(target: &str, level: log::Level) -> Option<log::Level> {
    if !target.starts_with("whisper_rs") {
        return Some(level);
    }
    match level {
        log::Level::Error | log::Level::Warn => Some(level),
        log::Level::Info => Some(log::Level::Debug),
        log::Level::Debug | log::Level::Trace => None,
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
    let level = requested.as_deref().and_then(parse_level).unwrap_or(LevelFilter::Info);
    if log::set_logger(&LOGGER).is_ok() {
        log::set_max_level(level);
    }
    if let Some(value) = requested.filter(|v| parse_level(v).is_none()) {
        log::warn!("unknown DICTATOR_NATIVE_LOG {value:?}; using info");
    }
}

/// Longest panic message logged: a message can quote data, and the journal keeps logs.
pub const MAX_PANIC_MESSAGE_BYTES: usize = 300;

/// Replaces the default panic hook (several lines, message uncapped) with one log line: thread, place and a capped
/// message. Unwinding goes on as before; `catch_unwind` in the dispatcher still turns a method's panic into an
/// `internal` response.
pub fn install_panic_hook() {
    std::panic::set_hook(Box::new(|info| {
        let thread = std::thread::current();
        let place = info
            .location()
            .map_or_else(|| "?".to_owned(), |l| format!("{}:{}", l.file(), l.line()));
        log::error!(
            "panic in thread {} at {place}: {}",
            thread.name().unwrap_or("-"),
            panic_message(info.payload())
        );
    }));
}

/// A panic payload's message on one line, at most [`MAX_PANIC_MESSAGE_BYTES`] (plus an ellipsis).
pub fn panic_message(payload: &(dyn std::any::Any + Send)) -> String {
    let text = payload
        .downcast_ref::<&str>()
        .copied()
        .or_else(|| payload.downcast_ref::<String>().map(String::as_str))
        .unwrap_or("(no message)");
    let mut line = text
        .split(|c: char| c.is_control())
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    if line.len() > MAX_PANIC_MESSAGE_BYTES {
        let mut end = MAX_PANIC_MESSAGE_BYTES;
        while !line.is_char_boundary(end) {
            end -= 1;
        }
        line.truncate(end);
        line.push('…');
    }
    line
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn whisper_cpp_messages_are_quieter_and_never_debug() {
        use log::Level::{Debug, Error, Info, Trace, Warn};
        let w = "whisper_rs::whisper_logging_hook";
        assert_eq!(shown_level(w, Error), Some(Error));
        assert_eq!(shown_level(w, Warn), Some(Warn));
        assert_eq!(shown_level(w, Info), Some(Debug));
        assert_eq!(shown_level(w, Debug), None);
        assert_eq!(shown_level(w, Trace), None);
        assert_eq!(shown_level("dictator_native::audio", Info), Some(Info));
        assert_eq!(shown_level("dictator_native::audio", Trace), Some(Trace));
    }

    #[test]
    fn panic_messages_become_one_capped_line() {
        let text: Box<dyn std::any::Any + Send> = Box::new("index out of range");
        assert_eq!(panic_message(text.as_ref()), "index out of range");
        let formatted: Box<dyn std::any::Any + Send> = Box::new(String::from("line one\nline two\r\n"));
        assert_eq!(panic_message(formatted.as_ref()), "line one line two");
        let long: Box<dyn std::any::Any + Send> = Box::new("я".repeat(1000));
        let message = panic_message(long.as_ref());
        assert!(
            message.len() <= MAX_PANIC_MESSAGE_BYTES + "…".len() && message.ends_with('…'),
            "{}",
            message.len()
        );
        let other: Box<dyn std::any::Any + Send> = Box::new(42_u8);
        assert_eq!(panic_message(other.as_ref()), "(no message)");
    }

    #[test]
    fn levels_parse_case_insensitively_and_unknown_names_do_not() {
        assert_eq!(parse_level("warn"), Some(LevelFilter::Warn));
        assert_eq!(parse_level(" DEBUG "), Some(LevelFilter::Debug));
        assert_eq!(parse_level("off"), Some(LevelFilter::Off));
        assert_eq!(parse_level("loud"), None);
    }
}
