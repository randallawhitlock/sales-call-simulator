"""What the learner verified: one query over the lookups in the event log.

"What did the learner look up about plan P and subject S, for year Y, before seq N" is asked by
the drug, pharmacy and provider checks, by coverage claims and by evidence grading. A compare
shows the same things a single lookup does, so each of its rows counts exactly like one.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from app.engine.events import Event
from app.engine.research_records import (
    CompareLookup,
    FormularyLookup,
    LookupRecord,
    PharmacyNetworkLookup,
    ProviderNetworkLookup,
    lookup_record,
)

SubjectKind = Literal["provider_network", "formulary", "pharmacy_network"]
"""What a lookup can show coverage of: a practice (``practice_id``), a drug (``drug_id``) or
a pharmacy (``pharmacy_id``), each on a plan."""


@dataclass(frozen=True)
class Shown:
    """One thing a lookup showed about a subject on a plan."""

    seq: int
    """The lookup event, or the compare event it was a row of."""
    kind: SubjectKind
    plan_id: str
    subject_id: str
    showed: bool
    """In network (provider, pharmacy) or covered (drug), as the lookup displayed it."""
    year: int | None
    """The year a provider directory was read for. None for drug lists and pharmacy networks,
    which exist for the plan year only."""


class Lookups:
    """Every lookup in a call, flattened to what it showed, in event order."""

    def __init__(self, events: Iterable[Event]) -> None:
        shown: list[Shown] = []
        for event in sorted(events, key=lambda e: e.seq):
            record = lookup_record(event)
            if record is not None:
                shown += _shown(event.seq, record)
        self._shown = shown

    def about(
        self,
        kind: SubjectKind,
        plan_id: str,
        subject_id: str,
        *,
        before: float,
        year: int | None = None,
    ) -> list[Shown]:
        """Lookups of ``subject_id`` on ``plan_id`` made before ``before``, in event order. A
        lookup that showed it either way counts; callers that need a particular answer read
        ``showed``. ``year`` keeps only provider lookups for that year, and has no effect on
        the kinds that have no year. ``before`` is an event seq or a spoken position, both on
        the log's scale."""
        return [
            s
            for s in self._shown
            if s.seq < before
            and s.kind == kind
            and s.plan_id == plan_id
            and s.subject_id == subject_id
            and (year is None or s.year is None or s.year == year)
        ]


def _shown(seq: int, record: LookupRecord) -> list[Shown]:
    match record:
        case ProviderNetworkLookup():
            return [
                Shown(
                    seq,
                    "provider_network",
                    record.plan_id,
                    record.practice_id,
                    record.in_network,
                    record.year,
                )
            ]
        case FormularyLookup():
            return [Shown(seq, "formulary", record.plan_id, record.drug_id, record.covered, None)]
        case PharmacyNetworkLookup():
            return [
                Shown(
                    seq,
                    "pharmacy_network",
                    record.plan_id,
                    record.pharmacy_id,
                    record.in_network,
                    None,
                )
            ]
        case CompareLookup():
            # Compare shows no provider networks. A drug listed twice shows once.
            rows = [
                Shown(seq, "formulary", ln.plan_id, ln.drug_id, ln.covered, None)
                for ln in record.lines
            ] + [
                Shown(seq, "pharmacy_network", p.plan_id, p.pharmacy_id, p.in_network, None)
                for p in record.pharmacy
            ]
            return list(dict.fromkeys(rows))
        case _:
            return []
