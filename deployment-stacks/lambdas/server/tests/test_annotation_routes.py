"""Tests that the Tutor's annotations reach the client, live and from history."""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from config.auth import get_cognito_sub
from main import app
from v1.service.agent_communication import (
    DailySessionResult,
    agent_communication_service,
)
from v1.service.narration.service import narration_service

ANNOTATIONS = [
    {"start": 0, "end": 7, "english": "do you open", "kind": "gloss"},
    {"start": 8, "end": 15, "english": "the letter", "kind": "help"},
]
TUTOR_RESPONSE = {
    "message": "Avaatko kirjeen?",
    "message_en": "Do you open the letter?",
    "hints": [{"finnish": "avata", "english": "to open"}],
    "current_story_state": 1,
    "total_story_states": 5,
    "story_complete": False,
    "annotations": ANNOTATIONS,
}


class _NoNarration:
    def prefetch(self, **_ids):
        pass


@pytest.fixture
def client():
    app.dependency_overrides[get_cognito_sub] = lambda: "u1"
    app.dependency_overrides[narration_service] = lambda: _NoNarration()
    yield TestClient(app)
    app.dependency_overrides.clear()


def _use(service) -> None:
    app.dependency_overrides[agent_communication_service] = lambda: service


def test_advance_returns_the_annotations(client):
    result = DailySessionResult(
        session_id="s1", tutor_response=TUTOR_RESPONSE, message_id="m1"
    )
    _use(SimpleNamespace(advance_daily=lambda **_: result))

    response = client.post("/api/v1/daily/chat/advance", json={"session_id": "s1"})

    assert response.status_code == 200
    assert response.json()["annotations"] == ANNOTATIONS


def _stored(tutor_response: dict) -> dict:
    """A Tutor message as DynamoDB returns it: every number is a Decimal."""
    stored = {
        **tutor_response,
        "current_story_state": Decimal(tutor_response["current_story_state"]),
        "total_story_states": Decimal(tutor_response["total_story_states"]),
    }
    if tutor_response.get("annotations") is not None:
        stored["annotations"] = [
            {**a, "start": Decimal(a["start"]), "end": Decimal(a["end"])}
            for a in tutor_response["annotations"]
        ]
    return {
        "role": "tutor",
        "created_at": "2026-12-19T10:00:00+00:00",
        "message_id": "m1",
        "tutor_response": stored,
    }


def test_history_returns_stored_annotations_as_integers(client):
    _use(SimpleNamespace(get_daily_history=lambda **_: [_stored(TUTOR_RESPONSE)]))

    response = client.get("/api/v1/daily/chat/history", params={"session_id": "s1"})

    assert response.status_code == 200
    (message,) = response.json()["messages"]
    assert message["tutor_response"]["annotations"] == ANNOTATIONS


def test_history_marks_messages_stored_before_annotations_as_legacy(client):
    legacy = {k: v for k, v in TUTOR_RESPONSE.items() if k != "annotations"}
    legacy["message"] = "Avaatko[[do you open]] kirjeen[[the letter]]?"
    _use(SimpleNamespace(get_daily_history=lambda **_: [_stored(legacy)]))

    response = client.get("/api/v1/daily/chat/history", params={"session_id": "s1"})

    assert response.status_code == 200
    (message,) = response.json()["messages"]
    assert message["tutor_response"]["annotations"] is None
