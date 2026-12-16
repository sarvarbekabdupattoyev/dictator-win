//! From the hook callback to stdout without the callback ever waiting.
//!
//! The callback `push`es a `Copy` [`Raw`] into a bounded channel (`try_send`: no allocation, never waits for room;
//! the channel takes a short internal lock to wake the forwarder). A forwarder thread turns each into a `hook.input`
//! event; when Python stops reading stdout the outbox blocks the forwarder, the channel fills, and events are
//! dropped: mouse events first (once the channel is half full), then everything. The first event queued after a
//! drop carries the gap, so the forwarder reports it exactly there: a warning, and, when a key, modifier or window
//! event was lost, a `tapDisabled` "hook events dropped" right before that event, so the gesture machine cancels
//! and waits for a neutral keyboard instead of acting on a hole.

use std::sync::Arc;
use std::sync::atomic::{AtomicU8, AtomicU64, AtomicUsize, Ordering};
use std::sync::mpsc::{Receiver, SyncSender, TrySendError, sync_channel};

use serde_json::Value;

use super::state::{Detail, Kind, Raw};

/// Events the channel holds.
pub const CAPACITY: usize = 4096;
/// Mouse events are dropped once this many events wait, so keys keep room.
pub const MOUSE_LIMIT: usize = CAPACITY / 2;

const GAP_MOUSE: u8 = 1;
const GAP_OTHER: u8 = 2;

/// One channel entry: the event, and what was dropped right before it (`GAP_*` bits).
#[derive(Clone, Copy, Debug)]
pub struct Queued {
    raw: Raw,
    gap: u8,
}

/// Shared between the pushing side and the forwarder.
#[derive(Debug, Default)]
pub struct Counters {
    queued: AtomicUsize,
    /// What was dropped since the last event that made it into the channel.
    gap: AtomicU8,
    dropped_mouse: AtomicU64,
    dropped_other: AtomicU64,
    dropped_total: AtomicU64,
}

impl Counters {
    fn drop_one(&self, mouse: bool) {
        let (counter, bit) = if mouse {
            (&self.dropped_mouse, GAP_MOUSE)
        } else {
            (&self.dropped_other, GAP_OTHER)
        };
        counter.fetch_add(1, Ordering::Relaxed);
        self.dropped_total.fetch_add(1, Ordering::Relaxed);
        self.gap.fetch_or(bit, Ordering::Relaxed);
    }

    /// Drops since the last call: (mouse, other).
    fn take_dropped(&self) -> (u64, u64) {
        (
            self.dropped_mouse.swap(0, Ordering::Relaxed),
            self.dropped_other.swap(0, Ordering::Relaxed),
        )
    }

    /// Every event dropped since the helper started.
    pub fn dropped_total(&self) -> u64 {
        self.dropped_total.load(Ordering::Relaxed)
    }
}

/// The callback's end of the channel. Pushed from the hook thread only (one producer).
#[derive(Debug)]
pub struct EventQueue {
    tx: SyncSender<Queued>,
    counters: Arc<Counters>,
    mouse_limit: usize,
}

impl EventQueue {
    pub fn new() -> (Self, Receiver<Queued>) {
        Self::with_capacity(CAPACITY, MOUSE_LIMIT)
    }

    fn with_capacity(capacity: usize, mouse_limit: usize) -> (Self, Receiver<Queued>) {
        let (tx, rx) = sync_channel(capacity);
        let queue = Self {
            tx,
            counters: Arc::new(Counters::default()),
            mouse_limit,
        };
        (queue, rx)
    }

    pub fn counters(&self) -> Arc<Counters> {
        Arc::clone(&self.counters)
    }

    /// Queues one event; never waits. False when it was dropped.
    pub fn push(&self, raw: Raw) -> bool {
        let c = &self.counters;
        let mouse = raw.kind == Kind::Mouse;
        if mouse && c.queued.load(Ordering::Relaxed) >= self.mouse_limit {
            c.drop_one(true);
            return false;
        }
        let gap = c.gap.swap(0, Ordering::Relaxed);
        c.queued.fetch_add(1, Ordering::Relaxed);
        match self.tx.try_send(Queued { raw, gap }) {
            Ok(()) => true,
            Err(TrySendError::Full(_) | TrySendError::Disconnected(_)) => {
                c.queued.fetch_sub(1, Ordering::Relaxed);
                c.gap.fetch_or(gap, Ordering::Relaxed);
                c.drop_one(mouse);
                false
            }
        }
    }
}

/// Where forwarded events go.
pub trait Sink {
    /// False when the outbox is gone (the helper is stopping).
    fn event(&mut self, name: &str, data: &Value) -> bool;
    fn warn(&mut self, message: &str);
}

