//! Method registry and dispatch.
//!
//! Namespaces (`sys`, later `hook`, `audio`, `whisper`, ...) register their methods in a [`Registry`] before the
//! server starts. Requests are dispatched on the reader thread, one at a time, in arrival order:
//!
//! - a **sync** method returns its result right away. It must be quick (no waiting on devices, COM or Whisper), since
//!   the next request waits for it;
//! - a **deferred** method gets a [`Responder`] and may answer later from its own worker thread, so its response
//!   can come after responses to later requests (the protocol allows that).
//!
//! A panic in a method becomes an `internal` error response and the helper keeps serving.

use std::collections::{BTreeMap, BTreeSet};
use std::panic::{self, AssertUnwindSafe};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::Sender;

use serde_json::Value;

use crate::outbox::Outbox;
use crate::protocol::{self, ErrorCode, MethodError, Request};
use crate::server::Exit;

type SyncMethod = dyn Fn(&Ctx, Value) -> Result<Value, MethodError> + Send + Sync;
type DeferredMethod = dyn Fn(&Ctx, Value, Responder) + Send + Sync;

enum Handler {
    Sync(Box<SyncMethod>),
    Deferred(Box<DeferredMethod>),
}

/// The methods and features the helper offers. Built once at start, then read-only.
#[derive(Default)]
pub struct Registry {
    methods: BTreeMap<String, Handler>,
    features: BTreeSet<String>,
}

impl std::fmt::Debug for Registry {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Registry")
            .field("methods", &self.methods.keys().collect::<Vec<_>>())
            .field("features", &self.features)
            .finish()
    }
}

impl Registry {
    pub fn new() -> Self {
        Self::default()
    }

    /// Announces a feature in `hello` and `sys.features` (usually the namespace, e.g. `"hook"`).
    pub fn feature(&mut self, name: &str) {
        self.features.insert(name.to_owned());
    }

    /// Registers a quick method that answers on the reader thread.
    ///
    /// # Panics
    /// When `name` is already registered (a programming error at start-up, never caused by input).
    pub fn method<F>(&mut self, name: &str, method: F)
    where
        F: Fn(&Ctx, Value) -> Result<Value, MethodError> + Send + Sync + 'static,
    {
        self.insert(name, Handler::Sync(Box::new(method)));
    }

    /// Registers a method that answers through its [`Responder`], possibly later and from another thread.
    ///
    /// # Panics
    /// When `name` is already registered.
    pub fn deferred<F>(&mut self, name: &str, method: F)
    where
        F: Fn(&Ctx, Value, Responder) + Send + Sync + 'static,
    {
        self.insert(name, Handler::Deferred(Box::new(method)));
    }

    fn insert(&mut self, name: &str, handler: Handler) {
        let previous = self.methods.insert(name.to_owned(), handler);
        assert!(previous.is_none(), "method `{name}` registered twice");
    }

    pub fn features(&self) -> Vec<String> {
        self.features.iter().cloned().collect()
    }

    pub fn methods(&self) -> Vec<String> {
        self.methods.keys().cloned().collect()
    }

    /// Runs one request; its response (now or later) goes to `ctx`'s outbox.
    pub(crate) fn dispatch(&self, ctx: &Ctx, request: Request) {
        let Request { id, method, params } = request;
        let responder = Responder::new(id, ctx.outbox.clone());
        let Some(handler) = self.methods.get(&method) else {
            responder.err(MethodError::new(
                ErrorCode::UnknownMethod,
                format!("unknown method `{method}`"),
            ));
            return;
        };
        match handler {
            Handler::Sync(run) => {
                match panic::catch_unwind(AssertUnwindSafe(|| run(ctx, params))) {
                    Ok(outcome) => responder.reply(outcome),
                    Err(_) => {
                        log::error!("method `{method}` panicked");
                        responder.err(MethodError::internal(PANICKED));
                    }
                }
            }
            Handler::Deferred(run) => {
                // On a panic the responder is dropped while unwinding and answers `internal` itself.
                if panic::catch_unwind(AssertUnwindSafe(|| run(ctx, params, responder))).is_err() {
                    log::error!("method `{method}` panicked");
                }
            }
        }
    }
}

const PANICKED: &str = "the method panicked; the helper's log has the details";

/// What a method can reach besides its params. Cheap to clone into a worker thread.
#[derive(Clone, Debug)]
pub struct Ctx {
    outbox: Outbox,
    stopping: Arc<AtomicBool>,
    exit: Sender<Exit>,
    features: Arc<[String]>,
    methods: Arc<[String]>,
}

impl Ctx {
    pub(crate) fn new(
        outbox: Outbox,
        stopping: Arc<AtomicBool>,
        exit: Sender<Exit>,
        registry: &Registry,
    ) -> Self {
        Self {
            outbox,
            stopping,
            exit,
            features: registry.features().into(),
            methods: registry.methods().into(),
        }
    }

    /// For sending events.
    pub fn outbox(&self) -> &Outbox {
        &self.outbox
    }

    pub fn features(&self) -> &[String] {
        &self.features
    }

    pub fn methods(&self) -> &[String] {
        &self.methods
    }

    /// True once the helper is stopping; long-running work should give up.
    pub fn is_stopping(&self) -> bool {
        self.stopping.load(Ordering::SeqCst)
    }

    /// Ends the helper cleanly: no further request is dispatched, lines already sent are still written.
    /// Callable from any thread.
    pub fn request_shutdown(&self) {
        self.stopping.store(true, Ordering::SeqCst);
        let _ = self.exit.send(Exit::Shutdown);
    }
}

/// The one response a request gets. Dropping it unanswered (or while a panic unwinds) answers `internal`, so
/// Python never waits forever for a request the helper accepted.
#[derive(Debug)]
pub struct Responder {
    id: u64,
    outbox: Outbox,
    answered: bool,
}

impl Responder {
    fn new(id: u64, outbox: Outbox) -> Self {
        Self {
            id,
            outbox,
            answered: false,
        }
    }

    pub fn id(&self) -> u64 {
        self.id
    }

    pub fn reply(mut self, outcome: Result<Value, MethodError>) {
        self.send(&outcome);
    }

    pub fn ok(self, result: Value) {
        self.reply(Ok(result));
    }

    pub fn err(self, error: MethodError) {
        self.reply(Err(error));
    }

    fn send(&mut self, outcome: &Result<Value, MethodError>) {
        self.answered = true;
        self.outbox.line(protocol::response(Some(self.id), outcome));
    }
}

impl Drop for Responder {
    fn drop(&mut self) {
        if !self.answered {
            let message = if std::thread::panicking() {
                PANICKED
            } else {
                "the method ended without a response"
            };
            self.send(&Err(MethodError::internal(message)));
        }
    }
}
