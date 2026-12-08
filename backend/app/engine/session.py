"""Session lifecycle and learner actions. Every action validates, then appends one event.

The API layer stays thin: it calls these methods and maps ``SessionError`` subclasses to HTTP
status codes.
"""

import random
import secrets
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from app.actor.actors import DEFAULT_TIMEOUT_S, Actor, ActorError, ScriptedActor, Turn
from app.actor.prompt import PROMPT_VERSION, CustomerPrompt, build_customer_prompt
from app.content.catalog import Catalog, DocumentKind
from app.content.loader import ContentBundle
from app.engine.events import (
    Channel,
    ClientUttId,
    Event,
    EventType,
    Speaker,
    Utterance,
    UtteranceIn,
)
from app.engine.records import (
    SECTION_MODELS,
    Application,
    ApplicationFields,
    ConsentIn,
    EvidenceIn,
    FollowupIn,
    PeclMarkIn,
    ScopeIn,
    SessionState,
    SubmitIn,
)
from app.engine.store import SessionRow, SessionStatus, Store

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


class SessionError(Exception):
    status_code = 400


class NotFound(SessionError):
    status_code = 404


class Conflict(SessionError):
    status_code = 409


class _NotActive(Conflict):
    """The call isn't active. A customer reply whose call ended after it was generated is
    dropped on this instead of failing the turn."""


class Locked(SessionError):
    """Answer key and findings stay locked until the call ends."""

    status_code = 403


class Invalid(SessionError):
    status_code = 422


class ActorUnavailable(SessionError):
    """The customer model didn't answer. The learner's line is saved; retry the same turn."""

    status_code = 502


MAX_LEARNER_TEXT = 4000
"""Characters in one learner line. The transcript goes to the customer model and the judge."""


class TurnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_utt_id: ClientUttId
    text: str = Field(min_length=1, max_length=MAX_LEARNER_TEXT)


class TurnOut(BaseModel):
    learner: Utterance
    customer: Utterance | None
    """None when the turn is not the latest learner line, so no stale reply is made."""


EVIDENCE_SOURCES = {EventType.LOOKUP, EventType.DOCUMENT_OPENED}


MAX_ACTOR_CALLS = 8
"""Actor calls that may run at once across all sessions, counting ones a turn gave up on that
haven't stopped yet. A model that ignores cancellation can't pile up threads past this."""


class _TurnLock:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.users = 0


class _InFlight:
    """One customer reply being generated, for one learner line. Hold and end trip this turn's
    token; a later turn gets its own, so a cut-off never leaks into it."""

    def __init__(self, learner_utt_id: str, start_seq: int) -> None:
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


class _Guard(Enum):
    """What a write needs from the session before it may append. ``SessionService._write``
    checks it first, before the writer sees any state."""

    START = "start"
    """A session not started yet."""
    END = "end"
    """An active call, on any content: ending the call stays possible after a restart onto
    content the session wasn't pinned to."""
    CONTENT = "content"
    """An active call on the content it was pinned to. Lookups, records, holds, applications
    and the customer's prompt all read or record content."""
    UTTERANCE = "utterance"
    """An active call; pinned content is deliberately not checked. A delivered line is a fact
    of the call, and the voice worker would lose lines after a server restart onto new content
    (docs/adr/0001-utterances-ignore-pinned-content.md)."""


@dataclass(frozen=True)
class NewEvent:
    """An event a write rule decided to append."""

    type: EventType
    payload: dict[str, JsonValue]


