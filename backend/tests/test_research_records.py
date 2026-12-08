"""Research event payloads are frozen: stored sessions are re-graded from them with no
migration, and events carry no schema version. These literals are the proof the shape holds."""

from typing import Any

from fastapi.testclient import TestClient

from tests.harness import Call

CASE_A = "scenario-101"
MAPLE_CHOICE, SUMMIT_CLASSIC = "TRN-1001-002", "TRN-3003-001"
APIXABAN, METOPROLOL = "apixaban-5mg-tab", "metoprolol-succ-er-50mg-tab"


EXPECTED: list[tuple[str, dict[str, Any]]] = [
    (
        "search",
        {
            "kind": "plans",
            "result_ids": [
                "TRN-1001-001",
                "TRN-1001-002",
                "TRN-2002-001",
                "TRN-2002-002",
                "TRN-3003-001",
                "TRN-3003-002",
            ],
            "zip": "00041",
        },
    ),
    ("lookup", {"kind": "plan_detail", "plan_id": "TRN-1001-002"}),
    (
        "search",
        {"kind": "providers", "q": "Raman", "result_ids": ["priya-raman"], "specialty": "cardio"},
    ),
    (
        "lookup",
        {
            "in_network": False,
            "kind": "provider_network",
            "location_id": "lakeview-heart",
            "plan_id": "TRN-3003-001",
            "practice_id": "raman-lakeview",
            "provider_id": "priya-raman",
            "year": 2027,
        },
    ),
    (
        "lookup",
        {
            "in_network": True,
            "kind": "provider_network",
            "location_id": "northside-heart",
            "plan_id": "TRN-3003-001",
            "practice_id": "raman-northside",
            "provider_id": "priya-raman",
            "year": 2026,
        },
    ),
    (
        "search",
        {"kind": "drugs", "q": "apix", "result_ids": ["apixaban-5mg-tab", "apixaban-2-5mg-tab"]},
    ),
    (
        "lookup",
        {
            "covered": True,
            "drug_id": "apixaban-5mg-tab",
            "kind": "formulary",
            "plan_id": "TRN-1001-002",
            "prior_auth": False,
            "quantity_limit": None,
            "step_therapy": False,
            "tier": 3,
        },
    ),
    (
        "lookup",
        {
            "covered": True,
            "drug_id": "apixaban-5mg-tab",
            "kind": "formulary",
            "plan_id": "TRN-3003-001",
            "prior_auth": False,
            "quantity_limit": None,
            "step_therapy": False,
            "tier": 3,
        },
    ),
    (
        "search",
        {"kind": "pharmacies", "q": "Alder", "result_ids": ["alder-family-rx"], "zip": "00041"},
    ),
    (
        "lookup",
        {
            "in_network": True,
            "kind": "pharmacy_network",
            "pharmacy_id": "alder-family-rx",
            "plan_id": "TRN-1001-002",
            "preferred": True,
        },
    ),
    (
        "lookup",
        {
            "drug_ids": ["apixaban-5mg-tab", "metoprolol-succ-er-50mg-tab"],
            "kind": "compare",
            "lines": [
                {
                    "covered": True,
                    "drug_id": "apixaban-5mg-tab",
                    "plan_id": "TRN-3003-001",
                    "prior_auth": False,
                    "quantity_limit": None,
                    "step_therapy": False,
                },
                {
                    "covered": True,
                    "drug_id": "metoprolol-succ-er-50mg-tab",
                    "plan_id": "TRN-3003-001",
                    "prior_auth": False,
                    "quantity_limit": None,
                    "step_therapy": False,
                },
                {
                    "covered": True,
                    "drug_id": "apixaban-5mg-tab",
                    "plan_id": "TRN-1001-002",
                    "prior_auth": False,
                    "quantity_limit": None,
                    "step_therapy": False,
                },
                {
                    "covered": True,
                    "drug_id": "metoprolol-succ-er-50mg-tab",
                    "plan_id": "TRN-1001-002",
                    "prior_auth": False,
                    "quantity_limit": None,
                    "step_therapy": False,
                },
            ],
            "pharmacy": [
                {
                    "in_network": True,
                    "pharmacy_id": "alder-family-rx",
                    "plan_id": "TRN-3003-001",
                    "preferred": True,
                },
                {
                    "in_network": True,
                    "pharmacy_id": "alder-family-rx",
                    "plan_id": "TRN-1001-002",
                    "preferred": True,
                },
            ],
            "pharmacy_id": "alder-family-rx",
            "plan_ids": ["TRN-1001-002", "TRN-3003-001"],
        },
    ),
    (
        "document_opened",
        {
            "document_id": "sob-maple-choice-2027",
            "kind": "summary_of_benefits",
            "plan_id": "TRN-1001-002",
            "plan_year": 2027,
        },
    ),
    (
        "lookup",
        {
            "covered": True,
            "drug_id": "apixaban-5mg-tab",
            "kind": "formulary",
            "plan_id": "TRN-1001-001",
            "prior_auth": True,
            "quantity_limit": None,
            "step_therapy": False,
            "tier": 3,
        },
    ),
    (
        "lookup",
        {
            "covered": False,
            "drug_id": "apixaban-2-5mg-tab",
            "kind": "formulary",
            "plan_id": "TRN-3003-002",
            "prior_auth": False,
            "quantity_limit": None,
            "step_therapy": False,
            "tier": None,
        },
    ),
    (
        "lookup",
        {
            "in_network": False,
            "kind": "pharmacy_network",
            "pharmacy_id": "cedar-street-rx",
            "plan_id": "TRN-3003-002",
            "preferred": False,
        },
    ),
    (
        "lookup",
        {
            "in_network": True,
            "kind": "pharmacy_network",
            "pharmacy_id": "valuemart-rx",
            "plan_id": "TRN-3003-002",
            "preferred": True,
        },
    ),
    (
        "lookup",
        {
            "in_network": True,
            "kind": "pharmacy_network",
            "pharmacy_id": "homeward-mail",
            "plan_id": "TRN-3003-002",
            "preferred": True,
        },
    ),
    (
        "lookup",
        {
            "drug_ids": ["apixaban-5mg-tab", "apixaban-2-5mg-tab"],
            "kind": "compare",
            "lines": [
                {
                    "covered": True,
                    "drug_id": "apixaban-5mg-tab",
                    "plan_id": "TRN-1001-001",
                    "prior_auth": True,
                    "quantity_limit": None,
                    "step_therapy": False,
                },
                {
                    "covered": True,
                    "drug_id": "apixaban-2-5mg-tab",
                    "plan_id": "TRN-1001-001",
                    "prior_auth": True,
                    "quantity_limit": None,
                    "step_therapy": False,
                },
                {
                    "covered": True,
                    "drug_id": "apixaban-5mg-tab",
                    "plan_id": "TRN-3003-002",
                    "prior_auth": True,
                    "quantity_limit": None,
                    "step_therapy": False,
                },
                {
                    "covered": False,
                    "drug_id": "apixaban-2-5mg-tab",
                    "plan_id": "TRN-3003-002",
                    "prior_auth": False,
                    "quantity_limit": None,
                    "step_therapy": False,
                },
            ],
            "pharmacy": [
                {
                    "in_network": True,
                    "pharmacy_id": "valuemart-rx",
                    "plan_id": "TRN-1001-001",
                    "preferred": True,
                },
                {
                    "in_network": True,
                    "pharmacy_id": "valuemart-rx",
                    "plan_id": "TRN-3003-002",
                    "preferred": True,
                },
            ],
            "pharmacy_id": "valuemart-rx",
            "plan_ids": ["TRN-1001-001", "TRN-3003-002"],
        },
    ),
]


