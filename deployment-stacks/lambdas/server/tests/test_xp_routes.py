"""Tests that XP reaches the client: after a turn, from history and as a total."""

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from config.auth import get_cognito_sub
from exceptions import XpStoreError
from main import app
from v1.models.xp import XpAward
from v1.service.agent_communication import (
    DailySessionResult,
    agent_communication_service,
)
from v1.service.conversation_history import ConversationHistory
from v1.service.narration.service import narration_service
from v1.service.xp.store import xp_store

TUTOR_RESPONSE = {
    "message": "Avaatko kirjeen?",
    "message_en": "Do you open the letter?",
    "hints": [],
    "current_story_state": 1,
    "total_story_states": 5,
    "story_complete": False,
}


@pytest.fixture
def client():
    app.dependency_overrides[get_cognito_sub] = lambda: "u1"
    app.dependency_overrides[narration_service] = lambda: SimpleNamespace(
        prefetch=lambda **_: None
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def _use(**methods) -> None:
    app.dependency_overrides[agent_communication_service] = lambda: SimpleNamespace(
        **methods
    )


@pytest.mark.parametrize(
    ("xp", "expected"),
    [
        (
            XpAward(earned=8, total=153),
            {
                "earned": 8,
                "total": 153,
                "level": {"number": 3, "xp_into_level": 3, "xp_for_next_level": 150},
                "leveled_up": True,
            },
        ),
        (None, None),
    ],
)
def test_advance_returns_the_xp(client, xp, expected):
    result = DailySessionResult(session_id="s1", tutor_response=TUTOR_RESPONSE, xp=xp)
    _use(advance_daily=lambda **_: result)

    response = client.post("/api/v1/daily/chat/advance", json={"session_id": "s1"})

    assert response.status_code == 200
    assert response.json()["xp"] == expected


class _FakeHistoryTable:
    def __init__(self):
        self.items = []

    def batch_writer(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def put_item(self, Item):
        self.items.append(Item)

    def query(self, **kwargs):
        self.query_kwargs = kwargs
        return {"Items": self.items[-kwargs["Limit"] :]}


@pytest.mark.parametrize("xp_earned", [None, 0, 8])
def test_history_returns_the_xp_saved_with_the_message(client, xp_earned):
    table = _FakeHistoryTable()
    ConversationHistory(table).record_turn(
        user_sub="u1",
        session_id="s1",
        tutor_response=TUTOR_RESPONSE,
        tutor_responded_at=datetime.now(timezone.utc),
        xp_earned=xp_earned,
    )
    (item,) = table.items
    assert ("xp_earned" in item) is (xp_earned is not None)
    if xp_earned is not None:
        item["xp_earned"] = Decimal(item["xp_earned"])  # as DynamoDB returns it
    _use(get_daily_history=lambda **_: [item])

    response = client.get("/api/v1/daily/chat/history", params={"session_id": "s1"})

    assert response.status_code == 200
    assert response.json()["messages"][0]["xp_earned"] == xp_earned


def test_the_latest_message_is_read_newest_first():
    table = _FakeHistoryTable()
    history = ConversationHistory(table)
    assert history.latest_message(user_sub="u1", session_id="s1") is None

    table.items = [{"message_id": "m1"}, {"message_id": "m2"}]

    latest = history.latest_message(user_sub="u1", session_id="s1")
    assert latest == {"message_id": "m2"}
    assert table.query_kwargs["ScanIndexForward"] is False
    assert table.query_kwargs["ConsistentRead"] is True


def test_the_total_and_level_are_the_callers(client):
    app.dependency_overrides[xp_store] = lambda: SimpleNamespace(
        total=lambda user_sub: {"u1": 123}[user_sub]
    )

    response = client.get("/api/v1/xp")

    assert response.status_code == 200
    assert response.json() == {
        "total": 123,
        "level": {"number": 2, "xp_into_level": 73, "xp_for_next_level": 100},
    }


def test_an_unavailable_total_is_a_503(client):
    def fail(_user_sub):
        raise XpStoreError("down")

    app.dependency_overrides[xp_store] = lambda: SimpleNamespace(total=fail)

    assert client.get("/api/v1/xp").status_code == 503
