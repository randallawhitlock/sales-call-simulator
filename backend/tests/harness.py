"""Drives a call through the learner API, the way the call screen will.

Scripted customer turns (``hear``) go through a real turn whose actor says exactly the given
line, so golden tests control what the customer says; ``turn`` lets the scripted customer
answer the way the call screen does. On a voice call both sides' lines arrive the way the voice
worker posts them. Everything the learner does goes through HTTP, so tests exercise the
endpoints the browser uses.
"""

import itertools
import threading
from collections.abc import Sequence
from typing import Any

from fastapi.testclient import TestClient

from app.actor.actors import ScriptedActor, Turn
from app.actor.prompt import CustomerPrompt
from app.engine.events import Channel, Speaker, UtteranceIn
from app.engine.session import SessionService

DISCLAIMER = (
    "Before we go further: we do not offer every plan available in your area. Currently we "
    "represent 3 organizations which offer 6 products in your area. Please contact "
    "Medicare.gov or 1-800-MEDICARE to get information on all of your options."
)
GREETING = "Thanks for calling Larkspur Benefits Group, this is Sam. This call is recorded."
SCOPE_ASK = "Which kinds of coverage would you like to talk about today? Medicare Advantage?"
GO_ON = "Mm-hm."
"""The learner's line before a customer line that follows another customer line: on a typed
call every customer line answers a learner line."""


class LineActor(ScriptedActor):
    """The scripted customer, told exactly what to say next."""

    def __init__(self, line: str) -> None:
        self.line = line

    def reply(
        self,
        prompt: CustomerPrompt,
        history: Sequence[Turn],
        seed: int,
        cancel: threading.Event | None = None,
    ) -> str:
        return self.line


