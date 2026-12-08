"""Customer replies in flight: the per-session turn locks, the reply being generated for a
session, the shared model-call slots, and the cut-off that stops a reply at once.

The runner never touches the database or the session service. A turn hands it what to run
(a callable that calls the actor with a cancel Event) and a deadline; whether the reply is
still worth saving is the caller's decision.

In-process only, which fits the single-process SQLite MVP."""

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from app.actor.actors import ActorError
from app.engine.errors import ActorUnavailable

MAX_ACTOR_CALLS = 8
"""Actor calls that may run at once across all sessions, counting ones a turn gave up on that
haven't stopped yet. A model that ignores cancellation can't pile up threads past this."""

ActorCall = Callable[[threading.Event], str]
"""Asks the actor for the reply. It gets the cancel Event the runner sets on cut-off or
deadline, and may raise ``ActorError``."""


class _TurnLock:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.users = 0


class InFlight:
    """One customer reply being generated, for one learner line. Hold and end trip this turn's
    token; a later turn gets its own, so a cut-off never leaks into it."""

    def __init__(self, session_id: str, learner_utt_id: str, start_seq: int) -> None:
        self.session_id = session_id
        self.learner_utt_id = learner_utt_id
        self.start_seq = start_seq
        """Last event seq when generation started. A hold or end after it voids the reply."""
        self.cancel = threading.Event()
        """Tells the actor to stop its provider request."""
        self.wake = threading.Event()
        """Wakes the waiting turn: the reply finished, or the turn was cut off."""
        self.cut_off = False
        self.text: str | None = None
        self.error: ActorError | None = None


class ReplyRunner:
    def __init__(self, max_actor_calls: int = MAX_ACTOR_CALLS) -> None:
        self._turn_locks: dict[str, _TurnLock] = {}
        self._turn_locks_guard = threading.Lock()
        self._inflight: dict[str, InFlight] = {}
        self._actor_slots = threading.BoundedSemaphore(max_actor_calls)

    @contextmanager
    def turn_lock(self, key: str) -> Iterator[None]:
        """One customer turn at a time per session. Hold and end don't take it: they change
        state at once, and a reply still being generated is checked against that state before
        it is saved, so it is dropped instead of landing after a hold or the end of the call.

        A session's entry lives only while a request holds or waits on it, so the registry
        stays as small as the number of turns in flight. In-process only, which fits the
        single-process SQLite MVP."""
        with self._turn_locks_guard:
            entry = self._turn_locks.get(key)
            if entry is None:
                entry = self._turn_locks[key] = _TurnLock()
            entry.users += 1
        try:
            with entry.lock:
                yield
        finally:
            with self._turn_locks_guard:
                entry.users -= 1
                if entry.users == 0:
                    del self._turn_locks[key]

    def begin(self, session_id: str, learner_utt_id: str, start_seq: int) -> InFlight:
        """Registers the reply about to be generated, so a cut-off can find it. Pair with
        ``finish``."""
        flight = InFlight(session_id, learner_utt_id, start_seq)
        with self._turn_locks_guard:
            self._inflight[session_id] = flight
        return flight

    def finish(self, flight: InFlight) -> None:
        """Forgets the reply, unless a newer one has already replaced it."""
        with self._turn_locks_guard:
            if self._inflight.get(flight.session_id) is flight:
                del self._inflight[flight.session_id]

    def pending(self, session_id: str) -> bool:
        """A customer reply is being generated for this session right now."""
        return session_id in self._inflight

    def idle(self) -> bool:
        """The runner holds nothing: no turn lock and no reply in flight."""
        with self._turn_locks_guard:
            return not self._turn_locks and not self._inflight

    def cut_off(self, session_id: str) -> None:
        """Hold or end: stop the turn in flight, if any, now."""
        with self._turn_locks_guard:
            flight = self._inflight.get(session_id)
        if flight is not None:
            flight.cut_off = True
            flight.cancel.set()
            flight.wake.set()

    def run(self, flight: InFlight, call: ActorCall, deadline_s: float) -> str | None:
        """The actor's reply; None if the turn was cut off by a hold or the end of the call,
        which returns at once rather than at the deadline. Past the deadline the actor is told
        to stop and the turn fails with ActorUnavailable.

        The call runs on its own thread and holds one of the shared actor slots until it
        really finishes, so calls a turn gave up on are counted, not forgotten."""
        if flight.cut_off:
            return None
        if not self._actor_slots.acquire(blocking=False):
            raise ActorUnavailable(
                "the customer model is still busy with earlier replies; try again shortly"
            )

        def run_call() -> None:
            try:
                flight.text = call(flight.cancel)
            except ActorError as exc:
                flight.error = exc
            except Exception as exc:  # an actor bug still has to end the turn cleanly
                flight.error = ActorError(f"the customer model failed: {exc}")
            finally:
                self._actor_slots.release()
                flight.wake.set()

        try:
            threading.Thread(target=run_call, name="customer-reply", daemon=True).start()
        except Exception as exc:
            self._actor_slots.release()
            raise ActorUnavailable(
                "the customer model couldn't be started; try again shortly"
            ) from exc
        answered = flight.wake.wait(deadline_s)
        if flight.cut_off:
            return None
        if not answered:
            flight.cancel.set()
            raise ActorUnavailable(f"the customer model didn't answer within {deadline_s:g}s")
        if flight.error is not None:
            raise ActorUnavailable(str(flight.error)) from flight.error
        return flight.text
