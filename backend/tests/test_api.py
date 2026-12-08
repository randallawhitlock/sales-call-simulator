from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app import __version__
from app.engine.events import EventType
from tests.test_goldens import SUMMIT_CLASSIC, a_call


def test_health_reports_loaded_content(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__
    assert body["ruleset_version"] == "mvp-2027.1"
    assert body["rules"] == 9
    assert body["catalog_version"] == "2027-v1"
    assert body["scenarios"] == 3


def test_openapi_schema_builds(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    assert "/api/sessions/{session_id}/findings" in schema["paths"]


def test_a_drifted_lookup_fails_grading_with_a_reason(client: TestClient) -> None:
    """ADR 0002: a stored lookup that fits no record stops grading, and says which event."""
    call = a_call(client)
    seq = call.network("raman-northside", SUMMIT_CLASSIC)
    good = next(e for e in call.service.store.events(call.sid) if e.seq == seq)
    drifted = call.service.store.append_event(
        call.sid,
        EventType.LOOKUP,
        at=datetime.now(UTC),
        t_ms=good.t_ms + 1,
        payload=good.payload | {"renamed_field": True},
    )
    call.pin(drifted.seq)
    call.decide("keep_current")
    call.end()
    response = client.get(f"{call.base}/findings")
    assert response.status_code == 500
    detail = response.json()["detail"]
    assert f"can't be graded: its lookup event at seq {drifted.seq}" in detail