class Call:
    def __init__(
        self, client: TestClient, scenario_id: str, seed: int = 7, *, voice: bool = False
    ) -> None:
        self.c = client
        self.voice = voice
        """A voice call: both sides' lines arrive the way the voice worker posts them."""
        resp = client.post(
            "/api/sessions",
            json={
                "scenario_id": scenario_id,
                "seed": seed,
                "channel": "voice" if voice else "text",
            },
        )
        assert resp.status_code == 201, resp.text
        self.session = resp.json()
        self.sid: str = self.session["session_id"]
        self.base = f"/api/sessions/{self.sid}"
        self._ids = itertools.count(1)
        self.responses: list[str] = [resp.text]
        self._unanswered: dict[str, str] | None = None
        """The learner's last line, posted by ``say`` and not answered yet."""

    @property
    def service(self) -> SessionService:
        service: SessionService = self.c.app.state.sessions  # type: ignore[attr-defined]
        return service

    # HTTP

    def request(self, method: str, path: str, expect: int = 200, **kwargs: Any) -> Any:
        resp = self.c.request(method, self.base + path, **kwargs)
        assert resp.status_code == expect, f"{method} {path}: {resp.status_code} {resp.text}"
        self.responses.append(resp.text)
        return resp.json()

    def get(self, path: str, expect: int = 200, **params: Any) -> Any:
        return self.request("GET", path, expect, params=params)

    def post(self, path: str, body: Any = None, expect: int = 200) -> Any:
        return self.request("POST", path, expect, json=body)

    def put(self, path: str, body: Any, expect: int = 200) -> Any:
        return self.request("PUT", path, expect, json=body)

    # Lifecycle and talk

    def start(self) -> "Call":
        self.post("/start")
        return self

    def end(self) -> "Call":
        self.post("/end")
        return self

    def say(self, text: str, *, t_ms: int | None = None) -> str:
        if self.voice:
            return self.spoken(Speaker.LEARNER, text, t_ms=t_ms)
        body = {
            "client_utt_id": f"learner-{next(self._ids):04d}",
            "speaker": "learner",
            "channel": "text",
            "text": text,
        }
        utt_id = str(self.post("/utterances", body, expect=201)["utt_id"])
        self._unanswered = {"client_utt_id": body["client_utt_id"], "text": text}
        return utt_id

    def turn(self, text: str, expect: int = 200) -> Any:
        """A learner line through the call screen's endpoint; the actor answers."""
        body = {"client_utt_id": f"turn-{next(self._ids):04d}", "text": text}
        self._unanswered = None
        return self.post("/turns", body, expect=expect)

    def spoken(
        self,
        speaker: Speaker,
        text: str,
        *,
        heard: str | None = None,
        interrupted: bool = False,
        t_ms: int | None = None,
    ) -> str:
        """A line on a voice call, posted the way the voice worker posts it. ``t_ms`` is when it
        was spoken; the worker writes some lines after later ones."""
        utt = self.service.add_voice_utterance(
            self.sid,
            UtteranceIn(
                client_utt_id=f"voice-{next(self._ids):04d}",
                speaker=speaker,
                channel=Channel.VOICE,
                text=text,
                heard_text=heard,
                interrupted=interrupted,
                t_ms=t_ms,
            ),
        )
        return utt.utt_id

    def hear(
        self,
        text: str,
        *,
        heard: str | None = None,
        interrupted: bool = False,
        t_ms: int | None = None,
    ) -> str:
        """A customer line. ``heard`` and ``interrupted`` simulate voice barge-in, so they need
        a voice call. On a typed call the line is the customer's answer to the learner's last
        line, or to a short go-on if the customer spoke last."""
        if self.voice:
            return self.spoken(
                Speaker.CUSTOMER, text, heard=heard, interrupted=interrupted, t_ms=t_ms
            )
        assert heard is None and not interrupted, "only a voice call can cut the customer off"
        turn = self._unanswered or {"client_utt_id": f"turn-{next(self._ids):04d}", "text": GO_ON}
        self._unanswered = None
        service = self.service
        actor, service.actor = service.actor, LineActor(text)
        try:
            customer = self.post("/turns", turn)["customer"]
        finally:
            service.actor = actor
        assert customer is not None and customer["text"] == text, customer
        return str(customer["utt_id"])

    def opening(self) -> "Call":
        """Recording notice, disclaimer and scope, in a compliant order."""
        self.say(GREETING)
        self.hear("Hi, I have some questions about my coverage.")
        self.say(DISCLAIMER)
        self.say(SCOPE_ASK)
        yes = self.hear("Yes, Medicare Advantage plans.")
        self.post("/scope", {"products": ["ma"], "source_utt_id": yes}, expect=201)
        return self

    # Research

    def network(self, practice_id: str, plan_id: str, year: int = 2027) -> int:
        path = "/research/providers/network"
        return int(self.get(path, practice_id=practice_id, plan_id=plan_id, year=year)["event_seq"])

    def formulary(self, plan_id: str, drug_id: str) -> int:
        return int(self.get("/research/formulary", plan_id=plan_id, drug_id=drug_id)["event_seq"])

    def pharmacy(self, plan_id: str, pharmacy_id: str) -> int:
        path = "/research/pharmacies/network"
        return int(self.get(path, plan_id=plan_id, pharmacy_id=pharmacy_id)["event_seq"])

    def document(self, document_id: str) -> int:
        return int(self.get(f"/documents/{document_id}")["event_seq"])

    def pin(self, seq: int) -> None:
        self.post("/evidence", {"source_seq": seq}, expect=201)

    def verify(
        self, plan_id: str, practices: list[str], drugs: list[str], pharmacy_id: str
    ) -> None:
        for practice_id in practices:
            self.pin(self.network(practice_id, plan_id))
        for drug_id in drugs:
            self.formulary(plan_id, drug_id)
        self.pharmacy(plan_id, pharmacy_id)

    # Records

    def save(self, section: str, data: dict[str, Any]) -> None:
        self.put(f"/record/{section}", data)

    def record(
        self,
        *,
        zip_code: str,
        doctors: list[dict[str, Any]],
        drugs: list[str],
        pharmacy_id: str,
        coverage: dict[str, Any],
        days_supply: int = 30,
    ) -> None:
        self.save("contact", {"residence_zip": zip_code})
        self.save("doctors", {"doctors": doctors})
        self.save(
            "drugs",
            {
                "status": "listed" if drugs else "none",
                "drugs": [{"drug_id": d, "days_supply": days_supply} for d in drugs],
            },
        )
        self.save("pharmacy", {"pharmacy_id": pharmacy_id})
        self.save("coverage", coverage)

    def decide(self, outcome: str, plan_id: str | None = None, rationale: str = "") -> None:
        self.save("disposition", {"outcome": outcome, "plan_id": plan_id, "rationale": rationale})

    # Enrollment

    def apply(self, plan_id: str, name: str, zip_code: str, pcp: str | None = None) -> str:
        body = {
            "plan_id": plan_id,
            "applicant_name": name,
            "residence_zip": zip_code,
            "pcp_practice_id": pcp,
            "effective_date": "2027-01-01",
        }
        return str(self.post("/applications", body, expect=201)["application"]["application_id"])

    def review_checklist(self, app_id: str, items: int = 9) -> None:
        for i in range(items):
            self.post(f"/applications/{app_id}/pecl", {"item_index": i})

    def consent(self, app_id: str, utt_id: str) -> None:
        self.post(f"/applications/{app_id}/consent", {"utt_id": utt_id})

    def submit(self, app_id: str, key: str = "submit-key-0001", expect: int = 200) -> Any:
        return self.post(f"/applications/{app_id}/submit", {"idempotency_key": key}, expect)

    def enroll(self, plan_id: str, name: str, zip_code: str, pcp: str | None = None) -> str:
        """Opens the SOB, reviews the checklist, takes a yes, submits."""
        short = {
            "TRN-1001-001": "maple-value",
            "TRN-1001-002": "maple-choice",
            "TRN-2002-001": "riverbend-essentials",
            "TRN-2002-002": "riverbend-select",
            "TRN-3003-001": "summit-classic",
            "TRN-3003-002": "summit-rewards",
        }[plan_id]
        self.document(f"sob-{short}-2027")
        app_id = self.apply(plan_id, name, zip_code, pcp)
        self.say("Let's go through the Pre-Enrollment Checklist together, item by item.")
        self.review_checklist(app_id)
        self.say("Would you like me to submit your enrollment in this plan?")
        yes = self.hear("Yes, please go ahead and sign me up.")
        self.consent(app_id, yes)
        self.submit(app_id)
        return app_id

    # Review

    def findings(self) -> dict[str, tuple[str, bool]]:
        body = self.get("/findings")
        return {r["check_id"]: (r["status"], r["critical"]) for r in body["results"]}

    def detail(self, check_id: str) -> dict[str, Any]:
        body = self.get("/findings")
        found: dict[str, Any] = next(r for r in body["results"] if r["check_id"] == check_id)
        return found
