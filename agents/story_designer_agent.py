"""Story designer agent entrypoint."""

import json
import os

import boto3
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from sanora_contracts import StoryDesignerResponse
from story_designer.graph import graph

app = BedrockAgentCoreApp()


def _load_api_key(env_name: str, label: str) -> None:
    """Load an API key from Secrets Manager for the AgentCore runtime.

    Local development can continue to provide the key directly. In AWS,
    only the secret ARN is configured as an environment variable; the secret
    value is fetched using the runtime execution role.
    """
    secret_arn = os.getenv(f"{env_name}_SECRET_ARN")
    if not secret_arn or os.getenv(env_name):
        return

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
    os.environ[env_name] = api_key


_load_api_key("GEMINI_API_KEY", "Gemini API key")
_load_api_key("ANTHROPIC_API_KEY", "Anthropic API key")


def _character_names(story_facts) -> list[str]:
    """Return the cast's names in order of appearance, without blanks or duplicates."""
    if story_facts is None:
        return []
    return list(
        dict.fromkeys(m.name.strip() for m in story_facts.cast if m.name.strip())
    )


@app.entrypoint
def invoke(payload: dict) -> dict:
    """Invoke the story designer agent."""
    prompt = payload.get("prompt", "").strip()
    if not prompt:
        raise ValueError("payload.prompt is required")
    result = graph.invoke(
        {
            "story_opening": prompt,
        }
    )
    progress = result.get("progress")
    response = StoryDesignerResponse(
        scenario=result.get("story_opening", ""),
        title=result.get("title", ""),
        ending=result.get("ending", ""),
        story_states=result.get("turn_summaries") or {},
        grammar_progress=(
            progress.model_dump(mode="json").get("grammar_concept_progress", [])
            if progress
            else []
        ),
        characters=_character_names(result.get("story_facts")),
    )
    return response.model_dump(mode="json")


if __name__ == "__main__":
    app.run()
