# Deepening plan

Decisions from the December 2026 architecture review, grilled one candidate at a time. Every
question was put with a recommended answer and accepted as recommended. Vocabulary: domain terms
from [GLOSSARY.md](../GLOSSARY.md); architecture terms (module, interface, depth, seam, adapter,
leverage, locality) as in the codebase-design guide. Decisions that a future review shouldn't
reopen are in [docs/adr](adr/).

Nothing here has been built yet.

## Cross-cutting

**X1. Order of work.** Backend: 1 → 6 → 3 → 2. Frontend: 5 → 4 → 8. Number 7 waits for the M4
acceptance runs. The two tracks don't touch the same files and can run side by side.
✅ Accepted.

**X2. HTTP contract.** Every backend candidate keeps the learner API's routes, request bodies
and response shapes as they are, so frontend and backend refactors don't block each other.
✅ Accepted.

**X3. Replace, don't layer.** Each candidate lands as its own PR. Tests move to the new
interface, and tests that only existed to reach past the old interface are deleted in the same PR.
✅ Accepted.

**X4. One glossary.** A single root `GLOSSARY.md`, one context.
✅ Accepted. Written.

---

## 1. One write step inside the Session module

**1.1 Scope.** Every write goes through the step: `start`, `end`, `log`, `hold`, the six
application writes, `add_learner_text`, `add_voice_utterance`, and both halves of a turn. The
guard depends on the kind of write: `start` needs a session that hasn't started, everything else
needs an active call.
✅ Accepted.

**1.2 Pinned content and utterances.** The review said voice lines "skip" the pinned-content
guard as if that were a bug. It isn't: applying the guard would make the voice worker lose lines
mid-call after a server restart onto new content. Utterance writes stay exempt, but on purpose:
the step names the exemption and a test pins it.
✅ Accepted. Recorded as [ADR 0001](adr/0001-utterances-ignore-pinned-content.md).

**1.3 Rule shape.** Application, PECL, consent, submit and withdraw become plain functions:
state, catalog and input in; the event to append or a `SessionError` out. Consent is the one rule
that also needs the transcript, so the step hands it the utterances. The step supplies the clock.
✅ Accepted.

**1.4 Fold once.** Today an application write folds the log two or three times (once to
validate, again to return the result). `SessionState` gets an apply-one-event step, so the write
step folds once and returns the state after the write without replaying.
✅ Accepted.

**1.5 Where it lives.** A private method of `SessionService`: an internal seam, not a new module.
`add_utterance` becomes private too.
✅ Accepted.

**1.6 Test harness.** The harness stops calling `add_utterance`. Text goldens get customer lines
through a real turn with `ScriptedActor`; anything that needs `heard=` semantics runs as a voice
session through `add_voice_utterance`. No test posts a voice-channel line into a text session.
✅ Accepted.

**1.7 Tests.** A new `test_session_writes.py` covers the guard for each kind of write through
public methods. The application rules get direct tests on a built `SessionState`. The parametrized
"an end can't slip inside a write" race test keeps its cases but now exercises the one step.
✅ Accepted.

## 6. Pull the reply runner out of the Session module

**6.1 Module.** `engine/replies.py` holds a reply runner. It owns the per-session turn locks, the
in-flight registry, the actor slots and cancel/wake. Its interface: run a reply for a turn under a
deadline, cut a session off, say whether a session has a reply pending, and say whether it holds
anything at all. `SessionService` keeps only "is this reply still current, save it or drop it".
✅ Accepted.

**6.2 Lock ownership.** The runner's lock is for turns only. The debrief stops borrowing it with a
`#grade` key; grading gets a lock of its own (see 3.6).
✅ Accepted.

**6.3 Process-local.** The runner stays in-process. `turn_pending` is read from it and the voice
worker never takes turns, so this keeps the existing rule that the API runs as one process. That
rule goes in the README's run section.
✅ Accepted.

**6.4 Threads.** Unchanged: a daemon thread per reply, at most eight model calls at once.
✅ Accepted.

**6.5 Tests.** Concurrency tests drive the runner with a blocking fake actor and no database, and
assert on `pending()` and "holds nothing" instead of `_inflight` and `_turn_locks`. Tests that
swap `store._conn` for a failing commit stay: they test `Store.transaction`, which is
deliberately left alone.
✅ Accepted.

## 3. One Ended Call view for grading

**3.1 Module.** An ended call module, built from a session id once the call has ended. It
holds the pinned content, the event log, the utterances in spoken order, the folded state, and
the check results computed once. Findings, actor QA, the judge prompt and the debrief all read
from it.
✅ Accepted. "Ended call" added to the glossary.

**3.2 Spoken order everywhere after the call.** The facts confirmed the review's concern: the
judge prompt gets utterances in arrival order (rowid), while the checks re-sort voice lines into
spoken order. After this change the judge, the checks and the debrief all use the ended call's
spoken order. During the call the live transcript endpoint is unchanged. The judge eval set gets
rerun with this PR, because judge input order changes for voice calls.
✅ Accepted. "Spoken order" added to the glossary.

