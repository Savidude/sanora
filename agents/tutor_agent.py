"""Tutor agent entrypoint."""

import json
import os

import boto3
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from langchain_core.messages import HumanMessage
from sanora_contracts import TutorResponse
from tutor.graph import graph

app = BedrockAgentCoreApp()


def _load_gemini_api_key() -> None:
    """Load the Gemini API key from Secrets Manager for the AgentCore runtime.

    Local development can continue to provide GEMINI_API_KEY directly. In AWS,
    only the secret ARN is configured as an environment variable; the secret
    value is fetched using the runtime execution role.
    """
    secret_arn = os.getenv("GEMINI_API_KEY_SECRET_ARN")
    if not secret_arn or os.getenv("GEMINI_API_KEY"):
        return

    client = boto3.client("secretsmanager")
    response = client.get_secret_value(SecretId=secret_arn)
    secret_string = response.get("SecretString")
    if not secret_string:
        raise RuntimeError("The Gemini API key secret has no SecretString value")

    try:
        secret_value = json.loads(secret_string)
    except json.JSONDecodeError:
        api_key = secret_string
    else:
        if not isinstance(secret_value, dict):
            raise RuntimeError(
                "The Gemini API key secret must contain plaintext or a JSON object"
            )
        api_key = secret_value.get("GEMINI_API_KEY") or secret_value.get("api_key")

    if not api_key:
        raise RuntimeError(
            "The Gemini API key secret must contain GEMINI_API_KEY or api_key"
        )
    os.environ["GEMINI_API_KEY"] = api_key


_load_gemini_api_key()


@app.entrypoint
def invoke(payload: dict, context) -> dict:
    """Initialize or continue a Tutor conversation."""
    runtime_session_id = context.session_id
    if not runtime_session_id:
        raise ValueError("AgentCore did not provide a runtime session ID")

    config = {
        "configurable": {
            "thread_id": runtime_session_id,
        }
    }
    payload_kind = payload.get("kind")

    if payload_kind == "initialize":
        story_states = {
            int(turn): state for turn, state in payload["story_states"].items()
        }
        graph_input = {
            "story_states": story_states,
            "current_story_state": 1,
            "story_complete": False,
            "scenario": payload["scenario"],
            "ending": payload.get("ending", ""),
            "fallback_context": None,
            "fallback_attempts": 0,
        }
    elif payload_kind == "continue":
        message = payload.get("message")
        if not isinstance(message, str) or not message.strip():
            raise ValueError("A non-empty continuation message is required")
        graph_input = {
            "messages": [HumanMessage(content=message)],
        }
    else:
        raise ValueError(f"Unsupported Tutor payload kind: {payload_kind}")

    response = graph.invoke(graph_input, config=config)
    response_review = response.get("response_review")
    return TutorResponse(
        message=response["translation"].translation,
        message_en=response["messages_english"][-1].content,
        hints=[hint.model_dump(mode="json") for hint in response["translation"].hints],
        current_story_state=response["current_story_state"],
        total_story_states=len(response["story_states"]),
        story_complete=response["story_complete"],
        response_review=(
            response_review.model_dump(mode="json")
            if response_review is not None
            else None
        ),
    ).model_dump(mode="json")


if __name__ == "__main__":
    app.run()
