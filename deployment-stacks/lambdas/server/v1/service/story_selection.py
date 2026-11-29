"""DynamoDB access for the authenticated story-selection calendar."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

from exceptions import StorySelectionError
from v1.models.story_selection import StoryGrammarConcept, StorySelection

DATE_INDEX_NAME = "DateIndex"
ACTIVE_STATUS = "active"
COMPLETE_STATUS = "complete"
CONCEPT_SK_PREFIX = "CONCEPT#"
VISIBLE_STATUSES ={ACTIVE_STATUS, COMPLETE_STATUS}


class StorySelectionService:
    """Read monthly stories and their progress for one authenticated user."""

    def __init__(
        self,
        *,
        story_table: Any | None = None,
        session_table: Any | None = None,
    ) -> None:
        if story_table is None or session_table is None:
            dynamodb_resource = boto3.resource(
                "dynamodb", region_name="eu-central-1"
            )
        else:
            dynamodb_resource = None

        self.story_table = (
            story_table
            if story_table is not None
            else dynamodb_resource.Table(os.environ["STORY_DESIGNER_TABLE_NAME"])
        )
        self.session_table = (
            session_table
            if session_table is not None
            else dynamodb_resource.Table(os.environ["TUTOR_SESSION_TABLE_NAME"])
        )

    def get_stories_for_month(
        self,
        *,
        month: str,
        user_sub: str,
    ) -> list[StorySelection]:
        """Return all stories in *month* with the user's progress."""
        validated_month = self._validate_month(month)
        stories = self._get_stories_for_month(validated_month)
        story_ids = {
            str(story["id"])
            for story in stories
            if story.get("id") is not None
        }
        sessions = self._get_latest_sessions(user_sub, story_ids)
        concepts = self._get_grammar_concepts(story_ids)

        return [
            self._build_story_selection(
                story,
                sessions.get(str(story.get("id"))),
                concepts.get(str(story.get("id")), []),
            )
            for story in stories
        ]

    @staticmethod
    def _validate_month(month: str) -> str:
        """Validate and return a month in the canonical ``YYYY-MM`` format."""
        if len(month) != 7 or month[4] != "-":
            raise ValueError("month must be in YYYY-MM format")

        try:
            parsed_month = datetime.strptime(month, "%Y-%m")
        except ValueError as error:
            raise ValueError("month must be in YYYY-MM format") from error

        if parsed_month.strftime("%Y-%m") != month:
            raise ValueError("month must be in YYYY-MM format")

        return month

    def _get_stories_for_month(self, month: str) -> list[dict[str, Any]]:
        """Return complete story metadata for a month in index order."""
        try:
            index_items = self._query_all(
                self.story_table,
                IndexName=DATE_INDEX_NAME,
                KeyConditionExpression=Key("date_index_pk").eq(
                    f"MONTH#{month}"
                ),
                ScanIndexForward=True,
            )

            stories: list[dict[str, Any]] = []
            seen_story_ids: set[str] = set()
            for index_item in index_items:
                story_id = index_item.get("id")
                if story_id is None:
                    continue

                story_id = str(story_id)
                if story_id in seen_story_ids:
                    continue
                seen_story_ids.add(story_id)

                response = self.story_table.get_item(
                    Key={"PK": f"STORY#{story_id}", "SK": "META"}
                )
                story = response.get("Item")
                if story is not None:
                    stories.append(story)

            return stories
        except Exception as error:
            raise StorySelectionError(
                "Failed to query stories for the requested month"
            ) from error

    def _get_grammar_concepts(
        self,
        story_ids: set[str],
    ) -> dict[str, list[StoryGrammarConcept]]:
        """Return the grammar concepts stored for each story."""
        concepts: dict[str, list[StoryGrammarConcept]] = {}
        try:
            for story_id in story_ids:
                items = self._query_all(
                    self.story_table,
                    KeyConditionExpression=Key("PK").eq(f"STORY#{story_id}")
                    & Key("SK").begins_with(CONCEPT_SK_PREFIX),
                )
                concepts[story_id] = [
                    StoryGrammarConcept(
                        grammar_concept_code=str(item["grammar_concept_code"]),
                        identified=bool(item.get("identified", False)),
                    )
                    for item in items
                    if item.get("grammar_concept_code") is not None
                ]
        except Exception as error:
            raise StorySelectionError(
                "Failed to query grammar concepts for the stories"
            ) from error

        return concepts

    def _get_latest_sessions(
        self,
        user_sub: str,
        story_ids: set[str],
    ) -> dict[str, dict[str, Any]]:
        """Return the preferred session for each requested story."""
        if not story_ids:
            return {}

        try:
            session_items = self._query_all(
                self.session_table,
                KeyConditionExpression=Key("PK").eq(f"USER#{user_sub}"),
            )
        except Exception as error:
            raise StorySelectionError(
                "Failed to query the user's story progress"
            ) from error

        latest_sessions: dict[str, dict[str, Any]] = {}
        for session in session_items:
            story_id = session.get("story_id")
            if story_id is None:
                continue

            story_id = str(story_id)
            if story_id not in story_ids:
                continue

            current_session = latest_sessions.get(story_id)
            if current_session is None or self._should_replace_session(
                session, current_session
            ):
                latest_sessions[story_id] = session

        return latest_sessions

    @classmethod
    def _should_replace_session(
        cls,
        session: dict[str, Any],
        current_session: dict[str, Any],
    ) -> bool:
        """Prefer completed sessions, then use recency for equal states."""
        session_is_complete = session.get("status") == COMPLETE_STATUS
        current_is_complete = current_session.get("status") == COMPLETE_STATUS

        if session_is_complete != current_is_complete:
            return session_is_complete

        return cls._session_sort_key(session) > cls._session_sort_key(
            current_session
        )

    @staticmethod
    def _session_sort_key(session: dict[str, Any]) -> tuple[str, str]:
        """Return a deterministic ordering key for duplicate story sessions."""
        return (
            str(session.get("created_at", "")),
            str(session.get("SK", "")),
        )

    @staticmethod
    def _query_all(table: Any, **query_kwargs: Any) -> list[dict[str, Any]]:
        """Query all DynamoDB pages for the supplied key condition."""
        items: list[dict[str, Any]] = []
        request = dict(query_kwargs)

        while True:
            response = table.query(**request)
            items.extend(response.get("Items", []))

            last_evaluated_key = response.get("LastEvaluatedKey")
            if not last_evaluated_key:
                return items

            request["ExclusiveStartKey"] = last_evaluated_key

    @staticmethod
    def _build_story_selection(
        story: dict[str, Any],
        session: dict[str, Any] | None,
        grammar_concepts: list[StoryGrammarConcept] | None = None,
    ) -> StorySelection:
        """Combine story metadata with normalized session progress."""
        status = (
            session.get("status") if session is not None else None
        )
        normalized_status = (
            status if status in VISIBLE_STATUSES else "inactive"
        )

        current_story_state = (
            session.get("current_story_state") if session is not None else None
        )
        if current_story_state is not None:
            try:
                current_story_state = int(current_story_state)
            except (TypeError, ValueError):
                current_story_state = None

        return StorySelection(
            id=str(story["id"]),
            created_at=str(story["created_at"]),
            scenario=str(story.get("scenario", "")),
            title=str(story.get("title", "")),
            total_story_states=int(story.get("total_story_states", 0)),
            story_object_path=str(
                story.get("story_object_path")
                or story.get("s3_object_path", "")
            ),
            status=normalized_status,
            current_story_state=current_story_state,
            session_id=(
                str(session["session_id"])
                if session is not None and session.get("session_id")
                else None
            ),
            grammar_concepts=grammar_concepts or [],
        )


def story_selection_service() -> StorySelectionService:
    """Dependency injector for ``StorySelectionService``."""
    return StorySelectionService()
