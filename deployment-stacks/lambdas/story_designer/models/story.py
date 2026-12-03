"""Models describing where and when a generated story is stored."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from config.settings import STORY_TIMEZONE


@dataclass(frozen=True)
class StoryRecord:
    """Identity and storage location of one generated story."""

    story_id: str
    created_at: str
    local_date: str

    @property
    def story_pk(self) -> str:
        """DynamoDB partition key of the story."""
        return f"STORY#{self.story_id}"

    @property
    def story_object_path(self) -> str:
        """S3 key of the story states, filed by the learner's local day."""
        return f"{self.local_date}/{self.story_id}.json"

    @classmethod
    def new(cls, now: datetime | None = None) -> StoryRecord:
        """Create a record for a story generated at *now* (UTC)."""
        now = now or datetime.now(timezone.utc)
        return cls(
            story_id=uuid.uuid4().hex,
            created_at=now.isoformat(timespec="milliseconds").replace(
                "+00:00", "Z"
            ),
            local_date=now.astimezone(STORY_TIMEZONE).date().isoformat(),
        )
