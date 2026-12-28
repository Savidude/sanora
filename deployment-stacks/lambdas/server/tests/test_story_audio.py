"""Tests for when a finished story can be listened to, and what is read."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from exceptions import ConversationHistoryError
from v1.service.agent_communication import AgentCommunicationService
from v1.service.conversation_history import ConversationHistory
from v1.service.narration.store import NarrationStore
from v1.service.story_audio import replay_until, reply_text

START = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
WEEK = timedelta(days=7)
MISTAKE = {"error_details": {"user_mistake": "Avaan ovi."}}


def _scene(message_id, complete=False):
    return {
        "role": "tutor",
        "message_id": message_id,
        "created_at": START.isoformat(),
        "tutor_response": {"message": "Hei!", "story_complete": complete},
    }


def _reply(**overrides):
    return {
        "role": "user",
        "message_id": "m2",
        "created_at": (START + timedelta(days=1)).isoformat(),
        "message": "Avaan ovi.",
        "response_review": {**MISTAKE, "corrected_message": "Avaan oven."},
        **overrides,
    }


def _story(**reply):
    return [_scene("m1"), _reply(**reply), _scene("m3", complete=True)]


@pytest.mark.parametrize(
    ("review", "expected"),
    [
        ({"error_details": None}, "Avaan ovi."),
        # The learner's own words are kept when nothing was wrong with them.
        ({"error_details": None, "corrected_message": "Muuta."}, "Avaan ovi."),
        ({**MISTAKE, "corrected_message": " Avaan oven. "}, "Avaan oven."),
        (MISTAKE, None),
        ({**MISTAKE, "corrected_message": None}, None),
        (None, None),
    ],
)
def test_reply_text(review, expected):
    assert reply_text("Avaan ovi.", review) == expected


def test_a_story_can_be_heard_until_a_week_after_it_started():
    assert replay_until(_story(), START + WEEK - timedelta(seconds=1)) == START + WEEK
    assert replay_until(_story(), START + WEEK) is None


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [_scene("m1")],
        _story()[:2],
        _story(message_id=None),
        _story(response_review=MISTAKE),
        [_scene(None), *_story()[1:]],
    ],
    ids=["empty", "unfinished", "awaiting", "no-id", "old-mistake", "old-scene"],
)
def test_a_story_that_is_unfinished_or_incomplete_cannot_be_heard(messages):
    assert replay_until(messages, START + timedelta(days=1)) is None


# --- /advance --------------------------------------------------------------


def _service(complete, get_history):
    service = AgentCommunicationService.__new__(AgentCommunicationService)
    service.session_registry = SimpleNamespace(
        get_active_session=lambda **_: {"session_id": "s1", "runtime_session_id": "r1"},
        touch_session=lambda **_: None,
    )
    service.conversation_history = SimpleNamespace(
        latest_message=lambda **_: None,
        record_turn=lambda **_: "m3",
        get_history=get_history,
    )
    service._invoke_tutor_agent = lambda **_: {
        "current_story_state": 2,
        "story_complete": complete,
    }
    return service


def _advance(service):
    return service.advance_daily(user_sub="u1", session_id="s1")


def test_the_last_advance_says_until_when_the_story_can_be_heard(monkeypatch):
    monkeypatch.setattr(
        "v1.service.agent_communication.utc_now", lambda: START + timedelta(days=1)
    )

    assert _advance(_service(True, lambda **_: _story())).replay_until == START + WEEK


def test_an_earlier_advance_does_not_read_the_history():
    def fail(**_):
        pytest.fail("the history was read")

    assert _advance(_service(False, fail)).replay_until is None


def test_the_story_still_ends_when_the_history_cannot_be_read():
    def fail(**_):
        raise ConversationHistoryError("down")

    result = _advance(_service(True, fail))

    assert result.replay_until is None
    assert result.message_id == "m3"


# --- DynamoDB --------------------------------------------------------------


class FakeTable:
    def __init__(self, items):
        self.items = items
        self.query_kwargs = None

    def query(self, **kwargs):
        self.query_kwargs = kwargs
        return {"Items": self.items}


def test_the_history_is_read_consistently():
    table = FakeTable(_story())

    ConversationHistory(table=table).get_history(user_sub="u1", session_id="s1")

    assert table.query_kwargs["ConsistentRead"] is True


@pytest.mark.parametrize(("items", "expected"), [(_story(), START), ([], None)])
def test_the_story_starts_with_its_first_message(items, expected):
    table = FakeTable(items)
    store = NarrationStore(
        history_table=table, narration_table=None, s3_client=None, bucket="b"
    )

    assert store.story_started_at(user_sub="u1", session_id="s1") == expected
    assert table.query_kwargs["Limit"] == 1
    assert table.query_kwargs["ScanIndexForward"] is True
