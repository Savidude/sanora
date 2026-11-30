"""Lambda handler for invoking the StoryDesigner AgentCore runtime."""

import json
import os
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import boto3
from botocore.config import Config
from sanora_contracts import StoryDesignerResponse


agentcore_client = boto3.client(
    "bedrock-agentcore",
    config=Config(
        connect_timeout=10,
        read_timeout=540,
        retries={"mode": "standard", "total_max_attempts": 1},
    ),
)
bedrock_runtime_client = boto3.client(
    "bedrock-runtime",
    config=Config(
        connect_timeout=10,
        read_timeout=60,
        retries={"mode": "standard", "max_attempts": 3},
    ),
)
s3_client = boto3.client("s3")
dynamodb_resource = boto3.resource("dynamodb")

# Stories are filed by the learner's calendar day, not the UTC day.
STORY_TIMEZONE = ZoneInfo("Europe/Helsinki")

SCENARIO_MODEL_ID = os.environ.get(
    "SCENARIO_MODEL_ID", "eu.amazon.nova-2-lite-v1:0"
)
SCENARIO_SYSTEM_PROMPT = (
    "You write story openings for language learners. Reply with ONLY the "
    "opening scene: at most 2 short sentences and under 30 words in total, "
    "in simple English (everyday words, no long clauses), that makes the "
    "reader curious about what happens next. No title, no quotes, no preamble."
)
SCENARIO_USER_PROMPT = (
    "Write a compelling opening scene for a new story. Pick an unexpected "
    "setting and situation. Variation seed: {seed}"
)


def _generate_scenario() -> str:
    """Ask a Bedrock model for a short, simple-English story opening."""
    response = bedrock_runtime_client.converse(
        modelId=SCENARIO_MODEL_ID,
        system=[{"text": SCENARIO_SYSTEM_PROMPT}],
        messages=[
            {
                "role": "user",
                "content": [
                    {"text": SCENARIO_USER_PROMPT.format(seed=uuid.uuid4().hex[:8])}
                ],
            }
        ],
        inferenceConfig={"maxTokens": 150, "temperature": 1.0},
    )
    blocks = response["output"]["message"]["content"]
    scenario = "".join(block.get("text", "") for block in blocks).strip()
    if not scenario:
        raise RuntimeError("Bedrock returned an empty story scenario")
    return scenario


def _store_story_response(
    response_data: StoryDesignerResponse,
    story_id: str,
    created_at: str,
    local_date: str,
    story_object_path: str,
) -> None:
    """Store a story response and its identified grammar concept indexes."""
    story_pk = f"STORY#{story_id}"

    story_item = response_data.model_dump(
        mode="json",
        exclude={"story_states", "grammar_progress"},
    )
    story_item.update(
        {
            "PK": story_pk,
            "SK": "META",
            "entity_type": "STORY",
            "id": story_id,
            "created_at": created_at,
            "total_story_states": len(response_data.story_states),
            "date_index_pk": f"MONTH#{local_date[:7]}",
            "date_index_sk": f"{created_at}#{story_id}",
        }
    )
    story_item["story_object_path"] = story_object_path

    table = dynamodb_resource.Table(os.environ["STORY_DESIGNER_TABLE_NAME"])
    with table.batch_writer() as batch:
        batch.put_item(Item=story_item)

        for grammar_concept in response_data.grammar_progress:
            concept_item = {
                "PK": story_pk,
                "SK": f"CONCEPT#{grammar_concept.grammar_concept_code}",
                "entity_type": "GRAMMAR_CONCEPT",
                "story_id": story_id,
                "grammar_concept_code": grammar_concept.grammar_concept_code,
                "identified": grammar_concept.identified,
                "created_at": created_at,
                "story_object_path": story_object_path,
            }
            if grammar_concept.identified:
                concept_item.update(
                    {
                        "concept_index_pk": (
                            f"IDENTIFIED#{grammar_concept.grammar_concept_code}"
                        ),
                        "concept_index_sk": f"{created_at}#{story_id}",
                    }
                )
            batch.put_item(Item=concept_item)


def handler(event: dict, context: object) -> dict:
    """Generate a scenario, invoke the StoryDesigner runtime, and store the story."""
    prompt = _generate_scenario()

    response = agentcore_client.invoke_agent_runtime(
        agentRuntimeArn=os.environ["STORY_DESIGNER_RUNTIME_ARN"],
        runtimeSessionId=f"story-designer-{uuid.uuid4().hex}",
        payload=json.dumps({"prompt": prompt}),
        qualifier="DEFAULT",
    )

    response_body = response["response"].read()
    response_data = StoryDesignerResponse.model_validate(json.loads(response_body))
    story_id = str(uuid.uuid4().hex)
    now = datetime.now(timezone.utc)
    created_at = now.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    local_date = now.astimezone(STORY_TIMEZONE).date().isoformat()
    story_object_path = f"{local_date}/{story_id}.json"
    story_states = response_data.model_dump(mode="json")["story_states"]

    s3_client.put_object(
        Bucket=os.environ["STORY_DESIGNER_BUCKET_NAME"],
        Key=story_object_path,
        Body=json.dumps(story_states).encode("utf-8"),
        ContentType="application/json",
    )
    _store_story_response(
        response_data,
        story_id,
        created_at,
        local_date,
        story_object_path,
    )

    return response_data.model_dump(mode="json")
