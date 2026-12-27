"""Tests that a reading earns what the scene is worth at most, and once."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from config.auth import get_cognito_sub
from exceptions import (
    ConversationHistoryError,
    SceneNotFoundError,
    SessionNotFoundError,
    XpStoreError,
)
from main import app
from v1.models.xp import ReadingAward
from v1.service.conversation_history import ConversationHistory
from v1.service.read_aloud import ReadAloudService, read_aloud_service
from v1.service.session_registry import SessionRegistry
from v1.service.xp.rules import is_too_fast, reading_xp, scene_words
from v1.service.xp.store import XpStore

WRITTEN_AT = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
SCENE = " ".join(["sana"] * 32)


# --- Rules ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "xp"), [(0, 0), (3, 0), (4, 1), (16, 4), (24, 6), (32, 8), (60, 10)]
)
def test_reading_xp(words, xp):
    assert reading_xp(words) == xp


def test_scene_words_are_counted_as_the_app_counts_them():
    response = {"message": 'Kello on 10. "Lähde (nyt)!" Otatko linja-auton?'}

    words = scene_words({**response, "annotations": []})
    assert words == ["kello", "on", "10", "lähde", "nyt", "otatko", "linja-auton"]


def test_inline_english_of_older_scenes_is_not_counted():
    message = "Arthur palaa[[returns]] (returns) tuolilleen[[to his chair]]."

    assert scene_words({"message": message}) == ["arthur", "palaa", "tuolilleen"]


def test_too_fast():
    assert is_too_fast(32, 7.9)
    assert not is_too_fast(32, 8)


# --- Store ------------------------------------------------------------------


class FakeXpTable:
    """Keeps items in memory and checks the reading's condition, as DynamoDB does."""

    name = "learner-xp-table"

    def __init__(self):
        self.items = {}
        self.before_write = None
        self.error = None
        self.meta = SimpleNamespace(
            client=SimpleNamespace(transact_write_items=self._transact)
        )

    def get_item(self, Key, ConsistentRead):
        assert ConsistentRead
        xp = self.items.get((Key["PK"], Key["SK"]))
        return {} if xp is None else {"Item": {"xp": xp}}

    def _transact(self, TransactItems):
        if self.error:
            raise self.error
        if self.before_write:
            hook, self.before_write = self.before_write, None
            hook()
        reading, total = (entry["Update"] for entry in TransactItems)
        key = (reading["Key"]["PK"], reading["Key"]["SK"])
        values = reading["ExpressionAttributeValues"]
        expected = {
            "attribute_not_exists(PK)": None,
            "xp = :paid": values.get(":paid"),
        }[reading["ConditionExpression"]]
        if self.items.get(key) != expected:
            raise _cancelled("ConditionalCheckFailed", "None")
        self.items[key] = values[":xp"]
        total_key = (total["Key"]["PK"], total["Key"]["SK"])
        added = total["ExpressionAttributeValues"][":xp"]
        self.items[total_key] = self.items.get(total_key, 0) + added


def _cancelled(*codes):
    return ClientError(
        {
            "Error": {"Code": "TransactionCanceledException", "Message": ""},
            "CancellationReasons": [{"Code": code} for code in codes],
        },
        "TransactWriteItems",
    )


def _read(store, xp, scene=SCENE, story_id="story1", user_sub="u1"):
    return store.award_reading(
        user_sub=user_sub, story_id=story_id, scene=scene, xp=xp
    )


def test_reading_again_pays_only_the_improvement():
    store = XpStore(FakeXpTable())

    assert [_read(store, xp) for xp in (6, 8, 8, 3)] == [6, 2, 0, 0]
    assert store.total("u1") == 8


def test_scenes_stories_and_learners_are_paid_separately():
    store = XpStore(FakeXpTable())
    _read(store, 8)

    assert _read(store, 8, scene="toinen") == 8
    assert _read(store, 8, story_id="story2") == 8
    assert _read(store, 8, user_sub="u2") == 8


def test_a_reading_worth_nothing_writes_nothing():
    table = FakeXpTable()
    assert _read(XpStore(table), 0) == 0
    assert table.items == {}


def test_requests_at_the_same_time_cannot_pay_twice():
    table = FakeXpTable()
    store = XpStore(table)
    table.before_write = lambda: _read(store, 6)

    assert _read(store, 8) == 2
    assert store.total("u1") == 8


@pytest.mark.parametrize(
    "error", [_cancelled("None", "TransactionConflict"), _cancelled("ThrottlingError")]
)
def test_a_reading_that_cannot_be_saved_is_a_store_error(error):
    table = FakeXpTable()
    table.error = error
    with pytest.raises(XpStoreError):
        _read(XpStore(table), 8)


# --- Service ----------------------------------------------------------------


class FakeHistoryTable:
    def __init__(self, items):
        self.items = items
        self.error = None

    def query(self, **_):
        return {"Items": self.items}

    def update_item(self, Key, ExpressionAttributeValues, **_):
        if self.error:
            raise self.error
        (item,) = [i for i in self.items if (i["PK"], i["SK"]) == (Key["PK"], Key["SK"])]
        item["reading_xp"] = item.get("reading_xp", 0) + ExpressionAttributeValues[":xp"]


