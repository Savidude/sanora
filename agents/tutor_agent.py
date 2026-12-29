"""Tutor agent entrypoint."""

import json
import logging
import os
import threading

import boto3
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from langchain_core.messages import HumanMessage
from sanora_contracts import TutorResponse, TutorReviewResponse, TutorTurnConflict
from tutor.graph import graph
from tutor.names import localize_story

app = BedrockAgentCoreApp()


def _read_secret_value(secret_arn: str, env_name: str, label: str) -> str:
    """Read a plaintext or JSON secret from Secrets Manager.

    A JSON secret may hold the value under `env_name` or `api_key`.
    """
    client = boto3.client("secretsmanager")
    response = client.get_secret_value(SecretId=secret_arn)
    secret_string = response.get("SecretString")
    if not secret_string:
        raise RuntimeError(f"The {label} secret has no SecretString value")

    try:
        secret_value = json.loads(secret_string)
    except json.JSONDecodeError:
        api_key = secret_string
    else:
        if not isinstance(secret_value, dict):
            raise RuntimeError(
                f"The {label} secret must contain plaintext or a JSON object"
            )
        api_key = secret_value.get(env_name) or secret_value.get("api_key")

    if not api_key:
        raise RuntimeError(f"The {label} secret must contain {env_name} or api_key")
    return api_key


def _load_gemini_api_key() -> None:
    """Load the Gemini API key from Secrets Manager for the AgentCore runtime.

    Local development can continue to provide GEMINI_API_KEY directly. In AWS,
    only the secret ARN is configured as an environment variable; the secret
    value is fetched using the runtime execution role.
    """
    secret_arn = os.getenv("GEMINI_API_KEY_SECRET_ARN")
    if not secret_arn or os.getenv("GEMINI_API_KEY"):
        return
    os.environ["GEMINI_API_KEY"] = _read_secret_value(
        secret_arn, "GEMINI_API_KEY", "Gemini API key"
    )


def _load_anthropic_api_key() -> None:
    """Load the Anthropic API key, in the same way as the Gemini key."""
    secret_arn = os.getenv("ANTHROPIC_API_KEY_SECRET_ARN")
    if not secret_arn or os.getenv("ANTHROPIC_API_KEY"):
        return
    os.environ["ANTHROPIC_API_KEY"] = _read_secret_value(
        secret_arn, "ANTHROPIC_API_KEY", "Anthropic API key"
    )


def _load_langsmith_api_key() -> None:
    """Load the LangSmith API key so node and model traces can be exported.

    Tracing is optional: without a secret ARN (or with an existing
    LANGSMITH_API_KEY, as in local development) nothing is fetched. A failure to
    fetch the key turns tracing off rather than stopping the tutor.
    LangGraph and LangChain trace every node and model call on their own once
    LANGSMITH_TRACING is true; no tracing code is needed in the nodes.
    """
    secret_arn = os.getenv("LANGSMITH_API_KEY_SECRET_ARN")
    if not secret_arn or os.getenv("LANGSMITH_API_KEY"):
        return
    try:
        os.environ["LANGSMITH_API_KEY"] = _read_secret_value(
            secret_arn, "LANGSMITH_API_KEY", "LangSmith API key"
        )
    except Exception:
        logging.getLogger(__name__).exception(
            "Could not load the LangSmith API key; tracing is disabled"
        )
        os.environ["LANGSMITH_TRACING"] = "false"


_load_gemini_api_key()
_load_anthropic_api_key()
_load_langsmith_api_key()


def _tutor_response(response: dict) -> dict:
    """Return the story message produced by an `initialize` or `advance` run."""
    response_review = response.get("response_review")
    # Missing when the session's latest message was written before annotations
    # existed; its Finnish then has the glosses inline.
    annotation = response.get("annotation")
    return TutorResponse(
        message=response["translation"].translation,
        message_en=response["messages_english"][-1].content,
        hints=(
            [hint.model_dump(mode="json") for hint in annotation.hints]
            if annotation is not None
            else []
        ),
        annotations=(
            [span.model_dump(mode="json") for span in annotation.spans]
            if annotation is not None
            else None
        ),
        current_story_state=response["current_story_state"],
        total_story_states=len(response["story_states"]),
        story_complete=response["story_complete"],
        response_review=(
            response_review.model_dump(mode="json")
            if response_review is not None
            else None
        ),
        message_score=response.get("message_score"),
    ).model_dump(mode="json")


def _conflict(conflict: str, detail: str) -> dict:
    return TutorTurnConflict(conflict=conflict, detail=detail).model_dump(mode="json")


# AgentCore routes every request for a runtime session to the same microVM, so a
# process-local lock is enough to stop two advance runs of one session overlapping.
_session_locks: dict[str, threading.Lock] = {}
_session_locks_guard = threading.Lock()


def _session_lock(runtime_session_id: str) -> threading.Lock:
    with _session_locks_guard:
        return _session_locks.setdefault(runtime_session_id, threading.Lock())


def _advance_stopped_partway(snapshot) -> bool:
    """Return whether the last run was an advance that stopped before finishing.

    A finished run leaves no steps to run. A stopped review run has only the
    reviewer left, and is not resumed by `advance`. This does not rely on
    `pending_advance`, because sessions saved by earlier versions cleared it
    before the story message was produced.
    """
    return bool(snapshot.next) and "reviewer" not in snapshot.next


def _advance(config: dict) -> dict:
    """Continue the story after the learner's reviewed message.

    `pending_advance` stays set from the review until the story message is
    produced. If an earlier advance run stopped partway (for example a model call
    failed), the saved graph still has steps left to run, and the run is resumed
    from the failed step. Starting over would re-run the state evaluator, which has
    already moved the story on.
    """
    snapshot = graph.get_state(config)
    if _advance_stopped_partway(snapshot):
        response = graph.invoke(None, config=config)
    elif not snapshot.values.get("pending_advance", False):
        return _conflict(
            "nothing_to_advance",
            "There is no reviewed message waiting to be advanced",
        )
    else:
        # A run needs an input to start; the routing reads the existing
        # `pending_advance` flag, so restating it starts the advance step.
        response = graph.invoke({"pending_advance": True}, config=config)
    return _tutor_response(response)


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
        snapshot = graph.get_state(config)
        if snapshot.values.get("pending_advance", False) or _advance_stopped_partway(
            snapshot
        ):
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
        session_lock = _session_lock(runtime_session_id)
        if not session_lock.acquire(blocking=False):
            return _conflict(
                "advance_in_progress",
                "The story is still advancing; try again shortly",
            )
        try:
            return _advance(config)
        finally:
            session_lock.release()

    if payload_kind == "initialize":
        story_states = {
            int(turn): state for turn, state in payload["story_states"].items()
        }
        # Give the story's people names common in the language being taught. Done
        # before the graph runs because the story states are written only once.
        story = localize_story(
            scenario=payload["scenario"],
            ending=payload.get("ending", ""),
            story_states=story_states,
            characters=payload.get("characters") or [],
        )
        graph_input = {
            "story_states": story.story_states,
            "current_story_state": 1,
            "story_complete": False,
            "scenario": story.scenario,
            "ending": story.ending,
            "name_map": story.name_map,
            "fallback_context": None,
            "fallback_attempts": 0,
            "pending_advance": False,
        }
        return _tutor_response(graph.invoke(graph_input, config=config))

    raise ValueError(f"Unsupported Tutor payload kind: {payload_kind}")


if __name__ == "__main__":
    app.run()
