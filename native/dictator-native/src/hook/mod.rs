//! The `hook` namespace: Dictator's global shortcut, a port of `dictation/win/hook.py` (study 05 §5.1).
//!
//! One thread (`hook`) installs `WH_KEYBOARD_LL` + `WH_MOUSE_LL`, an `EVENT_SYSTEM_FOREGROUND` WinEvent hook and a
//! hidden window for session (lock/unlock) notifications, and runs its own message loop. The callbacks decide
//! swallowing on the spot from the last `hook.set_policy` (they cannot wait for Python) and queue a `hook.input`
//! event without waiting ([`queue`]). Everything the tracker holds lives on that thread; Python's requests reach it
//! as jobs posted to the thread, so the callbacks never wait for a lock (the policy is taken with `try_lock`).
//!
//! Methods: `hook.start`, `hook.stop`, `hook.reinstall`, `hook.set_policy`, `hook.modifiers`,
//! `hook.drop_stale_modifiers`, `hook.status`. Events: `hook.input` (the fields of Python's `RawInput`) and
//! `hook.stopped` (the hook thread ended without `hook.stop`: Python falls back to its own hook).

pub mod binding;
pub mod latency;
pub mod queue;
pub mod state;
mod thread;

use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::mpsc::{self, Sender};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock, PoisonError};
use std::time::{Duration, Instant};

use serde::Deserialize;
use serde_json::{Value, json};

use crate::dispatch::{Registry, Responder};
use crate::outbox::Outbox;
use crate::protocol::{MethodError, NoParams, parse_params};
use latency::Latency;
use queue::{Counters, EventQueue, Sink};
use state::{Policy, Raw};

/// The policy Python set last; the callbacks copy it when [`POLICY_GENERATION`] moves.
static POLICY: Mutex<Policy> = Mutex::new(Policy {
    binding: None,
    cancel: None,
    cancel_active: false,
    passthrough: false,
});
static POLICY_GENERATION: AtomicU64 = AtomicU64::new(0);

/// Tick (`GetTickCount`, ms) of the last event any of our low-level hooks saw: the health check compares it with
/// `GetLastInputInfo` to find a hook Windows silently removed.
static LAST_EVENT_TICK: AtomicU32 = AtomicU32::new(0);
static REINSTALLS: AtomicU64 = AtomicU64::new(0);
static MOUSE_HOOKED: AtomicBool = AtomicBool::new(false);
static LATENCY: Latency = Latency::new();

/// The running hook thread, if any.
static RUNNING: Mutex<Option<Running>> = Mutex::new(None);
static GENERATION: AtomicU64 = AtomicU64::new(0);

#[derive(Debug)]
struct Running {
    generation: u64,
    jobs: Sender<Job>,
    /// 0 until the thread has a message queue; jobs sent before are drained once it has one.
    thread_id: Arc<AtomicU32>,
}

/// Work for the hook thread (it owns the tracker).
#[derive(Debug)]
enum Job {
    Stop(Responder),
    Reinstall(Responder),
    Modifiers(Responder),
    DropStale { settle_ns: u64, responder: Responder },
}

impl Job {
    /// The answer when no hook thread runs.
    fn answer_idle(self) {
        match self {
            Self::Stop(r) => r.ok(json!({})),
            Self::Reinstall(r) => r.ok(json!({"running": false})),
            Self::Modifiers(r) => r.ok(json!({"flags": 0})),
            Self::DropStale { responder, .. } => responder.ok(json!({"flags": null})),
        }
    }
}

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}

fn submit(job: Job) {
    let running = lock(&RUNNING);
    let Some(r) = running.as_ref() else {
        drop(running);
        return job.answer_idle();
    };
    if let Err(e) = r.jobs.send(job) {
        drop(running);
        return e.0.answer_idle();
    }
    thread::wake(r.thread_id.load(Ordering::SeqCst));
}

// ---- replies -----------------------------------------------------------------------------------------------------

type Reply = (Responder, Result<Value, MethodError>);

static REPLIES: OnceLock<Option<Sender<Reply>>> = OnceLock::new();

/// Answers a request from the hook thread without waiting: a responder writes to the outbox, which blocks when
/// Python stops reading, and the hook thread must never block (its callbacks would stall every key on the PC).
fn reply(responder: Responder, outcome: Result<Value, MethodError>) {
    let replies = REPLIES.get_or_init(|| {
        let (tx, rx) = mpsc::channel::<Reply>();
        let spawned = std::thread::Builder::new().name("hook-replies".into()).spawn(move || {
            for (responder, outcome) in rx {
                responder.reply(outcome);
            }
        });
        spawned
            .inspect_err(|e| log::error!("cannot start the hook reply thread: {e}"))
            .ok()
            .map(|_| tx)
    });
    match replies {
        Some(tx) => {
            if let Err(mpsc::SendError((responder, outcome))) = tx.send((responder, outcome)) {
                responder.reply(outcome);
            }
        }
        None => responder.reply(outcome),
    }
}

// ---- events ------------------------------------------------------------------------------------------------------

struct Events {
    queue: EventQueue,
    counters: Arc<Counters>,
}

static EVENTS: OnceLock<Events> = OnceLock::new();