def _payloads(call: Call) -> list[tuple[str, dict[str, Any]]]:
    return [
        (e["type"], e["payload"])
        for e in call.get("/events")
        if e["type"] in {"search", "lookup", "document_opened"}
    ]


def _drive(call: Call) -> None:
    call.get("/research/plans", zip="00041")
    call.get("/research/plans/TRN-1001-002")
    call.get("/research/providers", q="Raman", specialty="cardio")
    call.get("/research/providers/network", practice_id="raman-lakeview", plan_id=SUMMIT_CLASSIC)
    call.get(
        "/research/providers/network",
        practice_id="raman-northside",
        plan_id=SUMMIT_CLASSIC,
        year=2026,
    )
    call.get("/research/drugs", q="apix")
    call.get("/research/formulary", plan_id=MAPLE_CHOICE, drug_id=APIXABAN)
    call.get("/research/formulary", plan_id=SUMMIT_CLASSIC, drug_id=APIXABAN)
    call.get("/research/pharmacies", q="Alder", zip="00041")
    call.get("/research/pharmacies/network", plan_id=MAPLE_CHOICE, pharmacy_id="alder-family-rx")
    call.post(
        "/research/compare",
        {
            "plan_ids": [MAPLE_CHOICE, SUMMIT_CLASSIC],
            "drugs": [{"drug_id": APIXABAN}, {"drug_id": METOPROLOL, "days_supply": 90}],
            "pharmacy_id": "alder-family-rx",
        },
    )
    call.get("/documents/sob-maple-choice-2027")
    # A restricted drug, an uncovered one, and a pharmacy a plan leaves out.
    call.get("/research/formulary", plan_id="TRN-1001-001", drug_id=APIXABAN)
    call.get("/research/formulary", plan_id="TRN-3003-002", drug_id="apixaban-2-5mg-tab")
    for pharmacy_id in ("cedar-street-rx", "valuemart-rx", "homeward-mail"):
        call.get("/research/pharmacies/network", plan_id="TRN-3003-002", pharmacy_id=pharmacy_id)
    call.post(
        "/research/compare",
        {
            "plan_ids": ["TRN-1001-001", "TRN-3003-002"],
            "drugs": [{"drug_id": APIXABAN}, {"drug_id": "apixaban-2-5mg-tab"}],
            "pharmacy_id": "valuemart-rx",
        },
    )


def test_research_payloads_are_frozen(client: TestClient) -> None:
    call = Call(client, CASE_A).start()
    _drive(call)
    assert _payloads(call) == EXPECTED
