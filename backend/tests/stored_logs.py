"""Stored log fixtures: ended calls as the store keeps them, saved as JSON in
``tests/call_logs``.

Grading tests build an ended call from one of these instead of driving a call over HTTP, so a
case about grading reads like one: a log, a judge output, a debrief. The recipe that made each
log is in ``tests/record_logs.py``. After a change to what a call logs, record them again with
``uv run pytest -m record tests/record_logs.py``. A stored log that no longer grades is what a
stored session would hit too (ADR 0002), so fix the code before re-recording.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from app.content.loader import load_bundle
from app.engine.debrief import judge_prompt
from app.engine.ended import EndedCall
from app.engine.events import Event, Speaker, Utterance
from app.engine.grading import grade_call
from app.engine.research_records import ResearchRecord
from app.engine.store import SessionRow
from app.judge.models import JudgeOutput
from app.judge.prompt import JudgePrompt

LOGS = Path(__file__).parent / "call_logs"
BUNDLE = load_bundle()

Make = Callable[[JudgePrompt], JudgeOutput]


@dataclass(frozen=True)
class StoredLog:
    row: SessionRow
    events: list[Event]
    utterances: list[Utterance]
    """In the order the store returns them, which is arrival order."""

    @classmethod
    def load(cls, name: str) -> "StoredLog":
        data = json.loads((LOGS / f"{name}.json").read_text())
        return cls(
            row=SessionRow.model_validate(data["row"]),
            events=[Event.model_validate(e) for e in data["events"]],
            utterances=[Utterance.model_validate(u) for u in data["utterances"]],
        )

    def dump(self) -> str:
        """JSON with one event or utterance per line, so a re-recording diffs line by line."""

        def rows(items: list[Event] | list[Utterance]) -> str:
            return ",\n".join(json.dumps(i.model_dump(mode="json")) for i in items)

        row = json.dumps(self.row.model_dump(mode="json"))
        events, utterances = rows(self.events), rows(self.utterances)
        return f'{{"row": {row},\n"events": [\n{events}\n],\n"utterances": [\n{utterances}\n]}}\n'

    def with_record(self, record: ResearchRecord, *, before: str) -> "StoredLog":
        """This log with ``record`` logged just before line ``before``, as if the learner had
        run that search or lookup then. Later events move up one seq, so nothing after the new
        event may point at a seq (an evidence pin, say)."""
        at = next(e for e in self.events if e.utt_id == before)
        later = [e for e in self.events if e.seq >= at.seq]
        assert not any(k.endswith("_seq") for e in later for k in e.payload), "a seq would move"
        new = Event(
            session_id=self.row.session_id,
            seq=at.seq,
            type=record.event_type,
            at=at.at,
            t_ms=at.t_ms,
            payload=record.payload(),
        )
        events = [
            e if e.seq < at.seq else e.model_copy(update={"seq": e.seq + 1}) for e in self.events
        ]
        return replace(self, events=sorted([*events, new], key=lambda e: e.seq))

    def ended(self) -> EndedCall:
        return EndedCall.from_log(self.row, BUNDLE, self.events, self.utterances)

    def line(self, speaker: Speaker, containing: str) -> str:
        for u in self.utterances:
            if u.speaker is speaker and containing in u.text:
                return u.utt_id
        raise AssertionError(f"no {speaker.value} line contains {containing!r}")

    def learner(self, containing: str) -> str:
        return self.line(Speaker.LEARNER, containing)


def debrief(log: str | StoredLog, make: Make | None = None) -> dict[str, Any]:
    """The graded part of the debrief for ``log`` (a stored log, or its name), with the judge
    output ``make`` returns for the prompt this call would send. No ``make``: no judge output."""
    ended = (StoredLog.load(log) if isinstance(log, str) else log).ended()
    output = None if make is None else make(judge_prompt(ended))
    return grade_call(ended, judge_output=output, judge_note="").model_dump(mode="json")


def by_id(debrief: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["criterion_id"]: c for c in debrief["criteria"]}