class _Write:
    """One write in progress, from ``SessionService._write``. The session row and the folded
    state are read once inside the write's transaction; appends go through here so the state
    already includes them, without replaying the log."""

    def __init__(self, service: "SessionService", row: SessionRow) -> None:
        self._service = service
        self.row = row
        self._state: SessionState | None = None
        self._now: datetime | None = None

    @property
    def session_id(self) -> str:
        return self.row.session_id

    @property
    def state(self) -> SessionState:
        """Folded on first use, then kept current by each append."""
        if self._state is None:
            self._state = SessionState.fold(self._service.store.events(self.session_id))
        return self._state

    def utterances(self) -> list[Utterance]:
        return self._service.store.utterances(self.session_id)

    def now(self) -> datetime:
        """The write's time: the clock is read once, inside the transaction, when the write
        first needs it."""
        if self._now is None:
            self._now = self._service.clock()
        return self._now

    def t_ms(self) -> int:
        started = self.row.started_at
        if started is None:
            return 0
        return max(0, int((self.now() - started).total_seconds() * 1000))

    def append(self, type: EventType, payload: dict[str, JsonValue] | None = None) -> Event:
        event = self._service.store.append_event(
            self.session_id, type, at=self.now(), t_ms=self.t_ms(), payload=payload
        )
        if self._state is not None:
            self._state.apply(event)
        return event

    def add_utterance(self, body: UtteranceIn) -> Utterance:
        """Idempotent per ``client_utt_id``. Reusing an id for a different line is refused,
        so a client bug can't silently get back someone else's turn. The utterance event
        changes no ``SessionState``, so the state needs no update."""
        now, t_ms = self.now(), self.t_ms()
        utt, new = self._service.store.append_utterance(
            self.session_id,
            client_utt_id=body.client_utt_id,
            at=now,
            build=lambda utt_id: Utterance.from_input(
                body, utt_id=utt_id, session_id=self.session_id, t_ms=t_ms
            ),
        )
        if not new and (utt.speaker, utt.channel, utt.text) != (
            body.speaker,
            body.channel,
            body.text,
        ):
            raise Conflict(
                f"client_utt_id {body.client_utt_id} was already used for a different line"
            )
        return utt


