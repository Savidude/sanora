"""Persistence of generated stories in DynamoDB and S3."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from sanora_contracts import StoryDesignerResponse

from config.settings import (
    DATE_INDEX_NAME,
    RECENT_SCENARIO_COUNT,
    STORY_TIMEZONE,
    story_bucket_name,
    story_table_name,
)
from models.story import StoryRecord

logger = logging.getLogger(__name__)


class StoryRepository:
    """Read and write stories, their states and grammar concept indexes."""

    def __init__(
        self,
        *,
        story_table: Any | None = None,
        s3_client: Any | None = None,
        bucket_name: str | None = None,
    ) -> None:
        self.story_table = (
            story_table
            if story_table is not None
            else boto3.resource("dynamodb").Table(story_table_name())
        )
        self.s3_client = s3_client or boto3.client("s3")
        self.bucket_name = bucket_name or story_bucket_name()

    def recent_scenarios(
        self,
        limit: int = RECENT_SCENARIO_COUNT,
        today: date | None = None,
    ) -> list[str]:
        """Return the most recent stored story openings, newest first.

        Used only as negative examples, so any failure yields an empty list
        rather than blocking the daily story.
        """
        try:
            today = today or datetime.now(STORY_TIMEZONE).date()
            story_ids = self._recent_story_ids(limit, today)
            scenarios = []
            for story_id in story_ids:
                item = self.story_table.get_item(
                    Key={"PK": f"STORY#{story_id}", "SK": "META"},
                    ProjectionExpression="scenario",
                ).get("Item")
                if item and item.get("scenario"):
                    scenarios.append(str(item["scenario"]))
            return scenarios
        except Exception:  # noqa: BLE001 - best effort only
            logger.exception("Could not load recent scenarios")
            return []

    def save(self, story: StoryDesignerResponse, record: StoryRecord) -> None:
        """Store the story states in S3 and the story metadata in DynamoDB."""
        self._put_story_states(story, record)
        self._put_story_items(story, record)

    def _recent_story_ids(self, limit: int, today: date) -> list[str]:
        previous_month = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        story_ids: list[str] = []
        for month in (today.strftime("%Y-%m"), previous_month):
            response = self.story_table.query(
                IndexName=DATE_INDEX_NAME,
                KeyConditionExpression=Key("date_index_pk").eq(f"MONTH#{month}"),
                ScanIndexForward=False,
                Limit=limit - len(story_ids),
            )
            story_ids.extend(str(item["id"]) for item in response.get("Items", []))
            if len(story_ids) >= limit:
                break
        return story_ids

    def _put_story_states(
        self, story: StoryDesignerResponse, record: StoryRecord
    ) -> None:
        story_states = story.model_dump(mode="json")["story_states"]
        self.s3_client.put_object(
            Bucket=self.bucket_name,
            Key=record.story_object_path,
            Body=json.dumps(story_states).encode("utf-8"),
            ContentType="application/json",
        )

    def _put_story_items(
        self, story: StoryDesignerResponse, record: StoryRecord
    ) -> None:
        with self.story_table.batch_writer() as batch:
            batch.put_item(Item=self._story_item(story, record))
            for item in self._concept_items(story, record):
                batch.put_item(Item=item)

    @staticmethod
    def _story_item(story: StoryDesignerResponse, record: StoryRecord) -> dict:
        item = story.model_dump(
            mode="json",
            exclude={"story_states", "grammar_progress"},
        )
        item.update(
            {
                "PK": record.story_pk,
                "SK": "META",
                "entity_type": "STORY",
                "id": record.story_id,
                "created_at": record.created_at,
                "total_story_states": len(story.story_states),
                "date_index_pk": f"MONTH#{record.local_date[:7]}",
                "date_index_sk": f"{record.created_at}#{record.story_id}",
                "story_object_path": record.story_object_path,
            }
        )
        return item

    @staticmethod
    def _concept_items(
        story: StoryDesignerResponse, record: StoryRecord
    ) -> list[dict]:
        items = []
        for concept in story.grammar_progress:
            item = {
                "PK": record.story_pk,
                "SK": f"CONCEPT#{concept.grammar_concept_code}",
                "entity_type": "GRAMMAR_CONCEPT",
                "story_id": record.story_id,
                "grammar_concept_code": concept.grammar_concept_code,
                "identified": concept.identified,
                "created_at": record.created_at,
                "story_object_path": record.story_object_path,
            }
            if concept.identified:
                item.update(
                    {
                        "concept_index_pk": (
                            f"IDENTIFIED#{concept.grammar_concept_code}"
                        ),
                        "concept_index_sk": f"{record.created_at}#{record.story_id}",
                    }
                )
            items.append(item)
        return items