/// Queues an event for Python; never blocks (callbacks call this).
fn push(raw: Raw) {
    if let Some(events) = EVENTS.get() {
        events.queue.push(raw);
    }
}

/// The event queue and its forwarder thread, started on the first `hook.start`.
fn events(outbox: &Outbox) -> &'static Events {
    EVENTS.get_or_init(|| {
        let (queue, rx) = EventQueue::new();
        let counters = queue.counters();
        let forwarded = Arc::clone(&counters);
        let mut sink = OutboxSink {
            outbox: outbox.clone(),
            warned: Vec::new(),
        };
        let spawned = std::thread::Builder::new()
            .name("hook-events".into())
            .spawn(move || queue::forward(&forwarded, &rx, &mut sink));
        if let Err(e) = spawned {
            // The receiver is gone with the closure: every push counts as dropped.
            log::error!("cannot start the hook event thread: {e}");
        }
        Events { queue, counters }
    })
}

/// Warnings at most [`WARNINGS_PER_MINUTE`] a minute (a hook dropped every 5 s must not flood the journal).
const WARNINGS_PER_MINUTE: usize = 6;

struct OutboxSink {
    outbox: Outbox,
    warned: Vec<Instant>,
}

impl Sink for OutboxSink {
    fn event(&mut self, name: &str, data: &Value) -> bool {
        self.outbox.event(name, data)
    }

    fn warn(&mut self, message: &str) {
        let now = Instant::now();
        self.warned.retain(|t| now.duration_since(*t) < Duration::from_secs(60));
        if self.warned.len() < WARNINGS_PER_MINUTE {
            self.warned.push(now);
            log::warn!("{message}");
        }
    }
}

// ---- protocol ----------------------------------------------------------------------------------------------------

/// How long a modifier must have been tracked before it can be called stale (`drop_stale_modifiers`' default).
const DEFAULT_SETTLE_NS: u64 = 250_000_000;

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct DropStaleParams {
    #[serde(default = "default_settle")]
    settle_ns: u64,
}

fn default_settle() -> u64 {
    DEFAULT_SETTLE_NS
}

fn status() -> Value {
    json!({
        "running": lock(&RUNNING).is_some(),
        "mouse": MOUSE_HOOKED.load(Ordering::Relaxed),
        "last_event_tick": LAST_EVENT_TICK.load(Ordering::Relaxed),
        "reinstalls": REINSTALLS.load(Ordering::Relaxed),
        "dropped": EVENTS.get().map_or(0, |e| e.counters.dropped_total()),
        "latency": LATENCY.to_json(),
    })
}

fn set_policy(policy: Policy) {
    *lock(&POLICY) = policy;
    POLICY_GENERATION.fetch_add(1, Ordering::SeqCst);
}

pub fn register(registry: &mut Registry) {
    registry.feature("hook");
    // Answers once the hooks are installed (or refused); a no-op when the hook already runs.
    registry.deferred("hook.start", |ctx, params, responder| {
        if let Err(e) = parse_params::<NoParams>(params) {
            return responder.err(e);
        }
        events(ctx.outbox()); // the forwarder must run before the first callback queues anything
        thread::start(ctx.outbox().clone(), responder);
    });
    registry.deferred("hook.stop", |_, params, responder| {
        match parse_params::<NoParams>(params) {
            Ok(NoParams {}) => submit(Job::Stop(responder)),
            Err(e) => responder.err(e),
        }
    });
    registry.deferred("hook.reinstall", |_, params, responder| {
        match parse_params::<NoParams>(params) {
            Ok(NoParams {}) => submit(Job::Reinstall(responder)),
            Err(e) => responder.err(e),
        }
    });
    registry.deferred("hook.modifiers", |_, params, responder| {
        match parse_params::<NoParams>(params) {
            Ok(NoParams {}) => submit(Job::Modifiers(responder)),
            Err(e) => responder.err(e),
        }
    });
    registry.deferred("hook.drop_stale_modifiers", |_, params, responder| {
        match parse_params::<DropStaleParams>(params) {
            Ok(p) => submit(Job::DropStale {
                settle_ns: p.settle_ns,
                responder,
            }),
            Err(e) => responder.err(e),
        }
    });
    // Kept even while the hook is stopped: `hook.start` uses the latest one.
    registry.method("hook.set_policy", |_, params| {
        set_policy(parse_params::<Policy>(params)?);
        Ok(json!({}))
    });
    registry.method("hook.status", |_, params| {
        parse_params::<NoParams>(params)?;
        Ok(status())
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn idle_jobs_answer_without_a_thread() {
        // Nothing runs in unit tests: every job gets its idle answer instead of hanging.
        assert!(lock(&RUNNING).is_none());
        assert_eq!(status()["running"], false);
    }

    #[test]
    fn set_policy_moves_the_generation() {
        let before = POLICY_GENERATION.load(Ordering::SeqCst);
        let policy: Policy = serde_json::from_value(json!({"binding": {"key": 0x87}, "passthrough": true})).unwrap();
        set_policy(policy);
        assert!(POLICY_GENERATION.load(Ordering::SeqCst) > before);
        assert_eq!(*lock(&POLICY), policy);
        set_policy(Policy::default());
    }
}
