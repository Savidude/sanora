"""Tests that advancing the story awards XP, and never fails because of it."""

from types import SimpleNamespace

import pytest

from exceptions import ConversationHistoryError, XpStoreError
from v1.models.xp import XpAward
from v1.service.agent_communication import AgentCommunicationService

SESSION = {"session_id": "s1", "runtime_session_id": "r1", "story_id": "story1"}
LEARNER_MESSAGE = {
    "role": "user",
    "message_id": "m1",
    "message": "Minä avaan vanhan oven hitaasti",
}


class FakeXpStore:
    def __init__(self):
        self.awards = []
        self.error = None

    def award(self, **kwargs):
        if self.error:
            raise self.error
        self.awards.append(kwargs)
        return kwargs["xp"]

    def total(self, user_sub):
        return 100


@pytest.fixture
def service():
    """The service with fake AWS clients, whose Tutor scored a severity 2 mistake."""
    service = AgentCommunicationService.__new__(AgentCommunicationService)
    service.session = dict(SESSION)
    service.latest = dict(LEARNER_MESSAGE)
    service.recorded = {}
    service.response = {
        "current_story_state": 2,
        "story_complete": False,
        "response_review": {"error_details": {"user_mistake": "x"}},
        "message_score": {"severity": 2, "is_related": True},
    }
    service.session_registry = SimpleNamespace(
        get_active_session=lambda **_: service.session, touch_session=lambda **_: None
    )

    def record_turn(**kwargs):
        service.recorded.update(kwargs)
        return "m2"

    service.conversation_history = SimpleNamespace(
        latest_message=lambda **_: service.latest, record_turn=record_turn
    )
    service.xp_store = FakeXpStore()
    service._invoke_tutor_agent = lambda **_: service.response
    return service


def _advance(service):
    return service.advance_daily(user_sub="u1", session_id="s1")


def test_the_message_earns_xp_that_is_returned_and_saved(service):
    result = _advance(service)

    assert result.xp == XpAward(earned=8, total=100)
    assert service.recorded["xp_earned"] == 8
    assert service.xp_store.awards == [
        {
            "user_sub": "u1",
            "story_id": "story1",
            "message_id": "m1",
            "message": LEARNER_MESSAGE["message"],
            "severity": 2,
            "xp": 8,
        }
    ]


def test_an_unrelated_message_earns_nothing(service):
    service.response["message_score"] = {"severity": 0, "is_related": False}

    assert _advance(service).xp == XpAward(earned=0, total=100)


def test_an_unscored_mistake_costs_little(service):
    service.response["message_score"] = None

    assert _advance(service).xp.earned == 9


@pytest.mark.parametrize("latest", [None, {"role": "tutor", "message_id": "m0"}])
def test_no_xp_when_the_learners_message_was_not_stored(service, latest):
    service.latest = latest

    assert _advance(service).xp is None
    assert service.xp_store.awards == []


def test_no_xp_without_a_story_id(service):
    del service.session["story_id"]

    assert _advance(service).xp is None


def _fail_history(service):
    def fail(**_):
        raise ConversationHistoryError("down")

    service.conversation_history.latest_message = fail


def _fail_store(service):
    service.xp_store.error = XpStoreError("down")


@pytest.mark.parametrize("break_xp", [_fail_history, _fail_store])
def test_the_story_goes_on_when_awarding_fails(service, break_xp):
    break_xp(service)

    result = _advance(service)

    assert result.xp is None
    assert result.tutor_response is service.response
    assert result.message_id == "m2"
    assert service.recorded["xp_earned"] is None
