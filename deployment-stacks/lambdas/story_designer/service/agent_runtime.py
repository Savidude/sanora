"""Invoke the StoryDesigner agent deployed on Bedrock AgentCore."""

from __future__ import annotations

import json
import uuid
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError
from sanora_contracts import StoryDesignerResponse

from config.settings import story_designer_runtime_arn
from exceptions import AgentInvocationError


class StoryDesignerRuntime:
    """Client for the StoryDesigner AgentCore runtime."""

    def __init__(
        self,
        *,
        agentcore_client: Any | None = None,
        runtime_arn: str | None = None,
    ) -> None:
        self.agentcore_client = agentcore_client or boto3.client(
            "bedrock-agentcore",
            config=Config(
                connect_timeout=10,
                read_timeout=540,
                retries={"mode": "standard", "total_max_attempts": 1},
            ),
        )
        self.runtime_arn = runtime_arn or story_designer_runtime_arn()

    def design_story(self, scenario: str) -> StoryDesignerResponse:
        """Ask the agent to design a full story from *scenario*."""
        try:
            response = self.agentcore_client.invoke_agent_runtime(
                agentRuntimeArn=self.runtime_arn,
                runtimeSessionId=f"story-designer-{uuid.uuid4().hex}",
                payload=json.dumps({"prompt": scenario}),
                qualifier="DEFAULT",
            )
            response_body = response["response"].read()
            return StoryDesignerResponse.model_validate(json.loads(response_body))
        except (BotoCoreError, ClientError) as error:
            raise AgentInvocationError(
                f"Failed to invoke the StoryDesigner runtime: {error}"
            ) from error
        except (json.JSONDecodeError, ValidationError) as error:
            raise AgentInvocationError(
                f"The StoryDesigner runtime returned an invalid response: {error}"
            ) from error
