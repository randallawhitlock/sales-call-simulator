"""The reply runner on its own: no database, no session service, a fake actor call."""

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

from app.actor.actors import ActorError
from app.engine.errors import ActorUnavailable
from app.engine.replies import InFlight, ReplyRunner

SID = "sess-1"


class FakeActor:
    """An actor call that blocks until released, so tests can overlap work deterministically."""

    def __init__(self, text: str = "Hello there.", honors_cancel: bool = True) -> None:
        self.text = text
        self.honors_cancel = honors_cancel
        self.entered = threading.Event()
        self.release = threading.Event()
        self.cancel: threading.Event | None = None

    def __call__(self, cancel: threading.Event) -> str:
        self.cancel = cancel
        self.entered.set()
        give_up = time.monotonic() + 10
        while not self.release.wait(0.01):
            if (self.honors_cancel and cancel.is_set()) or time.monotonic() > give_up:
                break
        return self.text


def start(
    runner: ReplyRunner,
    call: Callable[[threading.Event], str],
    deadline_s: float = 5,
    session_id: str = SID,
) -> tuple[InFlight, threading.Thread, dict[str, Any]]:
    """Registers a reply and runs it on a thread; the result or error lands in the dict."""
    flight = runner.begin(session_id, "utt-1", 1)
    out: dict[str, Any] = {}

    def work() -> None:
        try:
            out["value"] = runner.run(flight, call, deadline_s)
        except Exception as exc:
            out["error"] = exc

    t = threading.Thread(target=work, daemon=True)
    t.start()
    return flight, t, out


def test_a_reply_returns_its_text() -> None:
    runner = ReplyRunner()
    fake = FakeActor("Fine, thanks.")
    fake.release.set()
    flight, t, out = start(runner, fake)
    t.join(5)
    assert out == {"value": "Fine, thanks."}
    assert flight.cut_off is False
    runner.finish(flight)
    assert runner.idle()


def test_a_cut_off_returns_none_at_once_and_stops_the_actor() -> None:
    runner = ReplyRunner()
    fake = FakeActor()
    flight, t, out = start(runner, fake, deadline_s=30)
    assert fake.entered.wait(5)
    runner.cut_off(SID)
    t.join(2)
    assert not t.is_alive(), "cut off, not left until the deadline"
    assert out == {"value": None}
    assert flight.cut_off is True
    assert fake.cancel is not None and fake.cancel.is_set()
    runner.finish(flight)
    assert runner.idle()
    fake.release.set()


def test_a_reply_cut_off_before_it_starts_never_calls_the_actor() -> None:
    runner = ReplyRunner()
    fake = FakeActor()
    flight = runner.begin(SID, "utt-1", 1)
    runner.cut_off(SID)
    assert runner.run(flight, fake, 5) is None
    assert not fake.entered.is_set()
    runner.finish(flight)
    assert runner.idle()


def test_cutting_off_a_session_with_nothing_pending_does_nothing() -> None:
    runner = ReplyRunner()
    runner.cut_off(SID)
    assert runner.idle()


def test_past_the_deadline_it_raises_and_tells_the_actor_to_stop() -> None:
    runner = ReplyRunner()
    fake = FakeActor(honors_cancel=False)
    flight = runner.begin(SID, "utt-1", 1)
    with pytest.raises(ActorUnavailable, match=r"didn't answer within 0\.1s"):
        runner.run(flight, fake, 0.1)
    assert fake.cancel is not None and fake.cancel.is_set()
    runner.finish(flight)
    assert runner.idle()
    fake.release.set()


def test_an_actor_error_becomes_actor_unavailable() -> None:
    runner = ReplyRunner()

    def failing(cancel: threading.Event) -> str:
        raise ActorError("model said no")

    flight = runner.begin(SID, "utt-1", 1)
    with pytest.raises(ActorUnavailable, match="model said no") as failed:
        runner.run(flight, failing, 5)
    assert isinstance(failed.value.__cause__, ActorError)
    runner.finish(flight)
    assert runner.idle()


