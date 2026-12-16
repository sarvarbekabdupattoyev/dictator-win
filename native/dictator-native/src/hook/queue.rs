//! From the hook callback to stdout without ever blocking the callback.
//!
//! The callback `push`es a `Copy` [`Raw`] into a bounded channel (`try_send`: no allocation, no wait). A forwarder
//! thread turns each into a `hook.input` event; when Python stops reading stdout the outbox blocks the forwarder,
//! the channel fills, and events are dropped: mouse events first (once the channel is half full), then everything.
//! Drops are reported once the forwarder catches up: a `log` warning, and a `tapDisabled` "hook events dropped"
//! when a key, modifier or foreground event was lost, so the gesture machine cancels and waits for a neutral
//! keyboard instead of acting on a hole.

use std::sync::Arc;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::mpsc::{Receiver, SyncSender, TrySendError, sync_channel};

use serde_json::Value;

use super::state::{Detail, Kind, Raw};

/// Events the channel holds.
pub const CAPACITY: usize = 4096;
/// Mouse events are dropped once this many events wait, so keys keep room.
pub const MOUSE_LIMIT: usize = CAPACITY / 2;

/// Shared between the pushing side and the forwarder.
#[derive(Debug, Default)]
pub struct Counters {
    queued: AtomicUsize,
    dropped_mouse: AtomicU64,
    dropped_other: AtomicU64,
    dropped_total: AtomicU64,
}

impl Counters {
    fn drop_one(&self, mouse: bool) {
        let counter = if mouse {
            &self.dropped_mouse
        } else {
            &self.dropped_other
        };
        counter.fetch_add(1, Ordering::Relaxed);
        self.dropped_total.fetch_add(1, Ordering::Relaxed);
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

/// The callback's end of the channel.
#[derive(Debug)]
pub struct EventQueue {
    tx: SyncSender<Raw>,
    counters: Arc<Counters>,
}

impl EventQueue {
    pub fn new() -> (Self, Receiver<Raw>) {
        let (tx, rx) = sync_channel(CAPACITY);
        let queue = Self {
            tx,
            counters: Arc::new(Counters::default()),
        };
        (queue, rx)
    }

    pub fn counters(&self) -> Arc<Counters> {
        Arc::clone(&self.counters)
    }

    /// Queues one event; never blocks. False when it was dropped.
    pub fn push(&self, raw: Raw) -> bool {
        let c = &self.counters;
        if raw.kind == Kind::Mouse && c.queued.load(Ordering::Relaxed) >= MOUSE_LIMIT {
            c.drop_one(true);
            return false;
        }
        c.queued.fetch_add(1, Ordering::Relaxed);
        match self.tx.try_send(raw) {
            Ok(()) => true,
            Err(TrySendError::Full(_) | TrySendError::Disconnected(_)) => {
                c.queued.fetch_sub(1, Ordering::Relaxed);
                c.drop_one(raw.kind == Kind::Mouse);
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
pub fn forward(counters: &Counters, rx: &Receiver<Raw>, sink: &mut impl Sink, now: impl Fn() -> u64) {
    while let Ok(raw) = rx.recv() {
        counters.queued.fetch_sub(1, Ordering::Relaxed);
        if !sink.event("hook.input", &raw.to_json()) {
            return;
        }
        if raw.detail == Detail::Reinstalled {
            sink.warn("hook: Windows stopped calling the keyboard hook; it was re-installed");
        }
        let (mouse, other) = counters.take_dropped();
        if mouse + other > 0 {
            sink.warn(&format!(
                "hook: dropped {other} keyboard/window and {mouse} mouse events (Dictator was not reading)"
            ));
            if other > 0 && !sink.event("hook.input", &Raw::tap_disabled(now(), Detail::Dropped).to_json()) {
                return;
            }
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
    fn run(push: impl FnOnce(&EventQueue)) -> (Captured, Arc<Counters>) {
        let (queue, rx) = EventQueue::new();
        push(&queue);
        let counters = queue.counters();
        drop(queue);
        let mut sink = Captured::default();
        forward(&counters, &rx, &mut sink, || 99);
        (sink, counters)
    }

    #[test]
    fn events_pass_in_order_and_nothing_is_reported_without_drops() {
        let (sink, counters) = run(|q| {
            assert!(q.push(Raw::key(1, 0, 0x41, true)));
            assert!(q.push(Raw::new(Kind::Mouse, 2)));
            assert!(q.push(Raw::key(3, 0, 0x41, false)));
        });
        let kinds: Vec<_> = sink
            .events
            .iter()
            .map(|e| (e["kind"].clone(), e["at"].clone()))
            .collect();
        assert_eq!(
            kinds,
            vec![
                ("key".into(), 1.into()),
                ("mouse".into(), 2.into()),
                ("key".into(), 3.into())
            ]
        );
        assert!(sink.warnings.is_empty());
        assert_eq!(counters.dropped_total(), 0);
        assert_eq!(counters.queued.load(Ordering::Relaxed), 0);
    }

    #[test]
    fn mouse_is_dropped_first_then_everything_and_drops_are_reported() {
        let (sink, counters) = run(|q| {
            for i in 0..MOUSE_LIMIT as u64 {
                assert!(q.push(Raw::key(i, 0, 0x41, true)));
            }
            assert!(!q.push(Raw::new(Kind::Mouse, 0)), "mouse dropped at half full");
            for i in MOUSE_LIMIT as u64..CAPACITY as u64 {
                assert!(q.push(Raw::key(i, 0, 0x41, true)));
            }
            assert!(!q.push(Raw::key(0, 0, 0x42, true)), "keys dropped when full");
            assert!(!q.push(Raw::new(Kind::Mouse, 0)));
        });
        assert_eq!(counters.dropped_total(), 3);
        assert_eq!(sink.warnings.len(), 1);
        assert!(
            sink.warnings[0].contains("dropped 1 keyboard/window and 2 mouse"),
            "{:?}",
            sink.warnings
        );
        // Every queued event, plus one synthetic tapDisabled right after the first forwarded one.
        assert_eq!(sink.events.len(), CAPACITY + 1);
        assert_eq!(sink.events[1]["kind"], "tapDisabled");
        assert_eq!(sink.events[1]["detail"], "hook events dropped");
        assert_eq!(sink.events[1]["at"], 99);
    }

    #[test]
    fn only_mouse_drops_need_no_tap_disabled() {
        let (sink, _) = run(|q| {
            for i in 0..MOUSE_LIMIT as u64 {
                q.push(Raw::key(i, 0, 0x41, true));
            }
            q.push(Raw::new(Kind::Mouse, 0));
        });
        assert_eq!(sink.warnings.len(), 1);
        assert!(sink.events.iter().all(|e| e["kind"] != "tapDisabled"));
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