/// The forwarder thread's loop: until every sender is gone or the sink is closed.
pub fn forward(counters: &Counters, rx: &Receiver<Queued>, sink: &mut impl Sink) {
    while let Ok(Queued { raw, gap }) = rx.recv() {
        counters.queued.fetch_sub(1, Ordering::Relaxed);
        if gap != 0 {
            // The counts may include drops after this event (the forwarder runs behind): they are for the journal.
            let (mouse, other) = counters.take_dropped();
            if mouse + other > 0 {
                sink.warn(&format!(
                    "hook: dropped {other} keyboard/window and {mouse} mouse events (Dictator was not reading)"
                ));
            }
            if gap & GAP_OTHER != 0 && !sink.event("hook.input", &Raw::tap_disabled(raw.at, Detail::Dropped).to_json())
            {
                return;
            }
        }
        if !sink.event("hook.input", &raw.to_json()) {
            return;
        }
        if raw.detail == Detail::Reinstalled {
            sink.warn("hook: Windows stopped calling the keyboard hook; it was re-installed");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(Default)]
    struct Captured {
        events: Vec<Value>,
        warnings: Vec<String>,
    }

    impl Sink for Captured {
        fn event(&mut self, name: &str, data: &Value) -> bool {
            assert_eq!(name, "hook.input");
            self.events.push(data.clone());
            true
        }

        fn warn(&mut self, message: &str) {
            self.warnings.push(message.to_owned());
        }
    }

    /// Pushes, closes the channel and forwards everything synchronously.
    fn run(push: impl FnOnce(&EventQueue, &Receiver<Queued>)) -> (Captured, Arc<Counters>) {
        let (queue, rx) = EventQueue::with_capacity(4, 2);
        push(&queue, &rx);
        let counters = queue.counters();
        drop(queue);
        let mut sink = Captured::default();
        forward(&counters, &rx, &mut sink);
        (sink, counters)
    }

    /// What the forwarder would take, without forwarding it (the reader moved on).
    fn take_one(queue: &EventQueue, rx: &Receiver<Queued>) {
        rx.try_recv().expect("an event");
        queue.counters.queued.fetch_sub(1, Ordering::Relaxed);
    }

    fn summary(sink: &Captured) -> Vec<(String, u64)> {
        sink.events
            .iter()
            .map(|e| (e["kind"].as_str().unwrap().to_owned(), e["at"].as_u64().unwrap()))
            .collect()
    }

    #[test]
    fn events_pass_in_order_and_nothing_is_reported_without_drops() {
        let (sink, counters) = run(|q, _| {
            assert!(q.push(Raw::key(1, 0, 0x41, true)));
            assert!(q.push(Raw::new(Kind::Mouse, 2)));
            assert!(q.push(Raw::key(3, 0, 0x41, false)));
        });
        assert_eq!(
            summary(&sink),
            vec![("key".into(), 1), ("mouse".into(), 2), ("key".into(), 3)]
        );
        assert!(sink.warnings.is_empty());
        assert_eq!(counters.dropped_total(), 0);
        assert_eq!(counters.queued.load(Ordering::Relaxed), 0);
    }

    #[test]
    fn mouse_is_dropped_first_then_everything_and_the_hole_is_reported_where_it_is() {
        let (sink, counters) = run(|q, rx| {
            assert!(q.push(Raw::key(1, 0, 0x41, true)));
            assert!(q.push(Raw::key(2, 0, 0x41, false)));
            assert!(!q.push(Raw::new(Kind::Mouse, 3)), "mouse dropped at half full");
            assert!(q.push(Raw::key(4, 0, 0x42, true)));
            assert!(q.push(Raw::key(5, 0, 0x42, false)));
            assert!(!q.push(Raw::key(6, 0, 0x43, true)), "keys dropped when full");
            take_one(q, rx); // the reader catches up a little
            assert!(q.push(Raw::key(7, 0, 0x43, false)));
        });
        assert_eq!(counters.dropped_total(), 2);
        assert_eq!(sink.warnings.len(), 1);
        assert!(
            sink.warnings[0].contains("dropped 1 keyboard/window and 1 mouse"),
            "{:?}",
            sink.warnings
        );
        // Events queued before the hole come first; the tapDisabled sits right before the first event after it.
        assert_eq!(
            summary(&sink),
            vec![
                ("key".into(), 2),
                ("key".into(), 4),
                ("key".into(), 5),
                ("tapDisabled".into(), 7),
                ("key".into(), 7)
            ]
        );
        assert_eq!(sink.events[3]["detail"], "hook events dropped");
    }

    #[test]
    fn only_mouse_drops_need_no_tap_disabled() {
        let (sink, _) = run(|q, _| {
            q.push(Raw::key(1, 0, 0x41, true));
            q.push(Raw::key(2, 0, 0x41, false));
            q.push(Raw::new(Kind::Mouse, 3));
            q.push(Raw::new(Kind::Foreground, 4));
        });
        assert_eq!(sink.warnings.len(), 1);
        assert!(sink.events.iter().all(|e| e["kind"] != "tapDisabled"));
    }

    #[test]
    fn a_reinstall_is_logged() {
        let (sink, _) = run(|q, _| {
            q.push(Raw::tap_disabled(1, Detail::Reinstalled));
        });
        assert_eq!(sink.events[0]["detail"], "hook re-installed");
        assert!(sink.warnings[0].contains("re-installed"));
    }

    #[test]
    fn pushing_never_blocks_even_without_a_reader() {
        let (queue, _rx) = EventQueue::new();
        let start = std::time::Instant::now();
        for i in 0..(CAPACITY as u64 * 3) {
            queue.push(Raw::key(i, 0, 0x41, true));
        }
        assert!(start.elapsed() < std::time::Duration::from_secs(1));
        assert_eq!(queue.counters.dropped_total(), CAPACITY as u64 * 2);
    }
}
