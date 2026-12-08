"""The lookups query: what the learner verified about a subject on a plan, built from typed
records without a session."""

from collections.abc import Mapping
from datetime import UTC, datetime

import pytest

from app.content.loader import load_bundle
from app.engine import research
from app.engine.events import Event, EventType
from app.engine.lookups import Lookups, SubjectKind
from app.engine.research_records import (
    CompareDrugRow,
    CompareLookup,
    ComparePharmacyRow,
    DocumentOpened,
    FormularyLookup,
    PharmacyNetworkLookup,
    ProviderNetworkLookup,
    RecordDrift,
    ResearchRecord,
    pinned_source,
)

CATALOG = load_bundle().catalog
PLAN, OTHER = "TRN-1001-002", "TRN-3003-001"
DRUG, PHARMACY, PRACTICE = "apixaban-5mg-tab", "alder-family-rx", "raman-northside"


def event(seq: int, record: ResearchRecord) -> Event:
    return Event(
        session_id="s-test",
        seq=seq,
        type=record.event_type,
        at=datetime(2026, 1, 1, tzinfo=UTC),
        t_ms=seq,
        payload=record.payload(),
    )


def compare(covered: bool = True, in_network: bool = True) -> CompareLookup:
    return CompareLookup(
        plan_ids=[PLAN],
        drug_ids=[DRUG, DRUG],
        pharmacy_id=PHARMACY,
        lines=[
            CompareDrugRow(
                plan_id=PLAN,
                drug_id=DRUG,
                covered=covered,
                prior_auth=False,
                step_therapy=False,
                quantity_limit=None,
            )
        ]
        * 2,
        pharmacy=[
            ComparePharmacyRow(
                plan_id=PLAN, pharmacy_id=PHARMACY, in_network=in_network, preferred=True
            )
        ],
    )


@pytest.mark.parametrize(
    ("kind", "subject_id"), [("formulary", DRUG), ("pharmacy_network", PHARMACY)]
)
def test_compare_backs_every_claim_kind_it_shows(kind: SubjectKind, subject_id: str) -> None:
    lookups = Lookups([event(5, compare())])
    (shown,) = lookups.about(kind, PLAN, subject_id, before=6)
    assert (shown.seq, shown.showed) == (5, True)
    assert lookups.about(kind, OTHER, subject_id, before=6) == []


def test_compare_shows_no_provider_networks() -> None:
    assert Lookups([event(5, compare())]).about("provider_network", PLAN, PRACTICE, before=9) == []


def test_a_compare_row_counts_like_a_single_lookup() -> None:
    single = FormularyLookup(
        plan_id=PLAN,
        drug_id=DRUG,
        covered=False,
        tier=None,
        prior_auth=False,
        step_therapy=False,
        quantity_limit=None,
    )
    lookups = Lookups([event(2, single), event(3, compare(covered=False))])
    shown = lookups.about("formulary", PLAN, DRUG, before=10)
    assert [(s.seq, s.showed) for s in shown] == [(2, False), (3, False)]


def test_only_lookups_before_the_cutoff_count() -> None:
    pharmacy = PharmacyNetworkLookup(
        plan_id=PLAN, pharmacy_id=PHARMACY, in_network=True, preferred=False
    )
    lookups = Lookups([event(4, pharmacy)])
    assert lookups.about("pharmacy_network", PLAN, PHARMACY, before=4) == []
    assert lookups.about("pharmacy_network", PLAN, PHARMACY, before=4.5)[0].seq == 4


def test_a_year_keeps_provider_lookups_for_that_year_only() -> None:
    def network(year: int, in_network: bool) -> ProviderNetworkLookup:
        return ProviderNetworkLookup(
            practice_id=PRACTICE,
            provider_id="priya-raman",
            location_id="northside-heart",
            plan_id=PLAN,
            year=year,
            in_network=in_network,
        )

    lookups = Lookups([event(1, network(2026, True)), event(2, network(2027, False))])
    assert [s.seq for s in lookups.about("provider_network", PLAN, PRACTICE, before=9)] == [1, 2]
    (this_year,) = lookups.about("provider_network", PLAN, PRACTICE, before=9, year=2027)
    assert (this_year.seq, this_year.showed) == (2, False)


def test_a_year_does_not_hide_drug_or_pharmacy_lookups() -> None:
    lookups = Lookups([event(5, compare())])
    assert lookups.about("formulary", PLAN, DRUG, before=9, year=2027)
    assert lookups.about("pharmacy_network", PLAN, PHARMACY, before=9, year=2026)


def test_directory_years_are_the_plan_year_and_the_one_before() -> None:
    catalog = CATALOG
    assert catalog.directory_years == (catalog.plan_year - 1, catalog.plan_year)
    with pytest.raises(research.Unsupported, match="directories are available"):
        research.provider_network(catalog, PRACTICE, PLAN, catalog.plan_year + 1)


def test_a_pin_reads_back_through_the_same_records() -> None:
    lookup = research.provider_network(CATALOG, PRACTICE, PLAN, CATALOG.plan_year).record
    doc = research.render_document(CATALOG, "sob-maple-choice-2027").record
    for record in (lookup, doc):
        source = event(1, record)
        pin = Event(
            session_id="s-test",
            seq=2,
            type=EventType.EVIDENCE_PINNED,
            at=source.at,
            t_ms=2,
            payload={"source_seq": 1, "source": source.payload, "note": ""},
        )
        assert pinned_source(pin) == record
    assert isinstance(pinned_source(pin), DocumentOpened)


def test_a_lookup_that_drifted_from_its_frozen_shape_is_an_error() -> None:
    """ADR 0002: a stored lookup that fits no record must not drop out of grading quietly."""
    record = research.provider_network(CATALOG, PRACTICE, PLAN, CATALOG.plan_year).record
    drifted = event(1, record).model_copy(
        update={"payload": record.payload() | {"renamed_field": True}}
    )
    with pytest.raises(RecordDrift, match="s-test can't be graded: its lookup event at seq 1"):
        Lookups([drifted]).about("provider_network", PLAN, PRACTICE, before=2)


def test_pins_read_back_what_they_showed_before_the_cutoff() -> None:
    lookup = research.provider_network(CATALOG, PRACTICE, PLAN, CATALOG.plan_year).record
    source = event(1, lookup)

    def pin(seq: int, copied: Mapping[str, object]) -> Event:
        return source.model_copy(
            update={
                "seq": seq,
                "type": EventType.EVIDENCE_PINNED,
                "payload": {"source_seq": 1, "source": copied, "note": ""},
            }
        )

    lookups = Lookups([source, pin(2, source.payload), pin(3, {"utt_id": "u0001"})])
    assert [(p.seq, p.source) for p in lookups.pinned(before=4)] == [(2, lookup), (3, None)]
    assert [p.seq for p in lookups.pinned(before=3)] == [2]


def test_the_first_other_plan_is_the_first_lookup_or_document_about_another_plan() -> None:
    current = research.render_document(CATALOG, "sob-summit-classic-2027").record
    other = research.render_document(CATALOG, "sob-maple-choice-2027").record
    assert isinstance(current, DocumentOpened) and isinstance(other, DocumentOpened)
    assert current.plan_id == OTHER and other.plan_id == PLAN
    lookups = Lookups([event(1, current), event(2, compare()), event(3, other)])
    assert lookups.first_other_plan(OTHER) == 2
    assert lookups.first_other_plan(PLAN) == 1
    assert Lookups([event(1, current)]).first_other_plan(OTHER) is None
