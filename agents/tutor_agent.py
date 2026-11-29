"""Tutor agent entrypoint."""

import json
import os

import boto3
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from langchain_core.messages import HumanMessage
from sanora_contracts import TutorResponse, TutorReviewResponse, TutorTurnConflict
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


def _tutor_response(response: dict) -> dict:
    """Return the story message produced by an `initialize` or `advance` run."""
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


def _conflict(conflict: str, detail: str) -> dict:
    return TutorTurnConflict(conflict=conflict, detail=detail).model_dump(mode="json")


@app.entrypoint
def invoke(payload: dict, context) -> dict:
    """Initialize a Tutor conversation or run one step of a learner turn.

    A learner turn has two steps so the review can be shown before the story
    continues:

    - `continue` reviews the learner's message and returns `TutorReviewResponse`.
    - `advance` continues the story in response to that message and returns
      `TutorResponse`.

    A step that does not fit the conversation returns `TutorTurnConflict`.
    """
    runtime_session_id = context.session_id
    if not runtime_session_id:
        raise ValueError("AgentCore did not provide a runtime session ID")

    config = {
        "configurable": {
            "thread_id": runtime_session_id,
        }
    }
    payload_kind = payload.get("kind")

    if payload_kind == "continue":
        message = payload.get("message")
        if not isinstance(message, str) or not message.strip():
            raise ValueError("A non-empty continuation message is required")
        if graph.get_state(config).values.get("pending_advance", False):
            return _conflict(
                "advance_pending",
                "The previous message must be advanced before sending a new one",
            )

        response = graph.invoke(
            {"messages": [HumanMessage(content=message)]}, config=config
        )
        return TutorReviewResponse(
            response_review=response["response_review"].model_dump(mode="json"),
        ).model_dump(mode="json")

    if payload_kind == "advance":
        if not graph.get_state(config).values.get("pending_advance", False):
            return _conflict(
                "nothing_to_advance",
                "There is no reviewed message waiting to be advanced",
            )

        # A run needs an input to start; the routing reads the existing
        # `pending_advance` flag, so restating it starts the advance step.
        response = graph.invoke({"pending_advance": True}, config=config)
        return _tutor_response(response)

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
            "pending_advance": False,
        }
        return _tutor_response(graph.invoke(graph_input, config=config))

    raise ValueError(f"Unsupported Tutor payload kind: {payload_kind}")


if __name__ == "__main__":
    app.run()