def test_an_unexpected_exception_ends_the_reply_cleanly() -> None:
    runner = ReplyRunner()

    def broken(cancel: threading.Event) -> str:
        raise KeyError("oops")

    flight = runner.begin(SID, "utt-1", 1)
    with pytest.raises(ActorUnavailable, match="failed"):
        runner.run(flight, broken, 5)
    runner.finish(flight)
    assert runner.idle()


def test_pending_is_true_only_while_a_reply_runs() -> None:
    runner = ReplyRunner()
    assert runner.pending(SID) is False
    fake = FakeActor()
    flight, t, out = start(runner, fake)
    assert fake.entered.wait(5)
    assert runner.pending(SID) is True
    assert runner.pending("other") is False
    fake.release.set()
    t.join(5)
    runner.finish(flight)
    assert runner.pending(SID) is False


def test_finish_leaves_a_newer_reply_alone() -> None:
    runner = ReplyRunner()
    old = runner.begin(SID, "utt-1", 1)
    new = runner.begin(SID, "utt-2", 2)
    runner.finish(old)
    assert runner.pending(SID) is True
    runner.finish(new)
    assert runner.idle()


def test_the_turn_lock_serializes_a_session_and_is_released() -> None:
    runner = ReplyRunner()
    entered = threading.Event()
    release = threading.Event()

    def holder() -> None:
        with runner.turn_lock(SID):
            entered.set()
            release.wait(5)

    t1 = threading.Thread(target=holder, daemon=True)
    t1.start()
    assert entered.wait(5)
    assert not runner.idle()
    got = threading.Event()

    def waiter() -> None:
        with runner.turn_lock(SID):
            got.set()

    t2 = threading.Thread(target=waiter, daemon=True)
    t2.start()
    assert not got.wait(0.2), "the second turn waits for the first"
    with runner.turn_lock("other"):
        pass
    release.set()
    t1.join(5)
    t2.join(5)
    assert got.is_set()
    assert runner.idle()


def test_slots_cap_concurrent_model_calls_and_come_back() -> None:
    runner = ReplyRunner(max_actor_calls=2)
    fakes = [FakeActor(honors_cancel=False) for _ in range(2)]
    started = [start(runner, f, deadline_s=0.1, session_id=f"s{i}") for i, f in enumerate(fakes)]
    for f in fakes:
        assert f.entered.wait(5)
    # Both time out but their calls are still running, so both slots stay taken.
    for _, t, out in started:
        t.join(5)
        assert isinstance(out["error"], ActorUnavailable)
    extra = runner.begin("s9", "utt-1", 1)
    with pytest.raises(ActorUnavailable, match="still busy"):
        runner.run(extra, FakeActor(), 5)
    runner.finish(extra)
    for f in fakes:
        f.release.set()
    for flight, _, _ in started:
        runner.finish(flight)
    for _ in range(200):
        again = FakeActor("back")
        again.release.set()
        flight = runner.begin("s9", "utt-2", 1)
        try:
            assert runner.run(flight, again, 5) == "back"
            break
        except ActorUnavailable:
            time.sleep(0.01)
        finally:
            runner.finish(flight)
    else:
        pytest.fail("slots never came back")
    assert runner.idle()


def test_a_thread_that_cannot_start_gives_its_slot_back(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = ReplyRunner(max_actor_calls=1)

    class NoThreads:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def start(self) -> None:
            raise RuntimeError("can't start new thread")

    flight = runner.begin(SID, "utt-1", 1)
    with monkeypatch.context() as m:
        m.setattr("app.engine.replies.threading.Thread", NoThreads)
        with pytest.raises(ActorUnavailable, match="couldn't be started") as failed:
            runner.run(flight, FakeActor(), 5)
    assert isinstance(failed.value.__cause__, RuntimeError)
    fake = FakeActor("ok")
    fake.release.set()
    assert runner.run(flight, fake, 5) == "ok"
    runner.finish(flight)
    assert runner.idle()