class SessionService:
    def __init__(
        self,
        store: Store,
        content: ContentBundle,
        clock: Clock = utc_now,
        actor: Actor | None = None,
        actor_deadline_s: float = DEFAULT_TIMEOUT_S,
        max_actor_calls: int = MAX_ACTOR_CALLS,
        voice_actor: str | None = None,
    ) -> None:
        self.store = store
        self.content = content
        self.clock = clock
        self.actor: Actor = actor or ScriptedActor()
        self.voice_actor = voice_actor
        """The live model voice calls run on, e.g. ``gemini-live:<model>``; None when voice is
        off. Voice sessions pin it the way text sessions pin ``actor.name``."""
        self.actor_deadline_s = actor_deadline_s
        self._turn_locks: dict[str, _TurnLock] = {}
        self._turn_locks_guard = threading.Lock()
        self._inflight: dict[str, _InFlight] = {}
        self._actor_slots = threading.BoundedSemaphore(max_actor_calls)

    @contextmanager
    def turn_lock(self, session_id: str) -> Iterator[None]:
        """One customer turn at a time per session. Hold and end don't take it: they change
        state at once, and a reply still being generated is checked against that state before
        it is saved, so it is dropped instead of landing after a hold or the end of the call.

        A session's entry lives only while a request holds or waits on it, so the registry
        stays as small as the number of turns in flight. In-process only, which fits the
        single-process SQLite MVP."""
        with self._turn_locks_guard:
            entry = self._turn_locks.get(session_id)
            if entry is None:
                entry = self._turn_locks[session_id] = _TurnLock()
            entry.users += 1
        try:
            with entry.lock:
                yield
        finally:
            with self._turn_locks_guard:
                entry.users -= 1
                if entry.users == 0:
                    del self._turn_locks[session_id]

    # Lifecycle

    def create(
        self,
        scenario_id: str,
        seed: int | None = None,
        *,
        retry_of: str | None = None,
        focus: tuple[str, ...] = (),
        channel: Channel = Channel.TEXT,
    ) -> SessionRow:
        scenario = self.content.scenarios.get(scenario_id)
        if scenario is None:
            raise NotFound(f"unknown scenario {scenario_id}")
        if channel is Channel.VOICE and self.voice_actor is None:
            raise Conflict("voice calls are off on this server (set SIM_LIVE_MODEL)")
        seed = secrets.randbelow(2**31) if seed is None else seed
        rolls = random.Random(seed)
        row = SessionRow(
            session_id=f"s-{secrets.token_hex(8)}",
            scenario_id=scenario.scenario_id,
            scenario_version=scenario.version,
            catalog_version=self.content.catalog.catalog_version,
            ruleset_version=self.content.ruleset.ruleset_version,
            rubric_id=self.content.rubric.rubric_id,
            rubric_version=self.content.rubric.version,
            frame_id=self.content.frame.frame_id,
            prompt_version=PROMPT_VERSION,
            actor=self.voice_actor if channel is Channel.VOICE else self.actor.name,
            seed=seed,
            mood=rolls.choice(scenario.persona.moods),
            voice=rolls.choice(scenario.persona.voices),
            channel=channel,
            status=SessionStatus.CREATED,
            created_at=self.clock(),
            retry_of=retry_of,
            focus=focus,
        )
        self.store.put_session(row)
        return row

    def get(self, session_id: str) -> SessionRow:
        row = self.store.get_session(session_id)
        if row is None:
            raise NotFound(f"unknown session {session_id}")
        return row

    def start(self, session_id: str) -> SessionRow:
        """The status check, the status change and the start event commit together, so two
        starts can't both win and a crash can't leave an active call with no start event."""
        with self._write(session_id, _Guard.START) as w:
            now = w.now()
            row = w.row.model_copy(update={"status": SessionStatus.ACTIVE, "started_at": now})
            self.store.put_session(row)
            w.append(EventType.CALL_STARTED)
            return row

    def end(self, session_id: str, reason: str = "learner_ended") -> SessionRow:
        """Takes effect at once, even while the customer model is still answering: the turn
        waiting on it is cut off and returns. The event and the status change commit together,
        so a reply being checked never sees a half-ended call."""
        with self._write(session_id, _Guard.END) as w:
            w.append(EventType.CALL_ENDED, {"reason": reason})
            row = w.row.model_copy(update={"status": SessionStatus.ENDED, "ended_at": w.now()})
            self.store.put_session(row)
            self._cut_off(session_id)
            return row

    def require_active(self, session_id: str) -> SessionRow:
        row = self.get(session_id)
        _check_active(row)
        return row

    def require_ended(self, session_id: str) -> SessionRow:
        row = self.get(session_id)
        if row.status is not SessionStatus.ENDED:
            raise Locked("available after the call ends")
        return row

    def pinned_content(self, row: SessionRow) -> ContentBundle:
        """The content bundle the session was pinned to at creation. Grading against any other
        version would judge the call on facts the learner never saw while reporting the
        session's versions, so a mismatch refuses instead."""
        c = self.content
        scenario = c.scenarios.get(row.scenario_id)
        pinned = {
            "scenario": f"{row.scenario_id} v{row.scenario_version}",
            "catalog": row.catalog_version,
            "ruleset": row.ruleset_version,
            "rubric": f"{row.rubric_id} v{row.rubric_version}",
            "frame": row.frame_id,
        }
        loaded = {
            "scenario": f"{row.scenario_id} v{scenario.version}" if scenario else "missing",
            "catalog": c.catalog.catalog_version,
            "ruleset": c.ruleset.ruleset_version,
            "rubric": f"{c.rubric.rubric_id} v{c.rubric.version}",
            "frame": c.frame.frame_id,
        }
        diff = [f"{k} {pinned[k]} (loaded: {loaded[k]})" for k in pinned if pinned[k] != loaded[k]]
        if diff:
            raise Conflict(
                "this session was pinned to content that is not loaded: " + "; ".join(diff)
            )
        return c

    @contextmanager
    def _write(self, session_id: str, guard: _Guard) -> Iterator[_Write]:
        """The one write step. Every write opens its transaction here; the session row is
        read and ``guard`` checked before the writer runs, then the writer reads the folded
        state, validates against it and appends, all in that transaction. Checked inside it,
        so an end can't commit between the check and the append and leave activity after
        CALL_ENDED."""
        with self.store.transaction():
            row = self.get(session_id)
            if guard is _Guard.START:
                if row.status is not SessionStatus.CREATED:
                    raise Conflict(f"session is {row.status.value}")
            else:
                _check_active(row)
            if guard is _Guard.CONTENT:
                # Nothing is logged against content the session wasn't pinned to. Utterances
                # are exempt (see _Guard.UTTERANCE) and ending the call stays possible.
                self.pinned_content(row)
            yield _Write(self, row)

    # Log

    def log(
        self,
        session_id: str,
        type: EventType,
        payload: dict[str, JsonValue] | None = None,
    ) -> Event:
        with self._write(session_id, _Guard.CONTENT) as w:
            return w.append(type, payload)

    def events(self, session_id: str) -> list[Event]:
        self.get(session_id)
        return self.store.events(session_id)

    def state(self, session_id: str) -> SessionState:
        return SessionState.fold(self.events(session_id))

    def on_hold(self, session_id: str) -> bool:
        """Same answer as ``state(...).on_hold``, from the last hold event alone. The session
        view is polled, so it must not fold the whole log."""
        last = self.store.last_event_type(
            session_id, (EventType.HOLD_STARTED, EventType.HOLD_ENDED)
        )
        return last is EventType.HOLD_STARTED

    def turn_pending(self, session_id: str) -> bool:
        """A customer reply is being generated for this session right now. A call screen that
        reloads mid-turn uses it to wait for the reply instead of offering a new line."""
        return session_id in self._inflight

    # Utterances

    def add_learner_text(self, session_id: str, body: UtteranceIn) -> Utterance:
        """The learner's own turn. Customer turns come from the actor, never from the
        learner's browser. Idempotent per ``client_utt_id``."""
        if body.speaker is not Speaker.LEARNER or body.channel is not Channel.TEXT:
            raise Invalid("learners post their own text turns only")
        if len(body.text) > MAX_LEARNER_TEXT:
            raise Invalid(f"a line can be at most {MAX_LEARNER_TEXT} characters")
        with self._write(session_id, _Guard.UTTERANCE) as w:
            _require_text(w.row)
            return w.add_utterance(body)

    def add_voice_utterance(self, session_id: str, body: UtteranceIn) -> Utterance:
        """A line the voice worker heard or played. Only voice sessions take them, and only
        while the call is live; ``client_utt_id`` keeps a resent line from landing twice."""
        if body.channel is not Channel.VOICE:
            raise Invalid("the voice worker posts voice turns only")
        with self._write(session_id, _Guard.UTTERANCE) as w:
            if w.row.channel is not Channel.VOICE:
                raise Conflict("this is a typed call; it has no voice line")
            return w.add_utterance(body)

    def take_turn(self, session_id: str, body: TurnIn) -> TurnOut:
        """The learner says a line and the customer answers. Retrying with the same
        ``client_utt_id`` returns the same pair; if the customer model failed last time, it is
        asked again.

        Turns are serialized per session. The checks that the call is live and the learner's
        line commit in one transaction, so a hold or end can't slip between them. While the
        model works, a hold or end cuts the turn off at once. Before a reply is saved it is
        checked again, and dropped if a newer learner line arrived or a hold or end happened
        at any point after generation started, even one already resumed."""
        _require_text(self.get(session_id))
        with self.turn_lock(session_id):
            flight: _InFlight | None = None
            try:
                with self._write(session_id, _Guard.CONTENT) as w:
                    if w.state.on_hold:
                        raise Conflict("the customer is on hold and can't hear you")
                    prompt = self.customer_prompt(w.row)
                    row = w.row
                    learner = w.add_utterance(
                        UtteranceIn(
                            client_utt_id=body.client_utt_id,
                            speaker=Speaker.LEARNER,
                            channel=Channel.TEXT,
                            text=body.text,
                        )
                    )
                    reply_key = f"reply-{learner.utt_id}"
                    existing = self.store.utterance_by_client_id(session_id, reply_key)
                    if existing is not None:
                        return TurnOut(learner=learner, customer=existing)
                    if not self._still_current(w, learner):
                        return TurnOut(learner=learner, customer=None)
                    transcript = self.store.utterances(session_id)
                    flight = _InFlight(learner.utt_id, self.events(session_id)[-1].seq)
                    with self._turn_locks_guard:
                        self._inflight[session_id] = flight
                history = [Turn(u.speaker, u.heard_text) for u in transcript if u.delivered]
                text = self._await_reply(flight, prompt, history, row.seed)
                if text is None:
                    return TurnOut(learner=learner, customer=None)
                try:
                    # The reply is an utterance: saved on the content it was generated from.
                    with self._write(session_id, _Guard.UTTERANCE) as w:
                        if flight.cut_off or not self._still_current(
                            w, learner, since=flight.start_seq
                        ):
                            return TurnOut(learner=learner, customer=None)
                        customer = w.add_utterance(
                            UtteranceIn(
                                client_utt_id=reply_key,
                                speaker=Speaker.CUSTOMER,
                                channel=Channel.TEXT,
                                text=text,
                            )
                        )
                except _NotActive:
                    # The call ended after the reply came back: dropped, like a cut-off.
                    return TurnOut(learner=learner, customer=None)
                return TurnOut(learner=learner, customer=customer)
            finally:
                if flight is not None:
                    with self._turn_locks_guard:
                        if self._inflight.get(session_id) is flight:
                            del self._inflight[session_id]

    def _await_reply(
        self, flight: _InFlight, prompt: CustomerPrompt, history: list[Turn], seed: int
    ) -> str | None:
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

        def call() -> None:
            try:
                flight.text = self.actor.reply(prompt, history, seed, flight.cancel)
            except ActorError as exc:
                flight.error = exc
            except Exception as exc:  # an actor bug still has to end the turn cleanly
                flight.error = ActorError(f"{self.actor.name} failed: {exc}")
            finally:
                self._actor_slots.release()
                flight.wake.set()

        try:
            threading.Thread(target=call, name="customer-reply", daemon=True).start()
        except Exception as exc:
            self._actor_slots.release()
            raise ActorUnavailable(
                "the customer model couldn't be started; try again shortly"
            ) from exc
        answered = flight.wake.wait(self.actor_deadline_s)
        if flight.cut_off:
            return None
        if not answered:
            flight.cancel.set()
            raise ActorUnavailable(
                f"the customer model didn't answer within {self.actor_deadline_s:g}s"
            )
        if flight.error is not None:
            raise ActorUnavailable(str(flight.error)) from flight.error
        return flight.text

    def _cut_off(self, session_id: str) -> None:
        """Hold or end: stop the turn in flight, if any, now."""
        with self._turn_locks_guard:
            flight = self._inflight.get(session_id)
        if flight is not None:
            flight.cut_off = True
            flight.cancel.set()
            flight.wake.set()

    def _still_current(self, w: _Write, learner: Utterance, since: int | None = None) -> bool:
        """Whether a reply to ``learner`` may still be said: the call is active, the customer
        is not on hold, no learner line came after this one, and (given ``since``) no hold or
        end happened after that event."""
        session_id = w.session_id
        row, state = w.row, w.state
        if row.status is not SessionStatus.ACTIVE or state.call_ended_seq or state.on_hold:
            return False
        if since is not None and any(
            e.seq > since and e.type in (EventType.HOLD_STARTED, EventType.CALL_ENDED)
            for e in self.events(session_id)
        ):
            return False
        latest = next(
            (
                u
                for u in reversed(self.store.utterances(session_id))
                if u.speaker is Speaker.LEARNER
            ),
            None,
        )
        return latest is not None and latest.utt_id == learner.utt_id

    def customer_prompt(self, row: SessionRow) -> CustomerPrompt:
        """The prompt the session's customer plays from. Refuses if the server's prompt
        template or model differs from what the session pinned, or if the loaded content
        is not the version the session was created on: a restart onto a new content version
        must not change the customer's facts mid-call. The call frame carries no version, so an
        edit to it under the same ``frame_id`` is not caught."""
        pinned = (row.prompt_version, row.actor)
        model = self.voice_actor if row.channel is Channel.VOICE else self.actor.name
        running = (PROMPT_VERSION, model)
        if pinned != running:
            raise Conflict(
                f"this session's customer is {row.actor} on {row.prompt_version}; the server "
                f"runs {model or 'no voice model'} on {PROMPT_VERSION}"
            )
        content = self.pinned_content(row)
        return build_customer_prompt(content.scenario(row.scenario_id), content.frame, row.mood)

    def review_prompt(self, row: SessionRow, content: ContentBundle) -> CustomerPrompt:
        """The prompt an ended call's customer played from, for QA. Refuses if the server's
        prompt template is not the one the session pinned: the rebuilt prompt would not be
        what the customer was given. The actor may have changed since; review doesn't run it."""
        if row.prompt_version != PROMPT_VERSION:
            raise Conflict(
                f"this session's customer played from prompt {row.prompt_version}; the server "
                f"runs {PROMPT_VERSION}"
            )
        return build_customer_prompt(content.scenario(row.scenario_id), content.frame, row.mood)

    def transcript(self, session_id: str) -> list[Utterance]:
        self.get(session_id)
        return self.store.utterances(session_id)

    # Records

    def save_section(self, session_id: str, section: str, data: dict[str, Any]) -> Event:
        model = SECTION_MODELS.get(section)
        if model is None:
            raise NotFound(f"unknown record section {section}")
        try:
            parsed = model.model_validate(data)
        except ValidationError as exc:
            raise Invalid(str(exc)) from exc
        self._check_refs(session_id, parsed)
        return self.log(
            session_id,
            EventType.RECORD_SAVED,
            {"section": section, "data": parsed.model_dump(mode="json")},
        )

    def record_scope(self, session_id: str, body: ScopeIn) -> Event:
        self._check_refs(session_id, body)
        return self.log(session_id, EventType.SCOPE_RECORDED, body.model_dump(mode="json"))

    def pin_evidence(self, session_id: str, body: EvidenceIn) -> Event:
        source = self._event(session_id, body.source_seq)
        if source.type not in EVIDENCE_SOURCES:
            raise Invalid("evidence must come from a lookup or an opened document")
        return self.log(
            session_id,
            EventType.EVIDENCE_PINNED,
            {"source_seq": source.seq, "source": source.payload, "note": body.note},
        )

    def create_followup(self, session_id: str, body: FollowupIn) -> Event:
        return self.log(session_id, EventType.FOLLOWUP_CREATED, body.model_dump(mode="json"))

    def hold(self, session_id: str, on: bool) -> Event:
        """Takes effect at once. Putting the customer on hold cuts off a reply in flight."""
        with self._write(session_id, _Guard.CONTENT) as w:
            if w.state.on_hold == on:
                raise Conflict("already on hold" if on else "not on hold")
            event = w.append(EventType.HOLD_STARTED if on else EventType.HOLD_ENDED)
            if on:
                self._cut_off(session_id)
            return event

    # Applications

    def create_application(self, session_id: str, fields: ApplicationFields) -> Application:
        with self._write(session_id, _Guard.CONTENT) as w:
            new = create_application_event(w.state, self.content.catalog, fields)
            w.append(new.type, new.payload)
            return _application(w.state, str(new.payload["application_id"]))

    def update_application(
        self, session_id: str, app_id: str, fields: ApplicationFields
    ) -> Application:
        return self._application_write(
            session_id,
            app_id,
            lambda w: update_application_event(w.state, self.content.catalog, app_id, fields),
        )

    def mark_pecl(self, session_id: str, app_id: str, body: PeclMarkIn) -> Application:
        return self._application_write(
            session_id,
            app_id,
            lambda w: pecl_mark_event(w.state, self.content.catalog, app_id, body),
        )

    def mark_consent(self, session_id: str, app_id: str, body: ConsentIn) -> Application:
        return self._application_write(
            session_id, app_id, lambda w: consent_event(w.state, app_id, body, w.utterances())
        )

    def submit_application(self, session_id: str, app_id: str, body: SubmitIn) -> Application:
        """Idempotent: a retried submit with the same key returns the submitted application
        without a second event, even once the call has ended: the client retries when the
        response was lost, and the submit it retries already went through."""
        with self.store.transaction():
            app = self.application(session_id, app_id)
            if app.status == "submitted" and app.idempotency_key == body.idempotency_key:
                return app
            return self._application_write(
                session_id, app_id, lambda w: submit_event(w.state, app_id, body)
            )

    def withdraw_application(self, session_id: str, app_id: str) -> Application:
        return self._application_write(
            session_id, app_id, lambda w: withdraw_event(w.state, app_id)
        )

    def _application_write(
        self, session_id: str, app_id: str, rule: Callable[[_Write], NewEvent | None]
    ) -> Application:
        """A write to an existing application: the rule decides on the state read by the
        write step, and the application comes back from the state after the append."""
        with self._write(session_id, _Guard.CONTENT) as w:
            new = rule(w)
            if new is not None:
                w.append(new.type, new.payload)
            return _application(w.state, app_id)

    def application(self, session_id: str, app_id: str) -> Application:
        return _application(self.state(session_id), app_id)

    def application_warnings(self, app: Application) -> list[str]:
        """Workflow prompts, kept apart from grading: fixing one doesn't erase that it
        happened, and ignoring one doesn't block submission."""
        catalog = self.content.catalog
        plan = catalog.plan(app.fields.plan_id)
        warnings: list[str] = []
        if plan.pcp_required and app.fields.pcp_practice_id is None:
            warnings.append(f"{plan.name} requires a primary care doctor.")
        if app.fields.pcp_practice_id is not None:
            on = self.content.frame.coverage_effective
            if catalog.participation_on(app.fields.pcp_practice_id, plan.plan_id, on) is None:
                warnings.append("The chosen primary care doctor is not in this plan's network.")
            if not plan.pcp_required:
                warnings.append(
                    f"{plan.name} does not require a primary care doctor. Collecting one is "
                    "organization policy, not a plan rule."
                )
        if app.fields.effective_date != self.content.frame.coverage_effective:
            warnings.append(
                f"Annual Election Period changes take effect "
                f"{self.content.frame.coverage_effective.isoformat()}."
            )
        return warnings

    # Validation helpers

    def _event(self, session_id: str, seq: int) -> Event:
        for e in self.store.events(session_id):
            if e.seq == seq:
                return e
        raise Invalid(f"no event {seq} in this call")

    def _check_refs(self, session_id: str, model: BaseModel) -> None:
        """Catalog ids and utterance ids in learner input must exist."""
        catalog = self.content.catalog
        lookups: dict[str, Callable[[str], object]] = {
            "practice_id": catalog.practice,
            "drug_id": catalog.drug,
            "pharmacy_id": catalog.pharmacy,
            "plan_id": catalog.plan,
            "current_plan_id": catalog.plan,
        }
        utt_ids: set[str] | None = None
        for key, value in _walk(model.model_dump()):
            if value is None:
                continue
            if key in lookups:
                try:
                    lookups[key](str(value))
                except KeyError as exc:
                    raise Invalid(str(exc)) from exc
            elif key == "source_utt_id":
                if utt_ids is None:
                    utt_ids = {u.utt_id for u in self.store.utterances(session_id)}
                if value not in utt_ids:
                    raise Invalid(f"no utterance {value} in this call")


