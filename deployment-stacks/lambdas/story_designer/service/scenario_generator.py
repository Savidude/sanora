"""Generate a short, simple-English story opening with a Bedrock model."""

from __future__ import annotations

import logging
import random
import re
from typing import Any

import boto3
from botocore.config import Config

from config.settings import SCENARIO_MODEL_ID
from exceptions import ScenarioGenerationError
from service import scenario_prompts as prompts

logger = logging.getLogger(__name__)

# Attempts at getting an opening that is written to the reader as "you".
MAX_ATTEMPTS = 3
_SECOND_PERSON = re.compile(r"\byou(?:r|rs|rself)?\b", re.IGNORECASE)


class ScenarioGenerator:
    """Build a varied scenario prompt and ask Bedrock for a story opening."""

    def __init__(
        self,
        *,
        bedrock_client: Any | None = None,
        model_id: str = SCENARIO_MODEL_ID,
        rng: random.Random | None = None,
    ) -> None:
        self.bedrock_client = bedrock_client or boto3.client(
            "bedrock-runtime",
            config=Config(
                connect_timeout=10,
                read_timeout=60,
                retries={"mode": "standard", "max_attempts": 3},
            ),
        )
        self.model_id = model_id
        self.rng = rng or random.Random()

    def build_prompt(self, recent_scenarios: list[str]) -> str:
        """Sample story ingredients and build the user prompt."""
        recent = ""
        if recent_scenarios:
            listed = "\n".join(f"- {scenario}" for scenario in recent_scenarios)
            recent = prompts.RECENT_SCENARIOS_PROMPT.format(listed=listed)
        return prompts.USER_PROMPT.format(
            genre=self.rng.choice(prompts.GENRES),
            setting=self.rng.choice(prompts.SETTINGS),
            protagonist=self.rng.choice(prompts.PROTAGONISTS),
            hook=self.rng.choice(prompts.HOOKS),
            style=self.rng.choice(prompts.OPENING_STYLES),
            recent=recent,
        )

    def generate(self, recent_scenarios: list[str]) -> str:
        """Return a new story opening that differs from *recent_scenarios*.

        The opening must talk to the reader as "you". If the model writes it in the third
        person, it is asked again; after MAX_ATTEMPTS the last opening is used anyway.
        """
        user_prompt = self.build_prompt(recent_scenarios)
        logger.info("Scenario prompt: %s", user_prompt)
        scenario = ""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            scenario = self._converse(user_prompt)
            if _SECOND_PERSON.search(scenario):
                return scenario
            logger.warning(
                "Scenario is not written as 'you' (attempt %d): %s", attempt, scenario
            )
        return scenario

    def _converse(self, user_prompt: str) -> str:
        response = self.bedrock_client.converse(
            modelId=self.model_id,
            system=[{"text": prompts.SYSTEM_PROMPT}],
            messages=[{"role": "user", "content": [{"text": user_prompt}]}],
            inferenceConfig={"maxTokens": 150, "temperature": 0.9},
        )
        blocks = response["output"]["message"]["content"]
        scenario = "".join(block.get("text", "") for block in blocks).strip()
        if not scenario:
            raise ScenarioGenerationError("Bedrock returned an empty story scenario")
        return scenario
