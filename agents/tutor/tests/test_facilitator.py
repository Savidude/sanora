"""Tests for the facilitator and the Haiku requests the tutor sends to Anthropic."""

import json
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

import tutor_agent
from tutor.nodes import facilitator

STATE = {
    "scenario": "A quiet train station at night.",
    "story_states": {
        1: {"event": "A man hands you a letter.", "user_action": "Open the letter"},
        2: {"event": "The letter names a woman.", "user_action": "Find the woman"},
    },
    "current_story_state": 2,
}


def _reply(monkeypatch, message: AIMessage) -> MagicMock:
    llm = MagicMock()
    llm.invoke.return_value = message
    monkeypatch.setattr(facilitator, "_facilitator_llm", lambda: llm)
    return llm


def _request(llm, messages) -> dict:
    """Return the request a model, or a structured model, would send."""
    if hasattr(llm, "first"):
        bound = llm.first
        return bound.bound._get_request_payload(messages, **bound.kwargs)
    return llm._get_request_payload(messages)


def test_request_has_a_user_message_and_one_system_prompt(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    model = facilitator._facilitator_llm()
    llm = _reply(monkeypatch, AIMessage(content="You read it."))
    facilitator.facilitator(STATE)

    request = _request(model, llm.invoke.call_args.args[0])

    assert [message["role"] for message in request["messages"]] == ["user"]
    system = json.dumps(request["system"])
    assert "A man hands you a letter." in system
    assert "TURN BOUNDARY" in system


def test_narration_leaves_out_thinking(monkeypatch):
    _reply(
        monkeypatch,
        AIMessage(
            content=[
                {"type": "thinking", "thinking": "", "signature": "abc"},
                {"type": "text", "text": "The letter names a woman."},
            ]
        ),
    )

    result = facilitator.facilitator(STATE)

    assert result["messages_english"][0].content == "The letter names a woman."


def test_reply_without_text_fails_instead_of_saving_a_blank_message(monkeypatch):
    _reply(
        monkeypatch,
        AIMessage(content=[], response_metadata={"stop_reason": "refusal"}),
    )

    with pytest.raises(RuntimeError, match="refusal"):
        facilitator.facilitator(STATE)


@pytest.mark.parametrize(
    ("build", "effort", "max_tokens", "structured"),
    [
        (facilitator._facilitator_llm, "high", 4096, False),
        (facilitator._nudge_llm, "low", 4096, True),
        (facilitator._forced_llm, "low", 2048, True),
    ],
)
def test_haiku_requests(monkeypatch, build, effort, max_tokens, structured):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    request = _request(build(), [SystemMessage("Rules"), HumanMessage("Write.")])

    assert request["model"] == "claude-haiku-5-5"
    assert request["max_tokens"] == max_tokens
    assert request["output_config"]["effort"] == effort
    assert ("format" in request["output_config"]) is structured
    # Haiku 5.5 rejects these.
    assert not {"temperature", "top_p", "top_k"} & request.keys()


def test_anthropic_key_in_the_environment_is_used_without_the_secret(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "local-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY_SECRET_ARN", "arn:secret")
    read = MagicMock()
    monkeypatch.setattr(tutor_agent, "_read_secret_value", read)

    tutor_agent._load_anthropic_api_key()

    read.assert_not_called()
    assert tutor_agent.os.environ["ANTHROPIC_API_KEY"] == "local-key"


def test_anthropic_key_is_read_from_the_secret(monkeypatch):
    # Set first so monkeypatch removes the loaded key after the test.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("ANTHROPIC_API_KEY_SECRET_ARN", "arn:secret")
    monkeypatch.setattr(tutor_agent, "_read_secret_value", lambda *_: "secret-key")

    tutor_agent._load_anthropic_api_key()

    assert tutor_agent.os.environ["ANTHROPIC_API_KEY"] == "secret-key"
