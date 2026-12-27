"""Tests that the message's scores reach the server but never the client."""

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

TUTOR_RESPONSE = {
    "message": "Avaatko kirjeen?",
    "message_en": "Do you open the letter?",
    "hints": [],
    "current_story_state": 1,
    "total_story_states": 5,
    "story_complete": False,
    "message_score": {"severity": 3, "is_related": False},
}


@pytest.fixture
def client():
    result = DailySessionResult(
        session_id="s1", tutor_response=TUTOR_RESPONSE, message_id="m1"
    )
    stored = {
        "role": "tutor",
        "created_at": "2026-12-19T10:00:00+00:00",
        "message_id": "m1",
        "tutor_response": {
            **TUTOR_RESPONSE,
            "message_score": {"severity": Decimal(3), "is_related": False},
        },
    }
    service = SimpleNamespace(
        initialize_daily=lambda **_: result,
        advance_daily=lambda **_: result,
        get_daily_history=lambda **_: [stored],
    )
    app.dependency_overrides[get_cognito_sub] = lambda: "u1"
    app.dependency_overrides[agent_communication_service] = lambda: service
    app.dependency_overrides[narration_service] = lambda: SimpleNamespace(
        prefetch=lambda **_: None
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    ("step", "body"),
    [("initialize", {"date": "2026-12-19"}), ("advance", {"session_id": "s1"})],
)
def test_turn_responses_leave_out_the_scores(client, step, body):
    response = client.post(f"/api/v1/daily/chat/{step}", json=body)

    assert response.status_code == 200
    assert response.json()["message"] == TUTOR_RESPONSE["message"]
    assert "message_score" not in response.json()


def test_history_leaves_out_the_scores(client):
    response = client.get("/api/v1/daily/chat/history", params={"session_id": "s1"})

    assert response.status_code == 200
    (message,) = response.json()["messages"]
    assert message["tutor_response"]["message"] == TUTOR_RESPONSE["message"]
    assert "message_score" not in message["tutor_response"]


def test_the_api_schema_does_not_mention_the_scores():
    schema = str(app.openapi())
    assert "message_score" not in schema
    assert "MessageScore" not in schema
