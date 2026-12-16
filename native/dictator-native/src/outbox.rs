//! The stdout side: one writer thread owns stdout and is fed lines through a bounded channel.
//!
//! Every response and event goes through an [`Outbox`]; nothing else may write to stdout (the protocol would break
//! on a stray byte). The channel is bounded, so a client that stops reading slows the helper down instead of
//! growing its memory; the supervisor's ping then sees the hang.

use std::io::{BufWriter, Write};
use std::sync::mpsc::{Receiver, SyncSender, TrySendError};
use std::thread::{self, JoinHandle};

use serde_json::{Value, json};

use crate::protocol;

/// Lines that may wait for the writer before senders block.
pub(crate) const QUEUE_LINES: usize = 1024;

#[derive(Debug)]
pub(crate) enum Outgoing {
    Line(String),
    /// Flush what came before and end the writer.
    Stop,
}

/// A handle for sending lines to the writer thread. Cheap to clone; usable from any thread.
#[derive(Clone, Debug)]
pub struct Outbox {
    tx: SyncSender<Outgoing>,
}

impl Outbox {
    pub(crate) fn new(tx: SyncSender<Outgoing>) -> Self {
        Self { tx }
    }

    /// Sends an event. Returns `false` when the writer is gone (stdout closed or the helper stopping).
    pub fn event(&self, name: &str, data: &Value) -> bool {
        self.line(protocol::event(name, data))
    }

    /// Sends a `log` event: a warning or error worth a line in Dictator's journal. Never put user text
    /// (clipboard, dictated words, window titles) in `message`.
    pub fn log(&self, level: log::Level, message: &str) -> bool {
        let level = level.as_str().to_ascii_lowercase();
        self.event("log", &json!({"level": level, "message": message}))
    }

    pub(crate) fn line(&self, line: String) -> bool {
        self.tx.send(Outgoing::Line(line)).is_ok()
    }

    /// Asks the writer to stop without blocking; `false` while the queue is full.
    pub(crate) fn try_stop(&self) -> Result<(), TrySendError<()>> {
        self.tx.try_send(Outgoing::Stop).map_err(|e| match e {
            TrySendError::Full(_) => TrySendError::Full(()),
            TrySendError::Disconnected(_) => TrySendError::Disconnected(()),
        })
    }
}

/// Starts the writer thread. `on_failure` runs once if writing fails (the reader of stdout is gone).
pub(crate) fn spawn_writer<W, F>(
    output: W,
    rx: Receiver<Outgoing>,
    on_failure: F,
) -> std::io::Result<JoinHandle<()>>
where
    W: Write + Send + 'static,
    F: FnOnce() + Send + 'static,
{
    thread::Builder::new().name("writer".into()).spawn(move || {
        if let Err(e) = write_all(output, &rx) {
            log::error!("stdout write failed: {e}");
            on_failure();
        }
    })
}

/// Writes lines until [`Outgoing::Stop`] or until every sender is gone, flushing whenever the queue runs dry.
fn write_all<W: Write>(output: W, rx: &Receiver<Outgoing>) -> std::io::Result<()> {
    let mut out = BufWriter::new(output);
    while let Ok(first) = rx.recv() {
        let mut next = Some(first);
        while let Some(message) = next {
            match message {
                Outgoing::Line(line) => {
                    out.write_all(line.as_bytes())?;
                    out.write_all(b"\n")?;
                }
                Outgoing::Stop => return out.flush(),
            }
            next = rx.try_recv().ok();
        }
        out.flush()?;
    }
    out.flush()
}
