"""Environment-driven settings for the StoryDesigner Lambda."""

import os
from zoneinfo import ZoneInfo

# Stories are filed by the learner's calendar day, not the UTC day.
STORY_TIMEZONE = ZoneInfo("Europe/Helsinki")

DATE_INDEX_NAME = "DateIndex"
RECENT_SCENARIO_COUNT = 14

SCENARIO_MODEL_ID = os.environ.get(
    "SCENARIO_MODEL_ID", "eu.amazon.nova-2-lite-v1:0"
)


def story_designer_runtime_arn() -> str:
    """ARN of the StoryDesigner AgentCore runtime."""
    return os.environ["STORY_DESIGNER_RUNTIME_ARN"]


def story_table_name() -> str:
    """Name of the DynamoDB table holding story metadata."""
    return os.environ["STORY_DESIGNER_TABLE_NAME"]


def story_bucket_name() -> str:
    """Name of the S3 bucket holding story states."""
    return os.environ["STORY_DESIGNER_BUCKET_NAME"]
