//! Protocol v1 messages (docs/NATIVE_HELPER.md, "Protocol v1"): parsing requests, writing responses and events.
//!
//! Everything here treats the incoming line as untrusted: a bad line becomes a [`Rejected`] carrying a
//! `bad_request` error (with the request id when one could be read), never a panic.

use serde::de::DeserializeOwned;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

/// Protocol major version, sent in `hello`. Python refuses any other and falls back to its own code.
pub const PROTOCOL: u32 = 1;
/// Longest accepted line, its `\n` not counted.
pub const MAX_LINE_BYTES: usize = 4 * 1024 * 1024;
/// Longest error message sent back. Messages can quote input (a method name, a serde error), so they are capped.
pub const MAX_MESSAGE_BYTES: usize = 512;

/// The error codes of protocol v1.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ErrorCode {
    BadRequest,
    UnknownMethod,
    /// The feature is not built in, or its device is missing.
    Unavailable,
    Timeout,
    Busy,
    /// Windows refused (UIPI, an elevated target, ...).
    Denied,
    /// The desktop is locked.
    Locked,
    Internal,
}

/// An error response's `error` object.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct MethodError {
    pub code: ErrorCode,
    pub message: String,
}

impl MethodError {
    pub fn new(code: ErrorCode, message: impl Into<String>) -> Self {
        Self {
            code,
            message: cap(message.into()),
        }
    }

    pub fn bad_request(message: impl Into<String>) -> Self {
        Self::new(ErrorCode::BadRequest, message)
    }

    pub fn internal(message: impl Into<String>) -> Self {
        Self::new(ErrorCode::Internal, message)
    }
}

impl std::fmt::Display for MethodError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{:?}: {}", self.code, self.message)
    }
}

impl std::error::Error for MethodError {}

/// A well-formed request. `params` is always a JSON object (`{}` when the request had none).
#[derive(Debug, PartialEq)]
pub struct Request {
    pub id: u64,
    pub method: String,
    pub params: Value,
}

/// A line that is not a well-formed request. `id` is the request's id when it could be read, so Python can fail
/// that one call; otherwise the response goes out with `"id": null`.
#[derive(Debug, PartialEq)]
pub struct Rejected {
    pub id: Option<u64>,
    pub error: MethodError,
}

/// Parses one line (without its `\n`) into a [`Request`].
pub fn parse_request(line: &[u8]) -> Result<Request, Rejected> {
    let unnamed = |message: String| Rejected {
        id: None,
        error: MethodError::bad_request(message),
    };
    let text =
        std::str::from_utf8(line).map_err(|_| unnamed("the line is not valid UTF-8".into()))?;
    // serde_json stops at 128 levels of nesting, so a deeply nested line is an error, not a stack overflow.
    let value: Value =
        serde_json::from_str(text).map_err(|e| unnamed(format!("invalid JSON: {e}")))?;
    let Value::Object(mut fields) = value else {
        return Err(unnamed("a request must be a JSON object".into()));
    };
    let id = fields
        .get("id")
        .and_then(Value::as_u64)
        .filter(|&id| id > 0)
        .ok_or_else(|| unnamed("`id` must be a positive integer".into()))?;
    let named = |message: &str| Rejected {
        id: Some(id),
        error: MethodError::bad_request(message),
    };
    let method = match fields.remove("method") {
        Some(Value::String(method)) if !method.is_empty() => method,
        _ => return Err(named("`method` must be a non-empty string")),
    };
    let params = match fields.remove("params") {
        None | Some(Value::Null) => Value::Object(Map::new()),
        Some(params @ Value::Object(_)) => params,
        Some(_) => return Err(named("`params` must be an object")),
    };
    Ok(Request { id, method, params })
}

/// `{"id":…,"ok":true,"result":…}` or `{"id":…,"ok":false,"error":{"code":…,"message":…}}`, without a newline.
pub fn response(id: Option<u64>, outcome: &Result<Value, MethodError>) -> String {
    #[derive(Serialize)]
    struct Success<'a> {
        id: Option<u64>,
        ok: bool,
        result: &'a Value,
    }
    #[derive(Serialize)]
    struct Failure<'a> {
        id: Option<u64>,
        ok: bool,
        error: &'a MethodError,
    }
    let line = match outcome {
        Ok(result) => serde_json::to_string(&Success {
            id,
            ok: true,
            result,
        }),
        Err(error) => serde_json::to_string(&Failure {
            id,
            ok: false,
            error,
        }),
    };
    line.unwrap_or_else(|_| unserializable(id))
}

/// `{"event":…,"data":…}`, without a newline.
pub fn event(name: &str, data: &Value) -> String {
    #[derive(Serialize)]
    struct Event<'a> {
        event: &'a str,
        data: &'a Value,
    }
    serde_json::to_string(&Event { event: name, data }).unwrap_or_else(|_| {
        // Unreachable with string-keyed JSON values; kept so a writer never panics.
        r#"{"event":"log","data":{"level":"error","message":"an event could not be serialized"}}"#
            .to_owned()
    })
}

/// Serializing a `Value` with string keys cannot fail; this keeps the writer panic-free regardless.
fn unserializable(id: Option<u64>) -> String {
    let id = id.map_or_else(|| "null".to_owned(), |id| id.to_string());
    format!(
        r#"{{"id":{id},"ok":false,"error":{{"code":"internal","message":"the result could not be serialized"}}}}"#
    )
}

/// A method's params as a typed struct; a mismatch is a `bad_request`.
pub fn parse_params<T: DeserializeOwned>(params: Value) -> Result<T, MethodError> {
    serde_json::from_value(params).map_err(|e| MethodError::bad_request(format!("bad params: {e}")))
}