@pytest.fixture
def setup():
    base = {"PK": "p", "created_at": WRITTEN_AT.isoformat()}
    history = FakeHistoryTable(
        [
            {
                **base,
                "SK": "MSG#1",
                "role": "tutor",
                "message_id": "scene",
                "tutor_response": {"message": SCENE, "annotations": []},
            },
            {**base, "SK": "MSG#2", "role": "user", "message_id": "reply"},
        ]
    )
    setup = SimpleNamespace(history=history, now=WRITTEN_AT + timedelta(minutes=1))
    setup.service = ReadAloudService(
        sessions=SimpleNamespace(get_session=lambda **_: {"story_id": "story1"}),
        history=ConversationHistory(history),
        xp_store=XpStore(FakeXpTable()),
        clock=lambda: setup.now,
    )
    return setup


def _record(setup, words_read, message_id="scene"):
    return setup.service.record(
        user_sub="u1", session_id="s1", message_id=message_id, words_read=words_read
    )


def test_a_reading_earns_xp_that_is_kept_with_the_scene(setup):
    assert _record(setup, 24) == ReadingAward(earned=6, total=6, scene_xp=6)
    assert _record(setup, 32) == ReadingAward(earned=2, total=8, scene_xp=8)
    # As when the app sends it again, having lost the first answer.
    assert _record(setup, 32) == ReadingAward(earned=0, total=8, scene_xp=8)
    assert setup.history.items[0]["reading_xp"] == 8


def test_claiming_too_many_words_earns_no_more_than_the_scene_is_worth(setup):
    assert _record(setup, 500).earned == 8


def test_an_impossibly_fast_reading_earns_nothing_yet(setup):
    setup.now = WRITTEN_AT + timedelta(seconds=2)
    assert _record(setup, 32) == ReadingAward(earned=0, total=0, scene_xp=0)

    setup.now = WRITTEN_AT + timedelta(seconds=20)
    assert _record(setup, 32).earned == 8


@pytest.mark.parametrize("message_id", ["reply", "someone-elses"])
def test_only_the_callers_scenes_can_be_read(setup, message_id):
    with pytest.raises(SceneNotFoundError):
        _record(setup, 32, message_id)


def test_the_xp_counts_even_if_the_history_cannot_be_updated(setup):
    setup.history.error = ClientError({"Error": {"Code": "x"}}, "UpdateItem")

    assert _record(setup, 32) == ReadingAward(earned=8, total=8, scene_xp=8)


# --- Sessions ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "expires_at", "any_status", "active"),
    [
        ("active", 4_000_000_000, True, True),
        ("active", 1, False, False),
        ("complete", None, True, False),
        ("failed", 4_000_000_000, False, False),
    ],
)
def test_which_sessions_are_found(status, expires_at, any_status, active):
    item = {"user_sub": "u1", "status": status}
    if expires_at is not None:
        item["expires_at"] = expires_at
    registry = SessionRegistry(SimpleNamespace(get_item=lambda **_: {"Item": item}))

    for get, found in (
        (registry.get_session, any_status),
        (registry.get_active_session, active),
    ):
        if found:
            assert get(user_sub="u1", session_id="s1") == item
        else:
            with pytest.raises(SessionNotFoundError):
                get(user_sub="u1", session_id="s1")


# --- API --------------------------------------------------------------------


@pytest.fixture
def post():
    app.dependency_overrides[get_cognito_sub] = lambda: "u1"

    def post(record, **body):
        app.dependency_overrides[read_aloud_service] = lambda: SimpleNamespace(
            record=record
        )
        body = {"session_id": "s1", "message_id": "m1", "words_read": 32, **body}
        return TestClient(app).post("/api/v1/daily/chat/read-aloud", json=body)

    yield post
    app.dependency_overrides.clear()


def test_the_award_is_returned(post):
    calls = []

    def record(**kwargs):
        calls.append(kwargs)
        return ReadingAward(earned=8, total=153, scene_xp=8)

    response = post(record)

    assert response.status_code == 200
    assert response.json() == {
        "earned": 8,
        "total": 153,
        "scene_xp": 8,
        "level": {"number": 3, "xp_into_level": 3, "xp_for_next_level": 150},
        "leveled_up": True,
    }
    assert calls == [
        {"user_sub": "u1", "session_id": "s1", "message_id": "m1", "words_read": 32}
    ]


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (SessionNotFoundError("x"), 404),
        (SceneNotFoundError("x"), 404),
        (ConversationHistoryError("x"), 503),
        (XpStoreError("x"), 503),
    ],
)
def test_failures(post, error, status):
    def record(**_):
        raise error

    assert post(record).status_code == status


@pytest.mark.parametrize("body", [{"words_read": -1}, {"xp": 10}])
def test_points_and_negative_counts_are_refused(post, body):
    assert post(lambda **_: None, **body).status_code == 422
