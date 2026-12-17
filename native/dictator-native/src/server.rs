//! The serving loop: `hello` first, then a reader thread that reads lines and dispatches them, until stdin ends,
//! `sys.shutdown`, or stdout breaks. Stopping takes well under a second whatever the reader is doing.

use std::io::{BufRead, Write};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError, TrySendError};
use std::thread;
use std::time::{Duration, Instant};

use crate::dispatch::{Ctx, Registry};
use crate::framing::{Line, LineReader};
use crate::outbox::{self, Outbox};
use crate::protocol::{self, MAX_LINE_BYTES, MethodError};
use crate::sys;

/// How long stopping may take to flush what is queued; the helper must be gone within 1 s, and process teardown
/// needs the rest.
const STOP_BUDGET: Duration = Duration::from_millis(500);

/// Why serving ended.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Exit {
    /// stdin reached its end: the app closed the pipe or exited.
    InputClosed,
    /// `sys.shutdown`, or a method called [`Ctx::request_shutdown`].
    Shutdown,
    /// Reading stdin failed.
    InputFailed,
    /// Writing stdout failed: nobody reads the helper any more.
    OutputFailed,
}

impl Exit {
    /// The process exit code: 0 for a clean end, 1 for a broken pipe.
    pub fn code(self) -> i32 {
        match self {
            Exit::InputClosed | Exit::Shutdown => 0,
            Exit::InputFailed | Exit::OutputFailed => 1,
        }
    }
}

/// Serves protocol v1 on `input`/`output` with the methods in `registry`, and returns why it stopped.
pub fn serve<R, W>(input: R, output: W, registry: Registry) -> Exit
where
    R: BufRead + Send + 'static,
    W: Write + Send + 'static,
{
    let (line_tx, line_rx) = mpsc::sync_channel(outbox::QUEUE_LINES);
    let (exit_tx, exit_rx) = mpsc::channel();
    let outbox = Outbox::new(line_tx);

    // The writer drops `writer_done` when it ends, which is how stopping knows the last line is out.
    let (writer_done, writer_ended) = mpsc::channel::<()>();
    let on_write_failure = {
        let exit_tx = exit_tx.clone();
        // Captured by the writer thread, so it is dropped (and reports) if that thread panics.
        let guard = ExitOnPanic {
            exit: Exit::OutputFailed,
            tx: exit_tx.clone(),
        };
        move || {
            let _ = exit_tx.send(Exit::OutputFailed);
            drop(writer_done);
            drop(guard);
        }
    };
    if let Err(e) = outbox::spawn_writer(output, line_rx, on_write_failure) {
        log::error!("cannot start the writer thread: {e}");
        return Exit::OutputFailed;
    }

    let stopping = Arc::new(AtomicBool::new(false));
    let ctx = Ctx::new(outbox.clone(), Arc::clone(&stopping), exit_tx.clone(), &registry);
    outbox.event("hello", &sys::hello(ctx.features()));

    let reader = thread::Builder::new().name("reader".into()).spawn({
        let ctx = ctx.clone();
        let guard = ExitOnPanic {
            exit: Exit::InputFailed,
            tx: exit_tx.clone(),
        };
        move || {
            let _guard = guard;
            if let Some(exit) = read_requests(input, &registry, &ctx) {
                let _ = exit_tx.send(exit);
            }
        }
    });
    if let Err(e) = reader {
        log::error!("cannot start the reader thread: {e}");
        return Exit::InputFailed;
    }

    // `ctx` keeps a sender alive, so this waits for a real reason.
    let exit = exit_rx.recv().unwrap_or(Exit::InputClosed);
    stopping.store(true, Ordering::SeqCst);
    log::debug!("stopping: {exit:?}");
    stop_writer(&outbox, &writer_ended);
    // The reader may still be blocked on stdin; returning from `main` ends the process and it with it.
    exit
}

