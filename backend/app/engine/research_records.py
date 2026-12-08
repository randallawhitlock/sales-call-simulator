"""What each research action writes to the event log, as typed records.

The payload of a stored event is the contract: stored sessions are re-graded from it, and events
carry no schema version, so a record serializes to exactly the keys and values the log has
always held. ``tests/test_research_records.py`` pins the literals.

Searches and lookups are told apart by ``kind`` within their event type. An opened document is
its own event type (``DOCUMENT_OPENED``), and its ``kind`` is a document kind, not a lookup
kind (``formulary`` is both), so it is never parsed with the lookups.
"""

from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, ValidationError

from app.content.catalog import DocumentKind
from app.engine.events import Event, EventType


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    event_type: ClassVar[EventType]

    def payload(self) -> dict[str, JsonValue]:
        """The event payload, exactly as stored."""
        return self.model_dump(mode="json")


class _Search(_Record):
    event_type: ClassVar[EventType] = EventType.SEARCH
    result_ids: list[str]


class PlansSearch(_Search):
    kind: Literal["plans"] = "plans"
    zip: str


class ProvidersSearch(_Search):
    kind: Literal["providers"] = "providers"
    q: str
    specialty: str


class DrugsSearch(_Search):
    kind: Literal["drugs"] = "drugs"
    q: str


class PharmaciesSearch(_Search):
    kind: Literal["pharmacies"] = "pharmacies"
    q: str
    zip: str


class _Lookup(_Record):
    event_type: ClassVar[EventType] = EventType.LOOKUP


class PlanDetailLookup(_Lookup):
    kind: Literal["plan_detail"] = "plan_detail"
    plan_id: str


class ProviderNetworkLookup(_Lookup):
    kind: Literal["provider_network"] = "provider_network"
    practice_id: str
    provider_id: str
    location_id: str
    plan_id: str
    year: int
    in_network: bool


class FormularyLookup(_Lookup):
    kind: Literal["formulary"] = "formulary"
    plan_id: str
    drug_id: str
    covered: bool
    tier: int | None
    prior_auth: bool
    step_therapy: bool
    quantity_limit: str | None


class PharmacyNetworkLookup(_Lookup):
    kind: Literal["pharmacy_network"] = "pharmacy_network"
    plan_id: str
    pharmacy_id: str
    in_network: bool
    preferred: bool


class CompareDrugRow(_Record):
    """What a compare showed for one drug on one plan."""

    plan_id: str
    drug_id: str
    covered: bool
    prior_auth: bool
    step_therapy: bool
    quantity_limit: str | None


class ComparePharmacyRow(_Record):
    """What a compare showed for the pharmacy on one plan."""

    plan_id: str
    pharmacy_id: str
    in_network: bool
    preferred: bool


class CompareLookup(_Lookup):
    kind: Literal["compare"] = "compare"
    plan_ids: list[str]
    drug_ids: list[str]
    pharmacy_id: str
    lines: list[CompareDrugRow]
    pharmacy: list[ComparePharmacyRow]


class DocumentOpened(_Record):
    event_type: ClassVar[EventType] = EventType.DOCUMENT_OPENED
    document_id: str
    kind: DocumentKind
    plan_id: str | None
    plan_year: int


SearchRecord = Annotated[
    PlansSearch | ProvidersSearch | DrugsSearch | PharmaciesSearch, Field(discriminator="kind")
]
LookupRecord = Annotated[
    PlanDetailLookup
    | ProviderNetworkLookup
    | FormularyLookup
    | PharmacyNetworkLookup
    | CompareLookup,
    Field(discriminator="kind"),
]
ResearchRecord = (
    PlansSearch
    | ProvidersSearch
    | DrugsSearch
    | PharmaciesSearch
    | PlanDetailLookup
    | ProviderNetworkLookup
    | FormularyLookup
    | PharmacyNetworkLookup
    | CompareLookup
    | DocumentOpened
)

_SEARCH: TypeAdapter[SearchRecord] = TypeAdapter(SearchRecord)
_LOOKUP: TypeAdapter[LookupRecord] = TypeAdapter(LookupRecord)
_DOCUMENT: TypeAdapter[DocumentOpened] = TypeAdapter(DocumentOpened)


class RecordDrift(ValueError):
    """A stored research event that fits no record. The shapes are frozen (ADR 0002), so this
    means the log and the code disagree, and the session can't be graded until they agree."""

    def __init__(self, event: Event, error: ValidationError) -> None:
        super().__init__(
            f"Session {event.session_id} can't be graded: its {event.type.value} event at seq "
            f"{event.seq} fits no research record ({error.error_count()} problem(s), first: "
            f"{error.errors()[0]['msg']})"
        )


def _read[T](adapter: TypeAdapter[T], payload: object, event: Event) -> T:
    try:
        return adapter.validate_python(payload)
    except ValidationError as error:
        raise RecordDrift(event, error) from error


def search_record(event: Event) -> SearchRecord | None:
    """The record a search event holds, or None for any other event. A search event that fits
    no record raises: the payload shape is frozen (ADR 0002), and grading must not quietly
    drop what the learner did."""
    if event.type is not EventType.SEARCH:
        return None
    return _read(_SEARCH, event.payload, event)


def lookup_record(event: Event) -> LookupRecord | None:
    """The record a lookup event holds, or None for any other event. A lookup event that fits
    no record raises, as for searches."""
    if event.type is not EventType.LOOKUP:
        return None
    return _read(_LOOKUP, event.payload, event)


def document_record(event: Event) -> DocumentOpened | None:
    """The record a document-opened event holds, or None for any other event. One that fits no
    record raises, as for lookups."""
    if event.type is not EventType.DOCUMENT_OPENED:
        return None
    return _read(_DOCUMENT, event.payload, event)


_LOOKUP_KINDS = frozenset(
    ("plan_detail", "provider_network", "formulary", "pharmacy_network", "compare")
)


def pinned_source(pin: Event) -> LookupRecord | DocumentOpened | None:
    """The record an evidence pin copied from its source. The copy is the payload as the
    learner saw it, so it reads through the same records. None for a source that is neither a
    lookup nor a document, such as an utterance; a lookup or document copy that fits no record
    raises."""
    source = pin.payload.get("source")
    if not isinstance(source, dict):
        return None
    if "document_id" in source:
        return _read(_DOCUMENT, source, pin)
    if source.get("kind") in _LOOKUP_KINDS:
        return _read(_LOOKUP, source, pin)
    return None
