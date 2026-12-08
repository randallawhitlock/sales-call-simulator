"""The ended call: one read of a finished session that findings, the judge and the debrief share."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.content.common import CheckId
from app.engine import checks as checks_module
from app.engine.checks import CheckResult, Facts, run_checks
from app.engine.ended import EndedCall
from app.engine.grading import Graded, grade_call
from app.judge.models import JudgeOutput
from tests.harness import Call
from tests.test_debrief import clean_call, every, learner_line, use_judge
from tests.test_goldens import CASE_A


def graded_part(debrief: dict[str, Any]) -> dict[str, Any]:
    return {k: debrief[k] for k in Graded.model_fields}


def test_the_same_log_gives_the_same_findings_and_debrief(client: TestClient) -> None:
    call = clean_call(client).end()
    first, second = (EndedCall.load(call.service, call.sid) for _ in range(2))
    assert first.utterances == second.utterances
    assert first.checks == second.checks
    # The same results the standalone checks give over the stored log.
    store = call.service.store
    assert first.checks == run_checks(
        first.scenario,
        first.catalog,
        first.frame,
        store.events(call.sid),
        store.utterances(call.sid),
    )
    assert call.get("/findings")["results"] == [r.model_dump(mode="json") for r in first.checks]

    no_judge = grade_call(first, judge_output=None, judge_note="off")
    assert no_judge == grade_call(second, judge_output=None, judge_note="off")

    utt = learner_line(call, "This call is recorded")
    judge = use_judge(call, lambda p: every(p, "pass", utt, "this is Sam"))
    graded = call.post("/grade")
    output = judge.make(judge.calls[0])
    assert isinstance(output, JudgeOutput)
    expected = grade_call(first, judge_output=output, judge_note="").model_dump(mode="json")
    assert graded_part(graded) == expected
    assert graded_part(call.get("/debrief")) == expected
    assert call.get("/debrief") == call.get("/debrief")


def test_a_voice_call_is_judged_in_the_order_it_was_said(voice_client: TestClient) -> None:
    """The worker writes a line once its transcript is final, which can be after a line said
    later. Checks, judge and debrief all read the lines in the order they were said."""
    call = Call(voice_client, CASE_A, voice=True).start()
    row = call.service.get(call.sid)
    assert row.started_at is not None
    now = call.service.clock.now  # type: ignore[attr-defined]
    t0 = int((now - row.started_at).total_seconds() * 1000)
    later = call.say("Thanks for calling, this is Sam. This call is recorded.", t_ms=t0 + 500)
    earlier = call.hear("Hello? Is this the plan people?", t_ms=t0 + 200)
    call.end()

    # The live transcript is unchanged: arrival order.
    assert [u["utt_id"] for u in call.get("/transcript")] == [later, earlier]

    ended = EndedCall.load(call.service, call.sid)
    assert [u.utt_id for u in ended.utterances] == [earlier, later]
    assert ended.facts.utterances is ended.utterances

    judge = use_judge(call, lambda p: JudgeOutput())
    call.post("/grade")
    user = judge.calls[0].user
    transcript = user[user.index("## Transcript") :]
    assert transcript.index(f"[{earlier}] CUSTOMER") < transcript.index(f"[{later}] LEARNER")


def test_a_grade_runs_the_checks_once(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    call = clean_call(client).end()
    utt = learner_line(call, "This call is recorded")
    judge = use_judge(call, lambda p: every(p, "pass", utt, "this is Sam"))
    runs: list[Facts] = []
    # Counted at one check every path runs through, standalone or from an ended call.
    real = checks_module._INDEPENDENT[CheckId.RECORDING_NOTICE_GIVEN]

    def spy(facts: Facts) -> CheckResult:
        runs.append(facts)
        return real(facts)

    monkeypatch.setitem(checks_module._INDEPENDENT, CheckId.RECORDING_NOTICE_GIVEN, spy)
    assert call.post("/grade")["judge"]["status"] == "done"
    assert len(judge.calls) == 1  # the prompt carried the check results
    assert len(runs) == 1  # and the debrief graded from the same run