/// Reads and dispatches requests until the input ends or fails (`Some`) or stopping begins (`None`).
fn read_requests<R: BufRead>(input: R, registry: &Registry, ctx: &Ctx) -> Option<Exit> {
    let mut lines = LineReader::new(input, MAX_LINE_BYTES);
    loop {
        if ctx.is_stopping() {
            return None;
        }
        let line = match lines.next_line() {
            Ok(Some(line)) => line,
            Ok(None) => return Some(Exit::InputClosed),
            Err(e) => {
                log::error!("stdin read failed: {e}");
                return Some(Exit::InputFailed);
            }
        };
        if ctx.is_stopping() {
            return None;
        }
        match line {
            Line::TooLong { len } => {
                let error =
                    MethodError::bad_request(format!("the line has {len} bytes; the limit is {MAX_LINE_BYTES}"));
                ctx.outbox().line(protocol::response(None, &Err(error)));
            }
            Line::Data(bytes) if bytes.iter().all(u8::is_ascii_whitespace) => {} // blank lines are ignored
            Line::Data(bytes) => match protocol::parse_request(&bytes) {
                Ok(request) => registry.dispatch(ctx, request),
                Err(rejected) => {
                    // Never log the line itself: it can carry the user's text. Debug only: the client gets the
                    // error, and a flood of bad lines must not fill stderr.
                    log::debug!("rejected a {}-byte line: {}", bytes.len(), rejected.error.message);
                    ctx.outbox().line(protocol::response(rejected.id, &Err(rejected.error)));
                }
            },
        }
    }
}

/// Reports `exit` when dropped during a panic. The reader and writer threads each own one, so a bug outside any
/// method (which `catch_unwind` in the dispatcher does not cover) ends serving instead of leaving `serve` waiting.
struct ExitOnPanic {
    exit: Exit,
    tx: mpsc::Sender<Exit>,
}

impl Drop for ExitOnPanic {
    fn drop(&mut self) {
        if thread::panicking() {
            let _ = self.tx.send(self.exit);
        }
    }
}