def _check_active(row: SessionRow) -> None:
    if row.status is not SessionStatus.ACTIVE:
        raise _NotActive(f"the call is not active (session is {row.status.value})")


def _require_text(row: SessionRow) -> None:
    if row.channel is Channel.VOICE:
        raise Conflict("this is a voice call; talk to the customer instead of typing")


# Application rules. Each decides one write from the session state as the write step read it:
# the event to append, or a SessionError. They read nothing else, so they are tested on a
# built state without a store.


def create_application_event(
    state: SessionState, catalog: Catalog, fields: ApplicationFields
) -> NewEvent:
    _check_application(catalog, fields)
    app_id = f"app-{len(state.applications) + 1}"
    return NewEvent(
        EventType.APPLICATION_CREATED,
        {"application_id": app_id, "fields": fields.model_dump(mode="json")},
    )


def update_application_event(
    state: SessionState, catalog: Catalog, app_id: str, fields: ApplicationFields
) -> NewEvent:
    app = _draft(state, app_id)
    if fields != app.fields and (app.pecl_marks or app.consent_seq is not None):
        # The checklist and the customer's yes were for the application as it stood.
        raise Conflict("start a new application to change it after checklist review")
    _check_application(catalog, fields)
    return NewEvent(
        EventType.APPLICATION_UPDATED,
        {"application_id": app_id, "fields": fields.model_dump(mode="json")},
    )


