"""dictator.native.protocol: building requests and reading what the helper writes (untrusted input)."""
from __future__ import annotations

import json

import pytest

from dictator.contracts import NativeError
from dictator.native import protocol as p


def test_encode_request_is_one_compact_line():
    line = p.encode_request(7, "sys.ping", None)
    assert line.endswith(b"\n") and line.count(b"\n") == 1
    assert json.loads(line) == {"id": 7, "method": "sys.ping"}
    line = p.encode_request(8, "input.text", {"text": "salom\nдунё"})
    assert line.count(b"\n") == 1                       # the newline inside the text is escaped
    assert json.loads(line)["params"] == {"text": "salom\nдунё"}


@pytest.mark.parametrize("method", ["", "x" * 129, 7, None])
def test_encode_request_refuses_a_bad_method(method):
    with pytest.raises(NativeError) as e:
        p.encode_request(1, method, None)
    assert e.value.code == "bad_request"


def test_encode_request_refuses_params_that_are_not_an_object_or_not_json():
    for params in ([1, 2], "x", {"f": float("nan")}, {"s": "\ud800"}, {"o": object()}):
        with pytest.raises(NativeError) as e:
            p.encode_request(1, "sys.ping", params)
        assert e.value.code == "bad_request"


def test_encode_request_never_builds_a_line_over_the_limit():
    fits = "a" * (p.MAX_LINE - len(b'{"id":1,"method":"m","params":{"t":""}}'))
    assert len(p.encode_request(1, "m", {"t": fits})) == p.MAX_LINE + 1
    with pytest.raises(NativeError) as e:
        p.encode_request(1, "m", {"t": fits + "a"})
    assert e.value.code == "bad_request"


def test_only_the_helpers_own_error_codes_pass():
    for code, seen in (("denied", "denied"), ("unknown_method", "unknown_method"), ("not_running", "internal"),
                       ("lost", "internal"), ("bad\\nline", "internal"), ("", "internal"), (5, "internal")):
        line = json.dumps({"id": 4, "ok": False, "error": {"code": code, "message": "m"}}).encode()
        assert p.parse_line(line).code == seen


def test_parse_response_ok_and_error():
    r = p.parse_line(b'{"id":3,"ok":true,"result":{"pong":true}}\n')
    assert r == p.Response(id=3, ok=True, result={"pong": True})
    r = p.parse_line(b'{"id":4,"ok":false,"error":{"code":"denied","message":"UIPI"}}\r\n')
    assert r == p.Response(id=4, ok=False, code="denied", message="UIPI")
    r = p.parse_line(b'{"id":null,"ok":false,"error":{"code":"bad_request","message":"x"}}')
    assert r.id is None and not r.ok


def test_parse_event_and_blank_lines():
    assert p.parse_line(b'{"event":"hook.input","data":{"kind":"key"}}') == p.Event("hook.input", {"kind": "key"})
    assert p.parse_line(b'{"event":"sys.log"}') == p.Event("sys.log", None)
    assert p.parse_line(b"") is None
    assert p.parse_line(b"  \r\n") is None


def test_error_fields_are_bounded():
    long = "m" * 5000
    r = p.parse_line(json.dumps({"id": 1, "ok": False, "error": {"code": "x" * 200, "message": long}}).encode())
    assert len(r.message) <= p.MAX_ERROR_MESSAGE and len(r.code) <= 64
    r = p.parse_line(b'{"id":1,"ok":false,"error":{"code":5}}')
    assert r.code == "internal" and r.message == ""


@pytest.mark.parametrize("raw", [
    b"\xff\xfe",                                   # not UTF-8
    b"{not json",
    b"[1,2]", b"42", b"null", b'"x"',              # not an object
    b'{"id":1}',                                   # neither response nor event
    b'{"id":1,"ok":"yes","result":1}',             # ok not a bool
    b'{"id":true,"ok":true}', b'{"id":0,"ok":true}', b'{"id":-2,"ok":true}', b'{"id":1.5,"ok":true}',
    b'{"id":"1","ok":true}',
    b'{"id":1,"ok":false}',                        # error missing
    b'{"id":1,"ok":false,"error":"boom"}',
    b'{"event":5}', b'{"event":""}', b'{"event":"' + b"e" * 200 + b'"}', b'{"event":"a b"}',
    b"[" * 100000 + b"]" * 100000,                 # deeper than the parser allows
])
def test_garbage_is_a_protocol_violation(raw):
    with pytest.raises(p.ProtocolViolation):
        p.parse_line(raw)


def test_hello_is_checked():
    hello = p.parse_hello(p.Event("hello", {"protocol": 1, "version": "0.6.1", "features": ["sys", "hook"]}))
    assert hello == p.Hello(protocol=1, version="0.6.1", features=("sys", "hook"))
    with pytest.raises(p.IncompatibleProtocol) as e:
        p.parse_hello(p.Event("hello", {"protocol": 2, "version": "9.0.0", "features": []}))
    assert e.value.protocol == 2
    for bad in (p.Event("hook.input", {}), p.Event("hello", None), p.Event("hello", {"protocol": "1"}),
                p.Event("hello", {"protocol": True, "version": "1", "features": []}),
                p.Event("hello", {"protocol": 1, "version": 1, "features": []}),
                p.Event("hello", {"protocol": 1, "version": "v" * 100, "features": []}),
                p.Event("hello", {"protocol": 1, "version": "1", "features": "sys"}),
                p.Event("hello", {"protocol": 1, "version": "1", "features": ["Sys!"]}),
                p.Event("hello", {"protocol": 1, "version": "1", "features": ["f"] * 100})):
        with pytest.raises(p.ProtocolViolation):
            p.parse_hello(bad)
