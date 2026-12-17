"""winctl's send_chord / send_text use the native helper when `use("input")`, and the Python SendInput otherwise."""
import pytest

from dictator.contracts import NativeError
from dictator.winctl import uia
from dictator.winctl.desktop import DesktopError


class StubHelper:
    def __init__(self):
        self.ready = True
        self.calls = []
        self.fail: dict[int, NativeError] = {}      # call number (1-based) -> error

    def use(self, capability, *, wait=0.0):
        assert capability == "input"
        return self.ready

    def call(self, method, params=None, timeout=5.0):
        self.calls.append((method, params))
        error = self.fail.get(len(self.calls))
        if error:
            raise error
        return {}


@pytest.fixture
def helper(monkeypatch):
    h = StubHelper()
    monkeypatch.setattr(uia, "_native_source", lambda: h)
    sent = []
    monkeypatch.setattr(uia, "_send", lambda inputs, guard=None: sent.append(len(inputs)))
    h.python_sent = sent
    return h


def test_a_chord_goes_to_the_helper_after_the_guard(helper):
    order = []
    helper_call = helper.call
    helper.call = lambda *a, **k: (order.append("call"), helper_call(*a, **k))[1]
    uia.send_chord("ctrl+s", guard=lambda: order.append("guard"))
    assert order == ["guard", "call"]
    assert helper.calls == [("input.chord", {"chord": "ctrl+s", "source": "agent"})]
    assert helper.python_sent == []


def test_forbidden_chords_never_reach_the_helper(helper):
    for chord in ("win+r", "ctrl+alt+delete"):
        with pytest.raises(DesktopError):
            uia.send_chord(chord)
    assert helper.calls == [] and helper.python_sent == []


def test_a_stopped_guard_sends_nothing(helper):
    def refuse():
        raise DesktopError("front changed")
    with pytest.raises(DesktopError, match="front changed"):
        uia.send_chord("ctrl+s", guard=refuse)
    assert helper.calls == []


def test_without_the_helper_python_sends(helper):
    helper.ready = False
    uia.send_chord("ctrl+s")
    assert helper.calls == [] and helper.python_sent == [4]


@pytest.mark.parametrize("code", ["not_running", "busy", "unavailable", "unknown_method"])
def test_a_helper_that_cannot_take_it_falls_back_to_python(helper, code):
    helper.fail[1] = NativeError(code)
    uia.send_chord("ctrl+s")
    assert helper.python_sent == [4]


def test_locked_and_denied_become_desktop_errors_and_are_not_retried(helper):
    helper.fail[1] = NativeError("locked")
    with pytest.raises(DesktopError) as locked:
        uia.send_chord("enter")
    assert locked.value.retry == "safe" and "locked" in str(locked.value)
    helper.fail[2] = NativeError("denied")
    with pytest.raises(DesktopError, match="blocked"):
        uia.send_chord("enter")
    helper.fail[3] = NativeError("timeout")
    with pytest.raises(DesktopError):
        uia.send_chord("enter")
    helper.fail[4] = NativeError("lost", "the helper exited while the call waited")   # it may have sent it
    with pytest.raises(DesktopError):
        uia.send_chord("enter")
    assert helper.python_sent == []


def test_text_pieces_cut_where_text_batches_cut():
    text = "a😀" * 80 + "\r\n" + "b" * 301 + "é\n"
    pieces = uia.text_pieces(text)
    assert "".join(pieces) == text.replace("\r\n", "\n")
    assert [len(batch) for batch in uia.text_batches(text)] == [len(uia.text_batches(piece)[0]) for piece in pieces]
    assert uia.text_pieces("") == []
    assert uia.text_pieces("\r\n") == ["\n"]


def test_text_is_sent_piece_by_piece_with_the_guard_before_each(helper):
    text = "x" * 250                       # 500 events: three pieces of 200, 200, 100
    guards = []
    uia.send_text(text, guard=lambda: guards.append(len(helper.calls)))
    assert [c[1]["text"] for c in helper.calls] == ["x" * 100, "x" * 100, "x" * 50]
    assert guards == [0, 1, 2]
    assert all(c[1]["source"] == "agent" for c in helper.calls)


def test_text_falls_back_only_when_nothing_was_sent(helper):
    helper.fail[1] = NativeError("not_running")
    uia.send_text("hello")
    assert helper.python_sent == [10]
    helper.python_sent.clear()
    helper.calls.clear()
    helper.fail.clear()
    helper.fail[2] = NativeError("not_running")        # the second piece fails after the first went out
    with pytest.raises(DesktopError, match="halfway"):
        uia.send_text("x" * 250)
    assert helper.python_sent == []


def test_a_guard_that_trips_midway_stops_the_typing(helper):
    state = {"n": 0}

    def guard():
        state["n"] += 1
        if state["n"] == 2:
            raise DesktopError("front changed")
    with pytest.raises(DesktopError, match="front changed"):
        uia.send_text("x" * 250, guard=guard)
    assert len(helper.calls) == 1
