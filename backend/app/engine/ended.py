"""An ended call: a session after the call ends, as the evaluator sees it.

Pinned content, the event log, the transcript in spoken order, the folded state and the check
results, read once per request and never changed. Findings, actor QA, the judge prompt and the
debrief all read from one, so they all see the same lines in the same order.

Spoken order is ``Facts``' order: a voice line is placed by when it was said, not when its
transcript was written. ``utterances`` here is the facts' list, so the two can't disagree.
The live transcript (``GET /transcript``) is not an ended call and stays in arrival order.
"""

from dataclasses import dataclass
from functools import cached_property

from app.content.catalog import Catalog
from app.content.common import CheckId
from app.content.loader import ContentBundle
from app.content.rubric import Rubric
from app.content.rules import RuleSet
from app.content.scenario import CallFrame, Scenario
from app.engine.checks import CheckResult, Facts, checks_for
from app.engine.events import Event, Utterance
from app.engine.records import CustomerRecord, SessionState
from app.engine.session import SessionService
from app.engine.store import SessionRow


@dataclass(frozen=True)
class EndedCall:
    row: SessionRow
    content: ContentBundle
    """The bundle the session was pinned to."""
    facts: Facts

    @classmethod
    def load(cls, sessions: SessionService, session_id: str) -> "EndedCall":
        """The ended call ``session_id``. Refuses a call that hasn't ended (``Locked``) or
        whose pinned content isn't the content loaded (``Conflict``)."""
        row = sessions.require_ended(session_id)
        content = sessions.pinned_content(row)
        return cls.from_log(
            row,
            content,
            sessions.store.events(row.session_id),
            sessions.store.utterances(row.session_id),
        )

    @classmethod
    def from_log(
        cls,
        row: SessionRow,
        content: ContentBundle,
        events: list[Event],
        utterances: list[Utterance],
    ) -> "EndedCall":
        """``utterances`` in any order the store returns them; they are put in spoken order."""
        scenario = content.scenario(row.scenario_id)
        facts = Facts(scenario, content.catalog, content.frame, events, utterances)
        return cls(row=row, content=content, facts=facts)

    @property
    def session_id(self) -> str:
        return self.row.session_id

    @property
    def scenario(self) -> Scenario:
        return self.facts.scenario

    @property
    def catalog(self) -> Catalog:
        return self.content.catalog

    @property
    def frame(self) -> CallFrame:
        return self.content.frame

    @property
    def rubric(self) -> Rubric:
        return self.content.rubric

    @property
    def ruleset(self) -> RuleSet:
        return self.content.ruleset

    @property
    def events(self) -> list[Event]:
        return self.facts.events

    @property
    def utterances(self) -> list[Utterance]:
        """Every line, in the order it was said."""
        return self.facts.utterances

    @property
    def state(self) -> SessionState:
        """The log folded to the end of the call."""
        return self.facts.state

    @property
    def record(self) -> CustomerRecord:
        return self.facts.state.record

    @cached_property
    def checks(self) -> list[CheckResult]:
        """Every deterministic check, in ``CheckId`` order. Run on first access and kept, so
        one request runs the checks at most once; actor QA never runs them."""
        return checks_for(self.facts)

    @cached_property
    def checks_by_id(self) -> dict[CheckId, CheckResult]:
        return {r.check_id: r for r in self.checks}
