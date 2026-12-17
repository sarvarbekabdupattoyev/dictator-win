"""Protocol v1 between Dictator and dictator-native.exe: JSON Lines over the child's stdin/stdout.

Pure functions (no I/O), so both the supervisor and the tests use them. Everything the helper writes is untrusted
input: a line is parsed into a typed `Response` or `Event`, or refused with `ProtocolViolation`; sizes are bounded.
The rules are in docs/NATIVE_HELPER.md ("Protocol v1"); tests/native/protocol_cases.jsonl pins the helper's side.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from ..contracts import NativeError

PROTOCOL_MAJOR = 1
MAX_LINE = 4 * 1024 * 1024          # bytes per line, without the "\n"; the helper refuses longer lines
MAX_METHOD = 128
MAX_EVENT = 64
# The codes the helper answers with (docs/NATIVE_HELPER.md). Anything else becomes `internal`: a helper must not
# forge a local code (`not_running`, `lost`: callers fall back on those) or put odd text into the journal.
HELPER_CODES = frozenset({"bad_request", "unknown_method", "unavailable", "timeout", "busy", "denied", "locked",
                          "internal"})
MAX_ERROR_MESSAGE = 512
MAX_VERSION = 64
MAX_FEATURES = 64

_EVENT_NAME = re.compile(rf"[A-Za-z0-9_.]{{1,{MAX_EVENT}}}")
_FEATURE = re.compile(r"[a-z0-9_]{1,32}")
_VERSION = re.compile(rf"[0-9A-Za-z.+\-]{{1,{MAX_VERSION}}}")


class ProtocolViolation(ValueError):
    """The helper wrote something that is not a protocol v1 line (logged and skipped; before hello it is fatal)."""


class IncompatibleProtocol(Exception):
    """The helper speaks another protocol major: restarting the same executable cannot help."""

    def __init__(self, protocol: int):
        super().__init__(f"the helper speaks protocol {protocol}, Dictator speaks {PROTOCOL_MAJOR}")
        self.protocol = protocol


@dataclass(frozen=True)
class Response:
    id: int | None
    ok: bool
    result: Any = None
    code: str = ""
    message: str = ""


@dataclass(frozen=True)
class Event:
    name: str
    data: Any = None


@dataclass(frozen=True)
class Hello:
    protocol: int
    version: str
    features: tuple[str, ...]


def encode_request(id: int, method: str, params: dict[str, Any] | None) -> bytes:
    """One request line (with its "\\n"). NativeError(bad_request) when it can't be sent as is."""
    if not isinstance(method, str) or not method or len(method) > MAX_METHOD:
        raise NativeError("bad_request", "invalid method name")
    if params is not None and not isinstance(params, dict):
        raise NativeError("bad_request", "params must be an object")
    message: dict[str, Any] = {"id": id, "method": method}
    if params is not None:
        message["params"] = params
    try:
        line = json.dumps(message, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as e:
        raise NativeError("bad_request", f"params are not JSON: {e.__class__.__name__}") from None
    if len(line) > MAX_LINE:
        raise NativeError("bad_request", f"request too large ({len(line)} bytes)")
    return line + b"\n"


def parse_line(raw: bytes) -> Response | Event | None:
    """One line from the helper's stdout. None for a blank line; ProtocolViolation for anything else unreadable."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ProtocolViolation("not UTF-8") from None
    text = text.rstrip("\r\n")
    if not text.strip():
        return None
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        raise ProtocolViolation("not JSON") from None
    if not isinstance(value, dict):
        raise ProtocolViolation("not a JSON object")
    if "event" in value:
        name = value["event"]
        if not isinstance(name, str) or not _EVENT_NAME.fullmatch(name):
            raise ProtocolViolation("bad event name")
        return Event(name, value.get("data"))
    if "ok" in value and "id" in value:
        return _response(value)
    raise ProtocolViolation("neither a response nor an event")


def _response(value: dict[str, Any]) -> Response:
    id = value["id"]
    if id is not None and (not isinstance(id, int) or isinstance(id, bool) or id <= 0):
        raise ProtocolViolation("bad id")
    ok = value["ok"]
    if not isinstance(ok, bool):
        raise ProtocolViolation("ok is not a boolean")
    if ok:
        return Response(id=id, ok=True, result=value.get("result"))
    error = value.get("error")
    if not isinstance(error, dict):
        raise ProtocolViolation("error response without an error object")
    code = error.get("code")
    message = error.get("message")
    return Response(id=id, ok=False,
                    code=code if code in HELPER_CODES else "internal",
                    message=message[:MAX_ERROR_MESSAGE] if isinstance(message, str) else "")


def parse_hello(event: Event) -> Hello:
    """The helper's first line. IncompatibleProtocol for another major, ProtocolViolation for a malformed hello."""
    if event.name != "hello" or not isinstance(event.data, dict):
        raise ProtocolViolation("the first line is not hello")
    data = event.data
    protocol = data.get("protocol")
    if not isinstance(protocol, int) or isinstance(protocol, bool):
        raise ProtocolViolation("hello without a protocol number")
    if protocol != PROTOCOL_MAJOR:
        raise IncompatibleProtocol(protocol)
    version = data.get("version")
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise ProtocolViolation("hello with a bad version")
    features = data.get("features")
    if (not isinstance(features, list) or len(features) > MAX_FEATURES
            or not all(isinstance(f, str) and _FEATURE.fullmatch(f) for f in features)):
        raise ProtocolViolation("hello with bad features")
    return Hello(protocol=protocol, version=version, features=tuple(dict.fromkeys(features)))
