"""Tests for the Lambda handler."""

import pytest
from pydantic import ValidationError

import main


def test_the_handler_narrates_the_requested_message(monkeypatch):
    narrated = []
    monkeypatch.setattr(
        main, "narrator", lambda: type("N", (), {"narrate": lambda self, r: narrated.append(r)})()
    )

    result = main.handler(
        {"user_sub": "u1", "session_id": "s1", "message_id": "m1", "message": "Hei!"},
        None,
    )

    assert result == {"status": "ready", "message_id": "m1"}
    assert narrated[0].message == "Hei!"


def test_an_event_without_the_message_is_rejected(monkeypatch):
    monkeypatch.setattr(main, "narrator", lambda: pytest.fail("must not run"))

    with pytest.raises(ValidationError):
        main.handler({"user_sub": "u1", "session_id": "s1", "message_id": "m1"}, None)
