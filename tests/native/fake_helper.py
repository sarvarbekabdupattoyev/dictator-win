"""A stand-in for dictator-native.exe that speaks protocol v1 (docs/NATIVE_HELPER.md), for supervisor tests.

Run as a script: `python fake_helper.py [options]`. With no options it behaves like the real helper on the shared
vectors (tests/native/protocol_cases.jsonl; test_native_vectors.py replays them against this file too), plus a
`test.*` namespace the supervisor tests drive. Fault options make it misbehave the ways a real helper could:

  --exit-after-hello-ms MS   exit with code 3 that long after hello (a crash)
  --crash-after N            exit with code 3 when request N+1 arrives
  --hang-after N             after N requests stop reading and answering (a hung reader)
  --no-hello                 never say hello (and never answer)
  --hello-delay-ms MS        say hello late
  --bad-hello KIND           first line is wrong: nonjson | notello | protocol2
  --garbage                  write junk lines (unreadable, unknown ids, bad names, one over 4 MiB) around answers
  --stderr-flood N           write N log lines to stderr right after hello (stalls if nobody drains stderr)
  --features a,b             extra features in hello (besides sys and test)
  --version V                version in hello
  --state DIR --faulty K     apply the fault options only to the first K launches (counted in DIR/launches)

test.* methods: echo (params back), sleep {ms, value} (answers later from a thread), emit {event, data, count},
error {code, message}, set {key, value} / get {key} (this process' memory), pid, exit {code}, hang, stderr {lines}.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

MAX_LINE = 4 * 1024 * 1024
MAX_ID = 2**64 - 1

_out_lock = threading.Lock()
_out = sys.stdout.buffer
_memory: dict[str, object] = {}


def write_raw(data: bytes) -> None:
    with _out_lock:
        try:
            _out.write(data)
            _out.flush()
        except OSError:
            os._exit(1)


def write(message: dict) -> None:
    write_raw(json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n")


def ok(id: int, result: object) -> None:
    write({"id": id, "ok": True, "result": result})


def err(id: int | None, code: str, message: str) -> None:
    write({"id": id, "ok": False, "error": {"code": code, "message": message}})


def parse_args(argv: list[str]) -> argparse.Namespace:
    a = argparse.ArgumentParser()
    a.add_argument("--exit-after-hello-ms", type=int)
    a.add_argument("--crash-after", type=int)
    a.add_argument("--hang-after", type=int)
    a.add_argument("--no-hello", action="store_true")
    a.add_argument("--hello-delay-ms", type=int, default=0)
    a.add_argument("--bad-hello", choices=["nonjson", "notello", "protocol2"])
    a.add_argument("--garbage", action="store_true")
    a.add_argument("--stderr-flood", type=int, default=0)
    a.add_argument("--features", default="")
    a.add_argument("--version", default="0.0.0-fake")
    a.add_argument("--state")
    a.add_argument("--faulty", type=int)
    a.add_argument("--exit-before-hello", type=lambda v: int(v, 0),
                   help="exit at once with this code, as Windows' loader does (0xC0000135: a DLL is missing)")
    return a.parse_args(argv)


FAULTS = ("exit_after_hello_ms", "crash_after", "hang_after", "bad_hello", "exit_before_hello")
FLAGS = ("no_hello", "garbage")


def apply_generations(args: argparse.Namespace) -> None:
    """With --state/--faulty, launches after the first K behave normally."""
    if not args.state or args.faulty is None:
        return
    counter = Path(args.state) / "launches"
    counter.parent.mkdir(parents=True, exist_ok=True)
    try:
        n = int(counter.read_text()) + 1
    except (OSError, ValueError):
        n = 1
    counter.write_text(str(n))
    if n > args.faulty:
        for name in FAULTS:
            setattr(args, name, None)
        for name in FLAGS:
            setattr(args, name, False)
        args.hello_delay_ms = 0


def garbage() -> None:
    write_raw(b"this is not json\n")
    write_raw(b"\xff\xfe\xfd\n")
    write_raw(b'{"id":987654321,"ok":true,"result":"nobody asked"}\n')
    write_raw(b'{"event":"bad name!","data":1}\n')
    write_raw(b'{"id":null,"ok":false,"error":{"code":"bad_request","message":"client bug"}}\n')
    write_raw(b"[1,2,3]\n")


def features_of(args: argparse.Namespace) -> list[str]:
    extra = [f for f in args.features.split(",") if f]
    return ["sys", "test", *extra]


METHODS = sorted(["sys.ping", "sys.features", "sys.shutdown", "test.echo", "test.sleep", "test.emit", "test.error",
                  "test.set", "test.get", "test.pid", "test.exit", "test.hang", "test.stderr"])


def hello(args: argparse.Namespace) -> None:
    if args.bad_hello == "nonjson":
        write_raw(b"Hello there\n")
        return
    if args.bad_hello == "notello":
        write({"event": "sys.log", "data": {"level": "info", "message": "too early"}})
        return
    protocol = 2 if args.bad_hello == "protocol2" else 1
    write({"event": "hello", "data": {"protocol": protocol, "version": args.version, "features": features_of(args)}})


def dispatch(args: argparse.Namespace, id: int, method: str, params: dict) -> bool:
    """Serve one request; False = stop reading (shutdown)."""
    def no_params() -> bool:
        if params:
            err(id, "bad_request", "unknown params")
            return False
        return True

    if method == "sys.ping":
        if no_params():
            ok(id, {"pong": True})
    elif method == "sys.features":
        if no_params():
            ok(id, {"protocol": 1, "version": args.version, "features": features_of(args), "methods": METHODS})
    elif method == "sys.shutdown":
        if no_params():
            ok(id, {})
            return False
    elif method == "test.echo":
        ok(id, params)
    elif method == "test.sleep":
        def later() -> None:
            time.sleep(params.get("ms", 0) / 1000)
            ok(id, {"value": params.get("value")})
        threading.Thread(target=later, daemon=True).start()
    elif method == "test.emit":
        for _ in range(int(params.get("count", 1))):
            write({"event": params["event"], "data": params.get("data")})
        ok(id, {})
    elif method == "test.error":
        err(id, params.get("code", "internal"), params.get("message", ""))
    elif method == "test.set":
        _memory[params["key"]] = params.get("value")
        ok(id, {})
    elif method == "test.get":
        ok(id, {"value": _memory.get(params["key"])})
    elif method == "test.pid":
        ok(id, {"pid": os.getpid()})
    elif method == "test.exit":
        with _out_lock:
            os._exit(int(params.get("code", 3)))
    elif method == "test.hang":
        while True:
            time.sleep(3600)
    elif method == "test.stderr":
        for i in range(int(params.get("lines", 1))):
            sys.stderr.write(f"INFO [fake] test: line {i} {params.get('text', '')}\n")
        sys.stderr.flush()
        ok(id, {})
    else:
        err(id, "unknown_method", f"unknown method {method}")
    return True


def read_line(stdin) -> tuple[bytes | None, bool]:
    """(line without "\\n", too_long); (None, False) at EOF."""
    chunk = stdin.readline(MAX_LINE + 1)
    if not chunk:
        return None, False
    if chunk.endswith(b"\n"):
        return chunk[:-1], False
    if len(chunk) <= MAX_LINE:
        return chunk, False                 # the last line, without "\n"
    while True:                             # over the limit: skip to the end of the line
        rest = stdin.readline(65536)
        if not rest or rest.endswith(b"\n"):
            return b"", True


def request_of(line: bytes) -> tuple[int | None, str | None, dict | None, str]:
    """(id, method, params, problem); problem "" when the request is good, "blank" for a blank line."""
    try:
        text = line.decode("utf-8")
    except UnicodeDecodeError:
        return None, None, None, "not UTF-8"
    text = text.rstrip("\r")
    if not text.strip():
        return None, None, None, "blank"
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None, None, None, "not JSON"
    if not isinstance(value, dict):
        return None, None, None, "not an object"
    id = value.get("id")
    if not isinstance(id, int) or isinstance(id, bool) or not 0 < id <= MAX_ID:
        return None, None, None, "no positive integer id"
    method = value.get("method")
    if not isinstance(method, str) or not method:
        return id, None, None, "bad method"
    params = value.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return id, None, None, "params must be an object"
    return id, method, params, ""


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    apply_generations(args)
    if args.exit_before_hello is not None:
        code = args.exit_before_hello
        os._exit(code - 2**32 if code >= 2**31 else code)     # an NTSTATUS as the signed int os._exit takes
    if args.no_hello:
        while True:
            time.sleep(3600)
    if args.hello_delay_ms:
        time.sleep(args.hello_delay_ms / 1000)
    hello(args)
    if args.stderr_flood:
        for i in range(args.stderr_flood):
            sys.stderr.write(f"INFO [main] fake: flood line {i} " + "x" * 80 + "\n")
        sys.stderr.flush()
    if args.exit_after_hello_ms is not None:
        def die() -> None:
            time.sleep(args.exit_after_hello_ms / 1000)
            with _out_lock:
                os._exit(3)
        threading.Thread(target=die, daemon=True).start()
    if args.garbage:
        garbage()
        write_raw(b"x" * (MAX_LINE + 10) + b"\n")
    stdin = sys.stdin.buffer
    served = 0
    while True:
        line, too_long = read_line(stdin)
        if line is None:
            return 0
        if too_long:
            err(None, "bad_request", "line too long")
            continue
        id, method, params, problem = request_of(line)
        if problem == "blank":
            continue
        if problem:
            err(id, "bad_request", problem)
            continue
        if args.crash_after is not None and served >= args.crash_after:
            with _out_lock:
                os._exit(3)
        if args.hang_after is not None and served >= args.hang_after:
            while True:
                time.sleep(3600)
        served += 1
        if args.garbage:
            garbage()
        if not dispatch(args, id, method, params):
            return 0


if __name__ == "__main__":
    code = main(sys.argv[1:])
    with _out_lock:
        _out.flush()
    os._exit(code)