/// Params of a method that takes none: anything but `{}` is a `bad_request`.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NoParams {}

fn cap(mut message: String) -> String {
    if message.len() > MAX_MESSAGE_BYTES {
        let mut end = MAX_MESSAGE_BYTES;
        while !message.is_char_boundary(end) {
            end -= 1;
        }
        message.truncate(end);
        message.push('…');
    }
    message
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn rejected(line: &str) -> Rejected {
        parse_request(line.as_bytes()).expect_err("should be rejected")
    }

    #[test]
    fn parses_a_request_with_params() {
        let request =
            parse_request(br#"{"id":17,"method":"paste.press","params":{"app":"notepad.exe"}}"#)
                .unwrap();
        assert_eq!(
            request,
            Request {
                id: 17,
                method: "paste.press".into(),
                params: json!({"app": "notepad.exe"})
            }
        );
    }

    #[test]
    fn missing_or_null_params_become_an_empty_object() {
        for line in [
            r#"{"id":1,"method":"sys.ping"}"#,
            r#"{"id":1,"method":"sys.ping","params":null}"#,
        ] {
            assert_eq!(parse_request(line.as_bytes()).unwrap().params, json!({}));
        }
    }

    #[test]
    fn unknown_top_level_fields_are_ignored() {
        let request = parse_request(br#"{"id":2,"method":"sys.ping","jsonrpc":"2.0"}"#).unwrap();
        assert_eq!(request.id, 2);
    }

    #[test]
    fn lines_that_are_not_a_json_object_are_rejected_without_an_id() {
        let not_utf8: &[u8] = b"{\"id\":1,\"method\":\"\xff\"}";
        let deep = format!("{}{}", "[".repeat(200), "]".repeat(200));
        let mut lines: Vec<Vec<u8>> = vec![not_utf8.to_vec()];
        for text in [
            "{not json",
            "",
            "[1,2]",
            "42",
            "\"sys.ping\"",
            "null",
            deep.as_str(),
        ] {
            lines.push(text.as_bytes().to_vec());
        }
        for line in lines {
            let r = parse_request(&line).expect_err("should be rejected");
            assert_eq!(r.id, None, "{:?}", String::from_utf8_lossy(&line));
            assert_eq!(r.error.code, ErrorCode::BadRequest);
        }
    }

    #[test]
    fn an_id_that_is_not_a_positive_integer_is_rejected_without_an_id() {
        for id in [
            "0",
            "-3",
            "1.5",
            "\"7\"",
            "null",
            "true",
            "18446744073709551616",
        ] {
            let r = rejected(&format!(r#"{{"id":{id},"method":"sys.ping"}}"#));
            assert_eq!(r.id, None, "id {id}");
            assert_eq!(r.error.code, ErrorCode::BadRequest);
        }
        assert_eq!(rejected(r#"{"method":"sys.ping"}"#).id, None);
    }

    #[test]
    fn a_bad_method_or_params_is_rejected_with_the_id() {
        for line in [
            r#"{"id":5}"#,
            r#"{"id":5,"method":7}"#,
            r#"{"id":5,"method":""}"#,
            r#"{"id":5,"method":"sys.ping","params":[1]}"#,
            r#"{"id":5,"method":"sys.ping","params":"x"}"#,
        ] {
            let r = rejected(line);
            assert_eq!(r.id, Some(5), "{line}");
            assert_eq!(r.error.code, ErrorCode::BadRequest, "{line}");
        }
    }

    #[test]
    fn writes_responses_and_events_as_compact_lines() {
        assert_eq!(
            response(Some(3), &Ok(json!({"pong": true}))),
            r#"{"id":3,"ok":true,"result":{"pong":true}}"#
        );
        assert_eq!(
            response(None, &Err(MethodError::bad_request("bad line"))),
            r#"{"id":null,"ok":false,"error":{"code":"bad_request","message":"bad line"}}"#
        );
        assert_eq!(
            event("hello", &json!({"protocol": 1})),
            r#"{"event":"hello","data":{"protocol":1}}"#
        );
    }

    #[test]
    fn a_string_with_a_newline_stays_on_one_line() {
        let line = response(Some(1), &Ok(json!({"text": "a\nb\r\n"})));
        assert!(!line.contains('\n') && !line.contains('\r'), "{line}");
    }

    #[test]
    fn error_codes_have_their_protocol_names() {
        let names: Vec<String> = [
            ErrorCode::BadRequest,
            ErrorCode::UnknownMethod,
            ErrorCode::Unavailable,
            ErrorCode::Timeout,
            ErrorCode::Busy,
            ErrorCode::Denied,
            ErrorCode::Locked,
            ErrorCode::Internal,
        ]
        .iter()
        .map(|c| {
            serde_json::to_value(c)
                .unwrap()
                .as_str()
                .unwrap()
                .to_owned()
        })
        .collect();
        assert_eq!(
            names,
            [
                "bad_request",
                "unknown_method",
                "unavailable",
                "timeout",
                "busy",
                "denied",
                "locked",
                "internal"
            ]
        );
    }

    #[test]
    fn long_messages_are_capped_on_a_char_boundary() {
        let e = MethodError::internal("ж".repeat(10_000));
        assert!(
            e.message.len() <= MAX_MESSAGE_BYTES + "…".len(),
            "{}",
            e.message.len()
        );
        assert!(e.message.ends_with('…'));
        assert_eq!(MethodError::internal("short").message, "short");
    }

    #[test]
    fn typed_params_reject_unknown_fields() {
        assert!(parse_params::<NoParams>(json!({})).is_ok());
        let e = parse_params::<NoParams>(json!({"x": 1})).unwrap_err();
        assert_eq!(e.code, ErrorCode::BadRequest);
    }
}
