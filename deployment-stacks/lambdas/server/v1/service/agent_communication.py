"""Service layer for the agent communication."""

from dataclasses import dataclass
from datetime import date
import json
import logging
import os
import uuid
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

from exceptions import (
    AgentInvocationError,
    SessionRegistryError,
    StoryNotFoundError,
)
from v1.models.agent_comms import PromptRequest
from v1.service.agent_runtimes import Runtime
from v1.service.session_registry import SessionRegistry

logger = logging.getLogger(__name__)
DATE_INDEX_NAME = "DateIndex"


@dataclass(frozen=True)
class DailySessionResult:
    """Public session identifier and the Tutor runtime response."""

    session_id: str
    tutor_response: dict[str, Any]


class AgentCommunicationService:
    """Service class for handling agent communication logic."""

    def __init__(self):
        self.agentcore_client = boto3.client(
            "bedrock-agentcore", region_name="eu-central-1"
        )
        self.dynamodb_resource = boto3.resource("dynamodb", region_name="eu-central-1")
        self.s3_client = boto3.client("s3", region_name="eu-central-1")
        self.tutor_agent_runtime = Runtime(os.getenv("TUTOR_AGENT_RUNTIME_ARN"))
        self.session_registry = SessionRegistry(
            table=self.dynamodb_resource.Table(
                os.environ["TUTOR_SESSION_TABLE_NAME"]
            )
        )

    def get_story_data(self, story: dict[str, Any]) -> dict[str, Any]:
        """Return a story's scenario and states loaded from S3."""
        story_object_path = story["story_object_path"]
        response = self.s3_client.get_object(
            Bucket=os.environ["STORY_DESIGNER_BUCKET_NAME"],
            Key=story_object_path,
        )
        story_states = json.loads(response["Body"].read().decode("utf-8"))

        return {
            "scenario": story["scenario"],
            "story_states": story_states,
        }

    def get_daily_story(self, story_date: date) -> dict[str, Any] | None:
        """Get the first story created on the requested date."""
        date_text = story_date.isoformat()
        start_sort_key = f"{date_text}T00:00:00.000Z#"
        end_sort_key = f"{date_text}T23:59:59.999Z#\uffff"

        table = self.dynamodb_resource.Table(os.environ["STORY_DESIGNER_TABLE_NAME"])
        response = table.query(
            IndexName=DATE_INDEX_NAME,
            KeyConditionExpression=(
                Key("date_index_pk").eq(f"MONTH#{story_date:%Y-%m}")
                & Key("date_index_sk").between(start_sort_key, end_sort_key)
            ),
            Limit=1,
            ScanIndexForward=True,
        )

        index_items = response.get("Items", [])
        index_item = index_items[0] if index_items else None
        story = None
        if index_item is not None:
            story = table.get_item(
                Key={"PK": f"STORY#{index_item['id']}", "SK": "META"}
            ).get("Item")

        return story

    def initialize_daily(
        self,
        *,
        story_date: date,
        user_sub: str,
    ) -> DailySessionResult:
        """Create and initialize a daily Tutor session for an authenticated user."""
        story = self.get_daily_story(story_date)
        if story is None:
            raise StoryNotFoundError(
                f"No daily story exists for {story_date.isoformat()}"
            )

        story_data = self.get_story_data(story)
        session_id = uuid.uuid4().hex
        runtime_session_id = f"daily-{uuid.uuid4().hex}"
        story_id = story.get("id")

        self.session_registry.create_session(
            user_sub=user_sub,
            session_id=session_id,
            runtime_session_id=runtime_session_id,
            story_id=str(story_id) if story_id is not None else None,
        )

        try:
            tutor_response = self._invoke_tutor_agent(
                payload={"kind": "initialize", **story_data},
                runtime_session_id=runtime_session_id,
            )
        except Exception as error:
            try:
                self.session_registry.fail_session(
                    user_sub=user_sub,
                    session_id=session_id,
                    reason=str(error),
                )
            except SessionRegistryError:
                logger.exception(
                    "Failed to record Tutor session initialization failure"
                )
            raise

        self.session_registry.activate_session(
            user_sub=user_sub,
            session_id=session_id,
        )
        return DailySessionResult(
            session_id=session_id,
            tutor_response=tutor_response,
        )

    def continue_daily(
        self,
        *,
        user_sub: str,
        session_id: str,
        message: str,
    ) -> DailySessionResult:
        """Continue an active daily Tutor session owned by an authenticated user."""
        session = self.session_registry.get_active_session(
            user_sub=user_sub,
            session_id=session_id,
        )
        tutor_response = self._invoke_tutor_agent(
            payload={"kind": "continue", "message": message},
            runtime_session_id=session["runtime_session_id"],
        )
        self.session_registry.touch_session(
            user_sub=user_sub,
            session_id=session_id,
        )
        return DailySessionResult(
            session_id=session_id,
            tutor_response=tutor_response,
        )

    def _invoke_tutor_agent(
        self,
        *,
        payload: dict[str, Any],
        runtime_session_id: str,
    ) -> dict[str, Any]:
        """Invoke the Tutor runtime using a server-owned runtime session ID."""
        payload_json = json.dumps(payload)

        logger.info(
            "Invoking Tutor runtime with session ID %s",
            runtime_session_id,
        )
        try:
            response = self.agentcore_client.invoke_agent_runtime(
                agentRuntimeArn=self.tutor_agent_runtime.runtime_arn,
                runtimeSessionId=runtime_session_id,
                payload=payload_json,
                qualifier="DEFAULT",
            )
            logger.info(
                "Received Tutor runtime response for session ID %s",
                runtime_session_id,
            )
            return json.loads(response["response"].read())
        except Exception as e:
            logger.error(
                "Error invoking Tutor runtime for session ID %s: %s",
                runtime_session_id,
                str(e),
            )
            raise AgentInvocationError("Failed to invoke Tutor runtime") from e

    def invoke_agent(self, agent_runtime: Runtime, request: PromptRequest) -> dict:
        """Invoke the specified agent runtime with the given prompt request

        Args:
            agent_runtime: The agent runtime to invoke
            request: The prompt request containing message and session ID
        Returns:
            AgentResponse: The response from the agent runtime

        Raises:
            AgentInvocationError: If there is an error invoking the agent runtime
        """

        payload = json.dumps({"prompt": request.message})
        session_id = f"session_{request.sessionId}"

        logger.info(
            "Invoking agent runtime %s with session ID %s",
            agent_runtime.agent_type,
            session_id,
        )
        try:
            response = self.agentcore_client.invoke_agent_runtime(
                agentRuntimeArn=agent_runtime.runtime_arn,
                runtimeSessionId=session_id,
                payload=payload,
                qualifier="DEFAULT",  # Optional
            )

            logger.info(
                "Received response from agent runtime %s for session ID %s",
                agent_runtime.agent_type,
                session_id,
            )
            return response
        except Exception as e:
            logger.error(
                "Error invoking agent runtime %s for session ID %s: %s",
                agent_runtime.agent_type,
                session_id,
                str(e),
            )
            raise AgentInvocationError(
                f"Failed to invoke agent runtime {agent_runtime.agent_type}"
            ) from e


def agent_communication_service() -> AgentCommunicationService:
    """Dependency injector for AgentCommunicationService"""
    return AgentCommunicationService()
