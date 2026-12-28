"""Tests for the narration parts of the chat routes."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from config.auth import get_cognito_sub
from exceptions import NarrationNotFoundError, NarrationStoreError
from main import app
from v1.service.agent_communication import (
    DailyReviewResult,
    DailySessionResult,
    agent_communication_service,
)
from v1.service.narration.service import NarrationResult, narration_service

TUTOR_RESPONSE = {
    "message": "Hei[[hi]]!",
    "message_en": "Hi!",
    "hints": [],
    "current_story_state": 1,
    "total_story_states": 5,
    "story_complete": False,
}


class FakeNarration:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.prefetched = []

    def prefetch(self, **ids):
        self.prefetched.append(ids)

    def status(self, **_ids):
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def client():
    app.dependency_overrides[get_cognito_sub] = lambda: "u1"
    yield TestClient(app)
    app.dependency_overrides.clear()


def _use(narration, service=None):
    app.dependency_overrides[narration_service] = lambda: narration
    if service is not None:
        app.dependency_overrides[agent_communication_service] = lambda: service


def test_advance_returns_the_message_id_and_starts_narration(client):
    narration = FakeNarration()
    result = DailySessionResult(
        session_id="s1", tutor_response=TUTOR_RESPONSE, message_id="m9"
    )
    _use(narration, SimpleNamespace(advance_daily=lambda **_: result))

    response = client.post("/api/v1/daily/chat/advance", json={"session_id": "s1"})

    assert response.status_code == 200
    assert response.json()["message_id"] == "m9"
    assert narration.prefetched == [
        {
            "user_sub": "u1",
            "session_id": "s1",
            "message_id": "m9",
            "tutor_response": TUTOR_RESPONSE,
        }
    ]


def test_continue_returns_the_correction_without_narrating_it(client):
    narration = FakeNarration()
    review = {
        "translation_en": "I open the door.",
        "feedback": "Great!",
        "error_details": None,
        "corrected_message": "Avaan oven.",
    }
    result = DailyReviewResult(
        session_id="s1", review_response={"response_review": review}, message_id="m2"
    )
    _use(narration, SimpleNamespace(continue_daily=lambda **_: result))

    response = client.post(
        "/api/v1/daily/chat/continue",
        json={"session_id": "s1", "message": "Avaan oven."},
    )

    assert response.json()["response_review"]["corrected_message"] == "Avaan oven."
    assert narration.prefetched == []


@pytest.mark.parametrize("complete", [True, False])
def test_history_says_until_when_the_story_can_be_heard(client, complete):
    started_at = datetime.now(UTC) - timedelta(days=1)
    message = {
        "role": "tutor",
        "created_at": started_at.isoformat(),
        "message_id": "m1",
        "tutor_response": {**TUTOR_RESPONSE, "story_complete": complete},
    }
    _use(FakeNarration(), SimpleNamespace(get_daily_history=lambda **_: [message]))

    response = client.get("/api/v1/daily/chat/history", params={"session_id": "s1"})

    until = response.json()["replay_until"]
    if complete:
        assert datetime.fromisoformat(until) == started_at + timedelta(days=7)
    else:
        assert until is None


def test_audio_returns_the_link_when_ready(client):
    _use(FakeNarration(NarrationResult(status="ready", audio_url="https://a/m1.mp3")))

    response = client.get(
        "/api/v1/daily/chat/audio", params={"session_id": "s1", "message_id": "m1"}
    )

    assert response.status_code == 200
    assert response.json() == {
        "session_id": "s1",
        "message_id": "m1",
        "status": "ready",
        "audio_url": "https://a/m1.mp3",
        "expires_at": None,
    }


@pytest.mark.parametrize(
    ("error", "status_code"),
    [(NarrationNotFoundError("no"), 404), (NarrationStoreError("down"), 503)],
)
def test_audio_errors(client, error, status_code):
    _use(FakeNarration(error=error))

    response = client.get(
        "/api/v1/daily/chat/audio", params={"session_id": "s1", "message_id": "m1"}
    )

    assert response.status_code == status_code


def test_audio_requires_both_ids(client):
    _use(FakeNarration(NarrationResult(status="pending")))

    response = client.get("/api/v1/daily/chat/audio", params={"session_id": "s1"})

    assert response.status_code == 422