def pecl_mark_event(
    state: SessionState, catalog: Catalog, app_id: str, body: PeclMarkIn
) -> NewEvent:
    app = _draft(state, app_id)
    pecl = catalog.plan_document(app.fields.plan_id, DocumentKind.PRE_ENROLLMENT_CHECKLIST)
    if body.item_index >= len(pecl.checklist_items):
        raise Invalid(f"the checklist has {len(pecl.checklist_items)} items")
    return NewEvent(
        EventType.PECL_ITEM_MARKED,
        {
            "application_id": app_id,
            "document_id": pecl.document_id,
            "item_index": body.item_index,
        },
    )


def consent_event(
    state: SessionState, app_id: str, body: ConsentIn, utterances: list[Utterance]
) -> NewEvent:
    _draft(state, app_id)
    utt = next((u for u in utterances if u.utt_id == body.utt_id), None)
    if utt is None:
        raise Invalid(f"no utterance {body.utt_id} in this call")
    # The mark is the learner's annotation. Whether the line really is a clear, timely yes
    # is graded by consent_before_submit; here it only has to be the customer's own heard
    # words.
    if utt.speaker is not Speaker.CUSTOMER:
        raise Invalid(f"{body.utt_id} is not the customer's; consent must cite the customer")
    if not utt.delivered:
        raise Invalid(f"{body.utt_id} was cut off before the customer said anything")
    return NewEvent(EventType.CONSENT_MARKED, {"application_id": app_id, "utt_id": body.utt_id})