**3.3 No cache.** Built per request and never stored. The log can't change after call end, so
there's nothing to invalidate, but a cache would buy nothing at today's call sizes.
✅ Accepted.

**3.4 One `Facts`.** `grade_call` takes the ended call instead of building its own `Facts`, so a
grade runs the checks once instead of twice.
✅ Accepted.

**3.5 `record_at` stays.** Re-folding to a sequence number is O(events) per call, and calls are
small. Not worth precomputing now.
✅ Accepted.

**3.6 Grading's own lock.** The debrief gets its own per-session lock for "check the judge runs
left, call the judge, save the grade". It stops reaching into `self.sessions.store`, and the store
calls for grades and judge-run counts go through its own small interface.
✅ Accepted.

**3.7 Tests.** `test_debrief.py` builds ended calls from stored log fixtures instead of driving
whole calls over HTTP, wherever the case is about grading rather than the call. "Same log, same
debrief" becomes one test at the ended call's interface.
✅ Accepted.

## 2. Research lookups as typed, logged records

**2.1 Typed records, same JSON.** Each search and lookup kind gets a pydantic record (a union
keyed on `kind`). The records serialize to exactly today's payload keys, so stored sessions
re-grade unchanged and nothing needs a migration. There's no event schema version today, which
is why the shape is frozen.
✅ Accepted. Recorded as [ADR 0002](adr/0002-research-payload-shape-is-frozen.md).

**2.2 One query.** A lookups view built from the event log answers "what did the learner verify
about plan P and subject S, for year Y, before seq N". Compare rows count exactly like single
lookups. `drug_lookups`, `pharmacy_lookups`, `provider_verified_at_location`, `claim_backed` and
`evidence_context_matches` all ask it, and the `_CLAIM_SUBJECT`, `_CLAIM_RESULT` and
`_COMPARE_ROWS` maps move inside it.
✅ Accepted.

**2.3 The research module stays pure.** It returns the result plus its record and never touches a
session. Each endpoint becomes one line: run the research function, log the record, return
`Logged`.
✅ Accepted.

**2.4 Directory years, once.** "Provider directories cover the plan year and the year before"
lives in one place next to the catalog. The provider-network endpoint and grading both use it.
✅ Accepted.

**2.5 Evidence pins keep their frozen copy.** A pin still stores the lookup's payload as the
learner saw it. That's the point of a pin. Reading it back goes through the same typed record.
The frontend's `describeSource` doesn't change.
✅ Accepted.

**2.6 Tests.** "Compare backs every claim kind it shows" is tested at the query. Check tests build
lookups from typed records instead of HTTP round trips. `test_leaks` is untouched; new record
fields still pass through its canary sweep.
✅ Accepted. "Search", "Lookup" and "Evidence pin" added to the glossary.

## 5. A session-scoped client in api.ts

**5.1 Shape.** A new `client.ts` makes a plain object for one session with named operations,
grouped by call, research, record, applications and review. `api.ts` keeps the types and
`request()`, which becomes the client's HTTP adapter.
✅ Accepted.

**5.2 Turn results.** The turn operation returns a discriminated result: answered, dropped
(learner line saved, no reply), saved without a reply (the 502 case), or failed. Callers stop
checking status codes. The 404-means-gone rule for a session moves into the client the same way.
✅ Accepted.

**5.3 Who owns idempotency keys.** Not the client. A key has to survive a retry and sometimes a
reload, and that's the caller's lifecycle: the Text Turn module owns turn ids (4.5) and the
Application module owns submit keys (8.4). The client takes keys as arguments. This changes what
the review card suggested.
✅ Accepted.

**5.4 `Logged<T>` stays.** Research operations still return `{event_seq, result}`, because
pinning needs the sequence number.
✅ Accepted.

**5.5 Injection.** The app root provides the client, and `CallContext` carries the session-scoped
one. Components stop importing `get`, `post` and `put`.
✅ Accepted.

**5.6 One fake.** `src/test/fakeClient.ts` is an in-memory adapter with one shared `SESSION`
fixture. Component tests use it. `App.test.tsx` stays at the fetch level, because it's the test
that proves the HTTP adapter end to end (reload, 404, rejoin).
✅ Accepted.

## 4. Text Turn module behind a call-transport seam

**4.1 Text Turn module.** A `useTextTurn` hook with one state union: idle, sending, awaiting a
reply after rejoin, failed (with the id to retry), and dropped reply. It owns send, retry with
the same id, the rejoin poll and the saved-without-reply recovery. CallPane's `waiting`,
`failed`, `dropped`, `rejoinNote` and `rejoinedMidTurn` go away.
✅ Accepted. "Turn", "Dropped reply" and "Rejoin" added to the glossary.