/// Lets the writer flush what is queued, within [`STOP_BUDGET`].
fn stop_writer(outbox: &Outbox, writer_ended: &mpsc::Receiver<()>) {
    let deadline = Instant::now() + STOP_BUDGET;
    loop {
        match outbox.try_stop() {
            Ok(()) | Err(TrySendError::Disconnected(())) => break,
            Err(TrySendError::Full(())) if Instant::now() < deadline => thread::sleep(Duration::from_millis(2)),
            Err(TrySendError::Full(())) => {
                log::warn!("stdout is not being read; stopping without flushing");
                return;
            }
        }
    }
    if writer_ended.recv_timeout(deadline.saturating_duration_since(Instant::now())) == Err(RecvTimeoutError::Timeout) {
        log::warn!("the writer did not finish in time");
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{Value, json};
    use std::io::Cursor;
    use std::sync::Mutex;

    /// An output the test can read after serving ends.
    #[derive(Clone, Default)]
    struct Captured(Arc<Mutex<Vec<u8>>>);

    impl Write for Captured {
        fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
            self.0.lock().unwrap().extend_from_slice(buf);
            Ok(buf.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    impl Captured {
        fn messages(&self) -> Vec<Value> {
            let bytes = self.0.lock().unwrap().clone();
            let text = String::from_utf8(bytes).unwrap();
            assert!(
                text.is_empty() || text.ends_with('\n'),
                "output must end in a newline: {text:?}"
            );
            text.lines().map(|l| serde_json::from_str(l).unwrap()).collect()
        }
    }

    fn registry() -> Registry {
        let mut registry = Registry::new();
        sys::register(&mut registry);
        registry.method("test.panic", |_, _| panic!("boom"));
        registry.deferred("test.panic_later", |_, _, _| panic!("boom"));
        registry.deferred("test.echo_later", |_, params, responder| {
            thread::spawn(move || {
                thread::sleep(Duration::from_millis(20));
                responder.ok(params);
            });
        });
        registry.deferred("test.forget", |_, _, _responder| {});
        registry.deferred("test.stop_later", |ctx, _, responder| {
            responder.ok(json!({}));
            let ctx = ctx.clone();
            thread::spawn(move || {
                thread::sleep(Duration::from_millis(20));
                ctx.request_shutdown();
            });
        });
        registry
    }

    /// Serves `input` to its end and returns the exit and every message after `hello`.
    fn run(input: impl Into<Vec<u8>>) -> (Exit, Vec<Value>) {
        let out = Captured::default();
        let exit = serve(Cursor::new(input.into()), out.clone(), registry());
        let mut messages = out.messages();
        let hello = messages.remove(0);
        assert_eq!(hello["event"], "hello", "first line must be hello: {hello}");
        (exit, messages)
    }

    fn ok(id: u64, result: Value) -> Value {
        json!({"id": id, "ok": true, "result": result})
    }

    fn code(message: &Value) -> &str {
        message["error"]["code"].as_str().unwrap_or_default()
    }

    #[test]
    fn hello_comes_first_and_names_protocol_version_and_features() {
        let out = Captured::default();
        assert_eq!(
            serve(Cursor::new(Vec::new()), out.clone(), registry()),
            Exit::InputClosed
        );
        let messages = out.messages();
        assert_eq!(
            messages,
            vec![json!({"event": "hello", "data": {"protocol": 1, "version": crate::VERSION, "features": ["sys"]}})]
        );
    }

    #[test]
    fn ping_answers_pong() {
        let (exit, messages) = run("{\"id\":1,\"method\":\"sys.ping\"}\n");
        assert_eq!(exit, Exit::InputClosed);
        assert_eq!(messages, vec![ok(1, json!({"pong": true}))]);
    }

    #[test]
    fn features_lists_features_and_methods() {
        let (_, messages) = run("{\"id\":4,\"method\":\"sys.features\"}\n");
        let result = &messages[0]["result"];
        assert_eq!(result["protocol"], 1);
        assert_eq!(result["features"], json!(["sys"]));
        let methods: Vec<&str> = result["methods"]
            .as_array()
            .unwrap()
            .iter()
            .map(|m| m.as_str().unwrap())
            .collect();
        assert!(
            methods.contains(&"sys.ping") && methods.contains(&"sys.shutdown"),
            "{methods:?}"
        );
    }

    #[test]
    fn unknown_methods_and_bad_lines_get_errors_and_serving_goes_on() {
        let input = "{\"id\":2,\"method\":\"nope.nothing\"}\n{oops\n\n   \n{\"id\":3,\"method\":\"sys.ping\"}\n";
        let (_, messages) = run(input);
        assert_eq!(messages.len(), 3, "{messages:?}");
        assert_eq!(
            (messages[0]["id"].clone(), code(&messages[0])),
            (json!(2), "unknown_method")
        );
        assert_eq!(
            (messages[1]["id"].clone(), code(&messages[1])),
            (Value::Null, "bad_request")
        );
        assert_eq!(messages[2], ok(3, json!({"pong": true})));
    }

    #[test]
    fn a_line_over_4_mib_is_a_bad_request_and_the_next_line_is_served() {
        let mut input = vec![b'x'; MAX_LINE_BYTES + 1];
        input.extend_from_slice(b"\n{\"id\":9,\"method\":\"sys.ping\"}\n");
        let (_, messages) = run(input);
        assert_eq!(
            (messages[0]["id"].clone(), code(&messages[0])),
            (Value::Null, "bad_request")
        );
        assert_eq!(messages[1], ok(9, json!({"pong": true})));
    }

    #[test]
    fn a_panicking_method_answers_internal_and_serving_goes_on() {
        let input = "{\"id\":1,\"method\":\"test.panic\"}\n{\"id\":2,\"method\":\"test.panic_later\"}\n\
                     {\"id\":3,\"method\":\"sys.ping\"}\n";
        let (exit, messages) = run(input);
        assert_eq!(exit, Exit::InputClosed);
        assert_eq!((messages[0]["id"].clone(), code(&messages[0])), (json!(1), "internal"));
        assert_eq!((messages[1]["id"].clone(), code(&messages[1])), (json!(2), "internal"));
        assert_eq!(messages[2], ok(3, json!({"pong": true})));
    }

    #[test]
    fn a_deferred_method_may_answer_from_another_thread_after_later_requests() {
        let out = Captured::default();
        let (rx, mut tx) = std::io::pipe().unwrap();
        let reader = std::io::BufReader::new(rx);
        let server = thread::spawn({
            let out = out.clone();
            move || serve(reader, out, registry())
        });
        tx.write_all(b"{\"id\":1,\"method\":\"test.echo_later\",\"params\":{\"n\":5}}\n")
            .unwrap();
        tx.write_all(b"{\"id\":2,\"method\":\"sys.ping\"}\n").unwrap();
        thread::sleep(Duration::from_millis(200));
        drop(tx);
        assert_eq!(server.join().unwrap(), Exit::InputClosed);
        let messages = out.messages();
        assert_eq!(&messages[1..], &[ok(2, json!({"pong": true})), ok(1, json!({"n": 5}))]);
    }

    #[test]
    fn a_deferred_method_that_never_answers_gets_internal() {
        let (_, messages) = run("{\"id\":6,\"method\":\"test.forget\"}\n");
        assert_eq!((messages[0]["id"].clone(), code(&messages[0])), (json!(6), "internal"));
    }

    #[test]
    fn shutdown_answers_then_stops_without_serving_later_lines() {
        let input = "{\"id\":1,\"method\":\"sys.shutdown\"}\n{\"id\":2,\"method\":\"sys.ping\"}\n";
        let (exit, messages) = run(input);
        assert_eq!(exit, Exit::Shutdown);
        assert_eq!(messages, vec![ok(1, json!({}))]);
    }

    #[test]
    fn methods_without_params_refuse_unknown_params() {
        let (_, messages) = run("{\"id\":1,\"method\":\"sys.ping\",\"params\":{\"x\":1}}\n");
        assert_eq!(
            (messages[0]["id"].clone(), code(&messages[0])),
            (json!(1), "bad_request")
        );
    }

    #[test]
    fn shutdown_from_another_thread_ends_serving_while_the_reader_waits_for_input() {
        let out = Captured::default();
        let (rx, mut tx) = std::io::pipe().unwrap();
        tx.write_all(b"{\"id\":1,\"method\":\"test.stop_later\"}\n").unwrap();
        let started = Instant::now();
        // `tx` stays open: the reader is blocked on input when the shutdown comes.
        let exit = serve(std::io::BufReader::new(rx), out.clone(), registry());
        assert_eq!(exit, Exit::Shutdown);
        assert!(started.elapsed() < Duration::from_secs(1), "{:?}", started.elapsed());
        assert_eq!(&out.messages()[1..], &[ok(1, json!({}))]);
        drop(tx);
    }

    #[test]
    fn a_broken_output_ends_serving() {
        struct Broken;
        impl Write for Broken {
            fn write(&mut self, _: &[u8]) -> std::io::Result<usize> {
                Err(std::io::ErrorKind::BrokenPipe.into())
            }
            fn flush(&mut self) -> std::io::Result<()> {
                Err(std::io::ErrorKind::BrokenPipe.into())
            }
        }
        let (rx, _tx) = std::io::pipe().unwrap();
        let started = Instant::now();
        assert_eq!(
            serve(std::io::BufReader::new(rx), Broken, registry()),
            Exit::OutputFailed
        );
        assert!(started.elapsed() < Duration::from_secs(1));
    }

    /// Runs `serve` on its own thread; `None` if it has not returned within `limit` (a hang).
    fn serve_within<R, W>(input: R, output: W, limit: Duration) -> Option<Exit>
    where
        R: BufRead + Send + 'static,
        W: Write + Send + 'static,
    {
        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let _ = tx.send(serve(input, output, registry()));
        });
        rx.recv_timeout(limit).ok()
    }

    #[test]
    fn a_panic_while_reading_ends_serving_instead_of_hanging() {
        struct PanickingInput;
        impl std::io::Read for PanickingInput {
            fn read(&mut self, _: &mut [u8]) -> std::io::Result<usize> {
                panic!("reader bug")
            }
        }
        impl BufRead for PanickingInput {
            fn fill_buf(&mut self) -> std::io::Result<&[u8]> {
                panic!("reader bug")
            }
            fn consume(&mut self, _: usize) {}
        }
        let started = Instant::now();
        assert_eq!(
            serve_within(PanickingInput, Captured::default(), Duration::from_secs(3)),
            Some(Exit::InputFailed)
        );
        assert!(started.elapsed() < Duration::from_secs(1), "{:?}", started.elapsed());
    }

    #[test]
    fn a_panic_while_writing_ends_serving_instead_of_hanging() {
        struct PanickingOutput;
        impl Write for PanickingOutput {
            fn write(&mut self, _: &[u8]) -> std::io::Result<usize> {
                panic!("writer bug")
            }
            fn flush(&mut self) -> std::io::Result<()> {
                Ok(())
            }
        }
        let (rx, tx) = std::io::pipe().unwrap();
        let started = Instant::now();
        let exit = serve_within(std::io::BufReader::new(rx), PanickingOutput, Duration::from_secs(3));
        assert_eq!(exit, Some(Exit::OutputFailed));
        assert!(started.elapsed() < Duration::from_secs(1), "{:?}", started.elapsed());
        drop(tx);
    }

    #[test]
    fn stopping_with_a_stalled_stdout_still_ends_within_a_second() {
        /// Accepts nothing, ever: a client that stopped reading stdout.
        struct Stalled;
        impl Write for Stalled {
            fn write(&mut self, _: &[u8]) -> std::io::Result<usize> {
                loop {
                    thread::sleep(Duration::from_secs(60));
                }
            }
            fn flush(&mut self) -> std::io::Result<()> {
                Ok(())
            }
        }
        // test.stop_later answers, then asks to stop 20 ms later; by then the pings have filled the queue and the
        // reader is blocked on it.
        let mut input = b"{\"id\":1,\"method\":\"test.stop_later\"}\n".to_vec();
        for id in 2..(outbox::QUEUE_LINES as u64 + 50) {
            input.extend_from_slice(format!("{{\"id\":{id},\"method\":\"sys.ping\"}}\n").as_bytes());
        }
        let (rx, mut tx) = std::io::pipe().unwrap();
        thread::spawn(move || {
            let _ = tx.write_all(&input);
            thread::sleep(Duration::from_secs(5)); // keep stdin open: the stop must not depend on EOF
        });
        let started = Instant::now();
        let exit = serve_within(std::io::BufReader::new(rx), Stalled, Duration::from_secs(3));
        assert_eq!(exit, Some(Exit::Shutdown));
        assert!(started.elapsed() < Duration::from_secs(1), "{:?}", started.elapsed());
    }

    #[test]
    fn log_events_carry_level_and_message() {
        let (tx, rx) = mpsc::sync_channel(4);
        let outbox = Outbox::new(tx);
        assert!(outbox.log(log::Level::Warn, "hook reinstalled"));
        let crate::outbox::Outgoing::Line(line) = rx.recv().unwrap() else {
            panic!("expected a line")
        };
        assert_eq!(
            line,
            r#"{"event":"log","data":{"level":"warn","message":"hook reinstalled"}}"#
        );
    }
}