def submit_event(state: SessionState, app_id: str, body: SubmitIn) -> NewEvent | None:
    """None for a retry with the same key: the application is already submitted."""
    app = _application(state, app_id)
    if app.status == "submitted":
        if app.idempotency_key == body.idempotency_key:
            return None
        raise Conflict("application already submitted")
    if app.status != "draft":
        raise Conflict(f"application is {app.status}")
    return NewEvent(
        EventType.APPLICATION_SUBMITTED,
        {
            "application_id": app_id,
            "idempotency_key": body.idempotency_key,
            "fields": app.fields.model_dump(mode="json"),
        },
    )


def withdraw_event(state: SessionState, app_id: str) -> NewEvent:
    app = _application(state, app_id)
    if app.status == "withdrawn":
        raise Conflict("application already withdrawn")
    return NewEvent(EventType.APPLICATION_WITHDRAWN, {"application_id": app_id})


def _application(state: SessionState, app_id: str) -> Application:
    app = state.applications.get(app_id)
    if app is None:
        raise NotFound(f"unknown application {app_id}")
    return app


def _draft(state: SessionState, app_id: str) -> Application:
    app = _application(state, app_id)
    if app.status != "draft":
        raise Conflict(f"application is {app.status}")
    return app


def _check_application(catalog: Catalog, fields: ApplicationFields) -> None:
    try:
        catalog.plan(fields.plan_id)
        if fields.pcp_practice_id is not None:
            catalog.practice(fields.pcp_practice_id)
    except KeyError as exc:
        raise Invalid(str(exc)) from exc


def _walk(data: object, key: str = "") -> list[tuple[str, object]]:
    if isinstance(data, dict):
        return [pair for k, v in data.items() for pair in _walk(v, str(k))]
    if isinstance(data, list | tuple):
        return [pair for v in data for pair in _walk(v, key)]
    return [(key, data)]
