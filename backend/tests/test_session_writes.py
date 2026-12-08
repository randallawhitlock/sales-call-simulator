"""The session write step: what each kind of write needs from the session before it appends,
and the application rules it runs."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.engine.events import Channel, EventType, Speaker, UtteranceIn
from app.engine.records import ConsentIn, SessionState, SubmitIn
from app.engine.session import (
    Conflict,
    Invalid,
    consent_event,
    submit_event,
    withdraw_event,
)
from tests.harness import Call
from tests.test_goldens import MAPLE_CHOICE, enroll_to_consent

CASE_A = "scenario-101"

APPLICATION = {
    "plan_id": MAPLE_CHOICE,
    "applicant_name": "Loretta Banks",
    "residence_zip": "00041",
    "effective_date": "2027-01-01",
}

LIVE_CALL_WRITES: list[tuple[str, str, Any]] = [
    ("hold", "/hold", {"on": True}),
    ("turn", "/turns", {"client_utt_id": "turn-guard-0001", "text": "Hello?"}),
    (
        "learner line",
        "/utterances",
        {"client_utt_id": "learner-01", "speaker": "learner", "channel": "text", "text": "Hi"},
    ),
    ("application", "/applications", APPLICATION),
    ("followup", "/followups", {"due_date": "2026-11-20", "reason": "Pharmacy question"}),
]


def unpin(call: Call) -> None:
    """Points the session at a catalog the server doesn't have loaded, as after a restart onto
    new content."""
    row = call.service.get(call.sid)
    call.service.store.put_session(row.model_copy(update={"catalog_version": "an-older-catalog"}))


def event_count(call: Call) -> int:
    return len(call.service.store.events(call.sid))


# The guard, through the public writes


def test_a_call_starts_once(client: TestClient) -> None:
    call = Call(client, CASE_A).start()
    assert "session is active" in call.post("/start", expect=409)["detail"]


@pytest.mark.parametrize(("name", "path", "body"), LIVE_CALL_WRITES)
def test_nothing_is_written_before_the_call_starts(
    client: TestClient, name: str, path: str, body: Any
) -> None:
    call = Call(client, CASE_A)
    before = event_count(call)
    assert "not active" in call.post(path, body, expect=409)["detail"], name
    assert event_count(call) == before


@pytest.mark.parametrize(("name", "path", "body"), LIVE_CALL_WRITES)
def test_nothing_is_written_after_the_call_ends(
    client: TestClient, name: str, path: str, body: Any
) -> None:
    call = Call(client, CASE_A).start().end()
    before = event_count(call)
    assert "not active" in call.post(path, body, expect=409)["detail"], name
    assert event_count(call) == before


def test_a_call_ends_once(client: TestClient) -> None:
    call = Call(client, CASE_A).start().end()
    assert "not active" in call.post("/end", expect=409)["detail"]


@pytest.mark.parametrize(
    ("name", "path", "body"),
    [w for w in LIVE_CALL_WRITES if w[0] not in {"learner line"}],
)
def test_content_writes_refuse_unpinned_content(
    client: TestClient, name: str, path: str, body: Any
) -> None:
    call = Call(client, CASE_A).start()
    unpin(call)
    before = event_count(call)
    assert "pinned to content" in call.post(path, body, expect=409)["detail"], name
    assert event_count(call) == before


def test_utterances_and_the_end_ignore_unpinned_content(client: TestClient) -> None:
    """ADR 0001: a delivered line is a fact of the call whatever content is loaded."""
    call = Call(client, CASE_A).start()
    unpin(call)
    call.say("Are you still there?")
    call.end()
    assert [u["text"] for u in call.get("/transcript")] == ["Are you still there?"]


def test_a_voice_line_is_kept_while_a_lookup_on_unpinned_content_is_refused(
    voice_client: TestClient,
) -> None:
    call = Call(voice_client, CASE_A, voice=True).start()
    unpin(call)
    call.get("/research/plans", expect=409, zip="00041")
    utt = call.spoken(Speaker.CUSTOMER, "My heart doctor is Dr. Raman.")
    assert [u["utt_id"] for u in call.get("/transcript")] == [utt]


def test_a_voice_line_needs_a_live_voice_call(client: TestClient, voice_client: TestClient) -> None:
    line = UtteranceIn(
        client_utt_id="voice-guard-0001",
        speaker=Speaker.CUSTOMER,
        channel=Channel.VOICE,
        text="Hello?",
    )
    typed = Call(client, CASE_A).start()
    with pytest.raises(Conflict, match="typed call"):
        typed.service.add_voice_utterance(typed.sid, line)
    ended = Call(voice_client, CASE_A, voice=True).start().end()
    with pytest.raises(Conflict, match="not active"):
        ended.service.add_voice_utterance(ended.sid, line)


# Submit retries


def test_a_retried_submit_returns_the_application_after_the_call_ends(
    client: TestClient,
) -> None:
    """The client retries a submit whose response was lost; the call may have ended since."""
    call, app_id = enroll_to_consent(client)
    call.consent(app_id, call.hear("Yes, please go ahead and sign me up."))
    first = call.submit(app_id)
    call.end()
    before = event_count(call)
    assert call.submit(app_id) == first
    assert event_count(call) == before
    assert "not active" in call.submit(app_id, key="another-key-01", expect=409)["detail"]


# The application rules, on a built state


def submitted_state(client: TestClient) -> tuple[SessionState, str, Call]:
    call, app_id = enroll_to_consent(client)
    call.consent(app_id, call.hear("Yes, please go ahead and sign me up."))
    call.submit(app_id, key="submit-key-0001")
    return call.service.state(call.sid), app_id, call


def test_submit_rule_is_a_no_op_for_a_retry_and_refuses_a_new_key(client: TestClient) -> None:
    state, app_id, _ = submitted_state(client)
    assert submit_event(state, app_id, SubmitIn(idempotency_key="submit-key-0001")) is None
    with pytest.raises(Conflict, match="already submitted"):
        submit_event(state, app_id, SubmitIn(idempotency_key="another-key-01"))


def test_submit_rule_carries_the_fields_it_submits(client: TestClient) -> None:
    call, app_id = enroll_to_consent(client)
    new = submit_event(call.service.state(call.sid), app_id, SubmitIn(idempotency_key="k" * 8))
    assert new is not None and new.type is EventType.APPLICATION_SUBMITTED
    assert new.payload["fields"]["plan_id"] == MAPLE_CHOICE  # type: ignore[index,call-overload]


def test_withdraw_rule_refuses_a_second_withdraw(client: TestClient) -> None:
    state, app_id, call = submitted_state(client)
    assert withdraw_event(state, app_id).type is EventType.APPLICATION_WITHDRAWN
    call.post(f"/applications/{app_id}/withdraw")
    with pytest.raises(Conflict, match="already withdrawn"):
        withdraw_event(call.service.state(call.sid), app_id)


def test_consent_rule_needs_the_customers_delivered_words(voice_client: TestClient) -> None:
    call, app_id = enroll_to_consent(voice_client, voice=True)
    mine = call.say("Shall I sign you up?")
    cut = call.hear("Yes.", heard="", interrupted=True)
    yes = call.hear("Yes, go ahead.")
    state = call.service.state(call.sid)
    utterances = call.service.store.utterances(call.sid)
    for utt, reason in [(mine, "not the customer's"), (cut, "cut off")]:
        with pytest.raises(Invalid, match=reason):
            consent_event(state, app_id, ConsentIn(utt_id=utt), utterances)
    new = consent_event(state, app_id, ConsentIn(utt_id=yes), utterances)
    assert new.payload == {"application_id": app_id, "utt_id": yes}
