//! The `sys` namespace: `sys.ping`, `sys.clock`, `sys.features`, `sys.shutdown` (and the `hello` event's contents).

use serde_json::{Value, json};

use crate::dispatch::Registry;
use crate::protocol::{NoParams, PROTOCOL, parse_params};

/// The `hello` event's data: what Python checks before using the helper.
pub fn hello(features: &[String]) -> Value {
    json!({"protocol": PROTOCOL, "version": crate::VERSION, "features": features})
}

pub fn register(registry: &mut Registry) {
    registry.feature("sys");
    // Answered on the reader thread: a pong proves the reader is not stuck.
    registry.method("sys.ping", |_, params| {
        parse_params::<NoParams>(params)?;
        Ok(json!({"pong": true}))
    });
    // The helper's clock (Python's `perf_counter_ns`): lets Python check that times compare directly.
    registry.method("sys.clock", |_, params| {
        parse_params::<NoParams>(params)?;
        Ok(json!({"now": crate::clock::now_ns()}))
    });
    registry.method("sys.features", |ctx, params| {
        parse_params::<NoParams>(params)?;
        let mut info = hello(ctx.features());
        info["methods"] = json!(ctx.methods());
        Ok(info)
    });
    // Deferred so the answer is queued before the stop: Python sees the `ok`, then stdout closes.
    registry.deferred("sys.shutdown", |ctx, params, responder| {
        match parse_params::<NoParams>(params) {
            Ok(NoParams {}) => {
                responder.ok(json!({}));
                ctx.request_shutdown();
            }
            Err(e) => responder.err(e),
        }
    });
}