**4.2 The seam.** Text and voice both satisfy one call-transport interface: hold changed, about to
end, ended, and transcript sync. That's a real seam with two adapters. The input surface
(composer versus voice panel) stays a choice by channel, made in one place.
✅ Accepted.

**4.3 Merge rule.** Each transport owns its transcript merge. The context offers "sync these
lines" and picks the channel's merge itself, so `CallPane`'s three calls to the text-only merge
(which ignore channel) disappear.
✅ Accepted.

**4.4 One hold owner.** Hold becomes live call state in `CallContext`, seeded from the server and
written back on every toggle, so `session.on_hold` can't go stale. Toggling hold posts it, then
tells the transport. The stale-closure `setMic(onHold)` goes away.
✅ Accepted. "Hold" added to the glossary.

**4.5 Remembered turn.** The sent turn stays in sessionStorage under the same `sent-turn:<id>`
key, owned by the Text Turn module, so a tab open across the deploy still rejoins.
✅ Accepted.

**4.6 Tests.** `useTextTurn` gets direct tests on the fake client for the paths nothing covers
today: plain send, the saved-without-reply 502, a dropped reply, and retry with the same id.
CallPane tests use a fake transport. The rejoin tests in `App.test.tsx` stay as they are.
✅ Accepted.

## 8. Application flow module on the client

**8.1 Module.** A `useApplication` hook per application owns open checklist, mark item, cite
consent, submit and withdraw, and their errors. `ApplicationCard` renders it.
✅ Accepted.

**8.2 Checklist after a reload.** The review card said "reload restores the checklist". It
shouldn't do that automatically: opening the checklist logs a `DOCUMENT_OPENED` event that the
PECL check reads, so an automatic reopen would write a graded event the learner didn't cause.
After a reload the card shows the saved marks and a "Reopen checklist" button.
✅ Accepted. Recorded as [ADR 0004](adr/0004-restoring-ui-state-never-writes-graded-events.md).

**8.3 No readiness gate.** The review card suggested deriving readiness. Submitting before the
checklist review is a critical finding the learner must be free to earn, so the card shows marks
and consent as plain facts, never a "not ready" warning, and Submit stays enabled for any draft.
Server warnings stay limited to plan facts (PCP required or out of network).
✅ Accepted. Recorded as [ADR 0003](adr/0003-no-coaching-on-graded-steps.md).

**8.4 Submit key survives reload.** The module keeps each application's submit key in
sessionStorage, so a submit retried after a reload reuses it and the server's idempotency holds.
✅ Accepted.

**8.5 `PlanSelect` gets its own file.** Moved out of `ResearchPane` into `call/PlanSelect.tsx`,
since both the research and application tabs use it.
✅ Accepted.

**8.6 Tests.** A new `ApplicationTab.test.tsx` on the fake client covers open, mark, cite consent,
submit twice with one key, withdraw, and the reload state.
✅ Accepted.

## 7. Voice call controller apart from LiveKit

The voice facts below came from a checkout that was behind `main` (it predates the M4
acceptance kit, which reworked `worker.py` and added worker tests). Check them against `main`
before starting.

**7.1 Timing.** After the M4 acceptance runs. The gate may change hold, nudge and shutdown
behaviour, and those are what this moves.
✅ Accepted.

**7.2 Controller.** A plain-Python call controller in `voice/controller.py`, shaped like
`Ledger`. It takes a tick (time, status and hold, agent state, whether the learner is speaking or
present, last voice) and returns actions: mute or unmute, send a note, nudge, flush, finish
(deleting the room or not). `VoiceCall` becomes the LiveKit adapter that feeds ticks and carries
out actions.
✅ Accepted.

**7.3 Retry rule.** Write retries become a small pure rule ("this error on this attempt: retry
after how long, or give up"), used by the writer. Session errors never retry.
✅ Accepted.

**7.4 Hold stays polled.** 0.25 s polling is fine. Pushing hold over a LiveKit data message would
add a seam nothing else needs.
✅ Accepted.

**7.5 Voice session port.** The worker's view of its session is a narrow port: status and hold
snapshot, transcript, customer prompt, write a line, write stats. Adapters: the SQLite one used
today (the only code that touches `SessionService` and the store, including voice stats) and an
in-memory fake for controller and `VoiceCall` tests. `SessionService` no longer needs a
placeholder `ScriptedActor` to be built for voice.
✅ Accepted.

**7.6 One shutdown sequence.** `finish` reuses the wrap-up steps (interrupt, flush, drain) and then
closes. The order is written once.
✅ Accepted.

**7.7 Plugin tripwire stays.** The review card called the test that reads LiveKit's `_main_task`
source a smell. It's a deliberate tripwire for a plugin upgrade that breaks the private hooks the
fresh-session reconnect relies on, so it stays.
✅ Accepted.

Fact checked along the way: the nudge backoff does reset when the learner speaks
(`worker.py:444`), so the controller carries that over rather than fixing it.
