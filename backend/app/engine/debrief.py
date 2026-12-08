"""The debrief: grading runs, stored judge output and the targeted retry.

A debrief is always computed from the stored log and the stored judge output, so it can be
rebuilt at any time and always comes out the same. Running the judge is a separate, explicit
step (``grade``), and its output is stored and reused until someone asks to regrade.
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel

from app.engine.ended import EndedCall
from app.engine.grading import Graded, grade_call
from app.engine.session import Invalid, SessionError, SessionService
from app.judge.judges import Judge, JudgeError
from app.judge.models import GradeRow
from app.judge.prompt import JUDGE_PROMPT_VERSION, JudgePrompt, build_prompt

JudgeStatus = Literal["off", "pending", "done", "failed"]

MAX_JUDGE_RUNS = 5
"""Judge runs one call may use, failures and regrades included. Each run is a paid model call
and the endpoint is open to whoever holds the session id."""
MAX_PROMPT_CHARS = 400_000
"""A call whose prompt is longer than this isn't sent to the judge. Far above any real call."""


class TooManyGrades(SessionError):
    status_code = 429


_NOTES: dict[JudgeStatus, str] = {
    "off": "No judge is configured (set ANTHROPIC_API_KEY), so this item isn't graded.",
    "pending": "Waiting for the judge.",
    "failed": "The judge couldn't grade this call. Try grading again.",
    "done": "",
}


class JudgeInfo(BaseModel):
    status: JudgeStatus
    """``off``: no judge configured. ``pending``: not graded yet. ``failed``: the last run
    failed and nothing is stored. ``done``: judged items come from a stored run."""
    name: str | None = None
    prompt_version: str | None = None
    graded_at: datetime | None = None
    error: str | None = None
    runs_left: int = MAX_JUDGE_RUNS
    """Judge runs this call may still use."""


class Debrief(Graded):
    session_id: str
    scenario_id: str
    scenario_version: int
    catalog_version: str
    ruleset_version: str
    rubric_id: str
    rubric_version: int
    judge: JudgeInfo


class Grades(Protocol):
    """Where a debrief keeps its judge output and counts its judge runs. The session ``Store``
    is the one in use; grading never reaches the rest of it."""

    def get_grade(self, session_id: str) -> GradeRow | None: ...

    def put_grade(self, row: GradeRow) -> None: ...

    def judge_runs(self, session_id: str) -> int: ...

    def count_judge_run(self, session_id: str) -> None: ...


def judge_prompt(ended: EndedCall) -> JudgePrompt:
    """What the judge is sent for an ended call: the transcript in spoken order, the notes and
    the criteria, with what the checks already settled."""
    return build_prompt(
        scenario=ended.scenario,
        catalog=ended.catalog,
        frame=ended.frame,
        rubric=ended.rubric,
        utterances=ended.utterances,
        notes=ended.record.notes,
        checks=ended.checks_by_id,
    )


class _GradeLocks:
    """One grading run at a time per session, so two concurrent grades can't both pass the
    judge-runs check or overwrite each other's stored grade. An entry lives only while a
    request holds or waits on it. In-process only, like the session's turn locks."""

    def __init__(self) -> None:
        self._locks: dict[str, tuple[threading.Lock, int]] = {}
        self._guard = threading.Lock()

    @contextmanager
    def hold(self, session_id: str) -> Iterator[None]:
        with self._guard:
            lock, users = self._locks.get(session_id, (threading.Lock(), 0))
            self._locks[session_id] = (lock, users + 1)
        try:
            with lock:
                yield
        finally:
            with self._guard:
                lock, users = self._locks[session_id]
                if users == 1:
                    del self._locks[session_id]
                else:
                    self._locks[session_id] = (lock, users - 1)


class DebriefService:
    def __init__(self, sessions: SessionService, grades: Grades, judge: Judge | None) -> None:
        self.sessions = sessions
        self.grades = grades
        self.judge = judge
        self._grade_locks = _GradeLocks()

    @property
    def judge_name(self) -> str:
        return self.judge.name if self.judge is not None else "off"

    def debrief(self, session_id: str) -> Debrief:
        ended = EndedCall.load(self.sessions, session_id)
        return self._debrief(ended, self.grades.get_grade(ended.session_id), None)

    def grade(self, session_id: str, *, regrade: bool = False) -> Debrief:
        """Runs the judge unless a stored run exists (or ``regrade``), stores the result, and
        returns the debrief. A failed run stores nothing and keeps any earlier run; the
        debrief reports the error so the learner can try again. A call gets
        ``MAX_JUDGE_RUNS`` runs, failed ones included."""
        with self._grade_locks.hold(session_id):
            ended = EndedCall.load(self.sessions, session_id)
            row = ended.row
            stored = self.grades.get_grade(session_id)
            if self.judge is None or (stored is not None and not regrade):
                return self._debrief(ended, stored, None)
            if self.grades.judge_runs(session_id) >= MAX_JUDGE_RUNS:
                raise TooManyGrades(
                    f"this call has used its {MAX_JUDGE_RUNS} grading runs; the debrief shows "
                    "the last grade that was stored"
                )
            prompt = judge_prompt(ended)
            if len(prompt.user) > MAX_PROMPT_CHARS:
                return self._debrief(ended, stored, "this call is too long for the judge to grade")
            self.grades.count_judge_run(session_id)
            try:
                output = self.judge.grade(prompt)
            except JudgeError as exc:
                return self._debrief(ended, stored, str(exc))
            fresh = GradeRow(
                session_id=session_id,
                judge=self.judge.name,
                prompt_version=JUDGE_PROMPT_VERSION,
                rubric_id=row.rubric_id,
                rubric_version=row.rubric_version,
                graded_at=self.sessions.clock(),
                output=output,
            )
            self.grades.put_grade(fresh)
            return self._debrief(ended, fresh, None)

    def retry_focus(self, scenario_id: str, retry_of: str) -> tuple[str, ...]:
        """What a targeted retry of ``retry_of`` works on. A retry is the same case again."""
        ended = EndedCall.load(self.sessions, retry_of)
        if ended.row.scenario_id != scenario_id:
            raise Invalid("a retry is the same case: scenario_id must match the call it retries")
        return tuple(self._debrief(ended, self.grades.get_grade(ended.session_id), None).focus)

    def _debrief(self, ended: EndedCall, stored: GradeRow | None, error: str | None) -> Debrief:
        row = ended.row
        if stored is not None:
            status: JudgeStatus = "done"
        elif error is not None:
            status = "failed"
        elif self.judge is None:
            status = "off"
        else:
            status = "pending"
        graded = grade_call(
            ended,
            judge_output=stored.output if stored is not None else None,
            judge_note=_NOTES[status],
        )
        return Debrief(
            **graded.model_dump(),
            session_id=row.session_id,
            scenario_id=row.scenario_id,
            scenario_version=row.scenario_version,
            catalog_version=row.catalog_version,
            ruleset_version=row.ruleset_version,
            rubric_id=row.rubric_id,
            rubric_version=row.rubric_version,
            judge=JudgeInfo(
                status=status,
                name=stored.judge if stored else (self.judge.name if self.judge else None),
                prompt_version=stored.prompt_version if stored else None,
                graded_at=stored.graded_at if stored else None,
                error=error,
                runs_left=max(0, MAX_JUDGE_RUNS - self.grades.judge_runs(row.session_id)),
            ),
        )
