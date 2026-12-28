"""Service layer for the agent communication."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import json
import logging
import os
import uuid
from typing import Any
from zoneinfo import ZoneInfo

import boto3
from botocore.config import Config
from boto3.dynamodb.conditions import Key

from exceptions import (
    AgentInvocationError,
    ConversationHistoryError,
    NothingToClarifyError,
    SessionNotFoundError,
    SessionRegistryError,
    StoryNotFoundError,
    TurnConflictError,
)
from sanora_contracts import TutorTurnConflict
from v1.models.xp import XpAward
from v1.service.agent_runtimes import Runtime
from v1.service.clarifier import ClarificationContext, clarify
from v1.service.conversation_history import (
    TUTOR_ROLE,
    USER_ROLE,
    ConversationHistory,
    utc_now,
)
from v1.service.session_registry import SessionRegistry
from v1.service.story_audio import replay_until
from v1.service.xp.rules import effective_severity, is_unrelated, message_xp
from v1.service.xp.store import XpStore

logger = logging.getLogger(__name__)
DATE_INDEX_NAME = "DateIndex"
# Stories are filed by the learner's calendar day (matches the StoryDesigner).
STORY_TIMEZONE = ZoneInfo("Europe/Helsinki")


@dataclass(frozen=True)
class DailySessionResult:
    """Public session identifier and the Tutor runtime response."""

    session_id: str
    tutor_response: dict[str, Any]
    # Identifies the stored Tutor message for `/audio`; None if it was not stored.
    message_id: str | None = None
    # What the learner's message earned; None if there was none or awarding failed.
    xp: XpAward | None = None
    # Until when the finished story can be listened to; None if it cannot be.
    replay_until: datetime | None = None


@dataclass(frozen=True)
class DailyReviewResult:
    """Public session identifier and the Tutor's review of a learner message."""

    session_id: str
    review_response: dict[str, Any]
    # Identifies the stored message for `/clarify`; None if it was not stored.
    message_id: str | None = None


class AgentCommunicationService:
    """Service class for handling agent communication logic."""

    def __init__(self):
        self.agentcore_client = boto3.client(
            "bedrock-agentcore",
            region_name="eu-central-1",
            config=Config(read_timeout=100),
        )
        self.dynamodb_resource = boto3.resource("dynamodb", region_name="eu-central-1")
        self.s3_client = boto3.client("s3", region_name="eu-central-1")
        self.tutor_agent_runtime = Runtime(os.getenv("TUTOR_AGENT_RUNTIME_ARN"))
        self.session_registry = SessionRegistry(
            table=self.dynamodb_resource.Table(
                os.environ["TUTOR_SESSION_TABLE_NAME"]
            )
        )
        self.conversation_history = ConversationHistory(
            table=self.dynamodb_resource.Table(
                os.environ["CONVERSATION_HISTORY_TABLE_NAME"]
            )
        )
        self.xp_store = XpStore()

    def get_story_data(self, story: dict[str, Any]) -> dict[str, Any]:
        """Return a story's scenario, ending, characters and states loaded from S3."""
        story_object_path = story["story_object_path"]
        response = self.s3_client.get_object(
            Bucket=os.environ["STORY_DESIGNER_BUCKET_NAME"],
            Key=story_object_path,
        )
        story_states = json.loads(response["Body"].read().decode("utf-8"))

        return {
            "scenario": story["scenario"],
            "ending": str(story.get("ending", "")),
            "story_states": story_states,
            # Missing on stories made before characters were stored.
            "characters": [str(name) for name in story.get("characters", [])],
        }

    def get_daily_story(self, story_date: date) -> dict[str, Any] | None:
        """Get the first story created on the requested date."""
        # created_at is stored in UTC, but the day belongs to Helsinki, so convert
        # the local day's bounds to UTC (a midnight Helsinki run lands on the
        # previous UTC day).
        day_start = datetime.combine(story_date, time.min, tzinfo=STORY_TIMEZONE)
        day_end = datetime.combine(
            story_date + timedelta(days=1), time.min, tzinfo=STORY_TIMEZONE
        )
        start_sort_key = (
            f"{day_start.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%S.%f}"[:-3] + "Z#"
        )
        end_sort_key = (
            f"{day_end.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%S.%f}"[:-3] + "Z#"
        )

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
        message_id = self._record_history(
            user_sub=user_sub,
            session_id=session_id,
            tutor_response=tutor_response,
            tutor_responded_at=utc_now(),
        )
        return DailySessionResult(
            session_id=session_id,
            tutor_response=tutor_response,
            message_id=message_id,
        )

    def continue_daily(
        self,
        *,
        user_sub: str,
        session_id: str,
        message: str,
    ) -> DailyReviewResult:
        """Review the learner's message in an active daily Tutor session.

        This is the first step of a learner turn. The story continues when the
        client calls `advance_daily`.
        """
        session = self.session_registry.get_active_session(
            user_sub=user_sub,
            session_id=session_id,
        )
        user_sent_at = utc_now()
        review_response = self._invoke_tutor_agent(
            payload={"kind": "continue", "message": message},
            runtime_session_id=session["runtime_session_id"],
        )
        message_id = self._record_user_message(
            user_sub=user_sub,
            session_id=session_id,
            user_message=message,
            user_sent_at=user_sent_at,
            response_review=review_response.get("response_review"),
        )
        return DailyReviewResult(
            session_id=session_id,
            review_response=review_response,
            message_id=message_id,
        )

    def clarify_daily(
        self,
        *,
        user_sub: str,
        session_id: str,
        message_id: str,
        question: str,
    ) -> str:
        """Answer a question about the review of one learner message.

        `message_id` is the ID `continue_daily` returned for that message, so
        any review in the session can be clarified, before or after the story
        is advanced.
        """
        self.session_registry.get_active_session(
            user_sub=user_sub,
            session_id=session_id,
        )
        history = self.get_daily_history(user_sub=user_sub, session_id=session_id)
        context = self._reviewed_exchange(history, message_id)
        return clarify(context, question)

    @staticmethod
    def _reviewed_exchange(
        history: list[dict[str, Any]],
        message_id: str,
    ) -> ClarificationContext:
        """Find a learner message by ID, its stored review and the question it answered."""
        for index, item in enumerate(history):
            if item.get("role") != USER_ROLE or item.get("message_id") != message_id:
                continue
            if not item.get("response_review"):
                break

            tutor_question = next(
                (
                    previous["tutor_response"]["message"]
                    for previous in reversed(history[:index])
                    if previous.get("role") == TUTOR_ROLE
                ),
                None,
            )
            if tutor_question is None:
                break
            # Normalise DynamoDB's Decimals so the review serialises as JSON.
            review = json.loads(json.dumps(item["response_review"], default=str))
            return ClarificationContext(
                tutor_question=tutor_question,
                user_response=item["message"],
                review=review,
            )

        raise NothingToClarifyError("There is no stored review for that message")

    def advance_daily(
        self,
        *,
        user_sub: str,
        session_id: str,
    ) -> DailySessionResult:
        """Continue the story after the learner's reviewed message.

        This is the second step of a learner turn, after `continue_daily`.
        """
        session = self.session_registry.get_active_session(
            user_sub=user_sub,
            session_id=session_id,
        )
        tutor_response = self._invoke_tutor_agent(
            payload={"kind": "advance"},
            runtime_session_id=session["runtime_session_id"],
        )
        tutor_responded_at = utc_now()
        self.session_registry.touch_session(
            user_sub=user_sub,
            session_id=session_id,
            current_story_state=tutor_response["current_story_state"],
            story_complete=tutor_response["story_complete"],
        )
        # Before the Tutor's message is stored, while the learner's is the newest.
        xp = self._award_xp(
            user_sub=user_sub, session=session, tutor_response=tutor_response
        )
        message_id = self._record_history(
            user_sub=user_sub,
            session_id=session_id,
            tutor_response=tutor_response,
            tutor_responded_at=tutor_responded_at,
            xp_earned=xp.earned if xp is not None else None,
        )
        return DailySessionResult(
            session_id=session_id,
            tutor_response=tutor_response,
            message_id=message_id,
            xp=xp,
            replay_until=(
                self._replay_until(user_sub, session_id)
                if tutor_response["story_complete"]
                else None
            ),
        )

    def _replay_until(self, user_sub: str, session_id: str) -> datetime | None:
        """Until when the story that just ended can be listened to.

        The story has already ended by the time this runs, so any failure is
        logged and gives None. The client can still ask for the history later.
        """
        try:
            messages = self.conversation_history.get_history(
                user_sub=user_sub, session_id=session_id
            )
            return replay_until(messages, utc_now())
        except Exception:
            logger.exception("Failed to check the story audio of %s", session_id)
            return None

    def _award_xp(
        self,
        *,
        user_sub: str,
        session: dict[str, Any],
        tutor_response: dict[str, Any],
    ) -> XpAward | None:
        """Award XP for the learner message the Tutor just responded to.

        The Tutor runtime has already advanced by the time this runs, so any
        failure is logged and gives None rather than breaking the story.
        """
        session_id = session["session_id"]
        try:
            story_id = session.get("story_id")
            latest = self.conversation_history.latest_message(
                user_sub=user_sub, session_id=session_id
            )
            # If storing the learner's message failed, an older message is the
            # newest, and the score does not belong to it.
            if not story_id or latest is None or latest.get("role") != USER_ROLE:
                logger.warning("No learner message to award XP in %s", session_id)
                return None

            message = latest["message"]
            score = tutor_response.get("message_score")
            severity = effective_severity(score, tutor_response.get("response_review"))
            earned = self.xp_store.award(
                user_sub=user_sub,
                story_id=story_id,
                message_id=latest["message_id"],
                message=message,
                severity=severity,
                xp=0 if is_unrelated(score) else message_xp(message, severity),
            )
            return XpAward(earned=earned, total=self.xp_store.total(user_sub))
        except Exception:
            logger.exception("Failed to award XP in session %s", session_id)
            return None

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
            body = json.loads(response["response"].read())
        except Exception as e:
            logger.error(
                "Error invoking Tutor runtime for session ID %s: %s",
                runtime_session_id,
                str(e),
            )
            raise AgentInvocationError("Failed to invoke Tutor runtime") from e

        if isinstance(body, dict) and "conflict" in body:
            conflict = TutorTurnConflict.model_validate(body)
            logger.info(
                "Tutor turn conflict %s for session ID %s",
                conflict.conflict,
                runtime_session_id,
            )
            raise TurnConflictError(conflict.conflict, conflict.detail)
        return body

    def get_daily_history(
        self,
        *,
        user_sub: str,
        session_id: str,
    ) -> list[dict[str, Any]]:
        """Return the ordered messages of a daily session owned by the caller."""
        messages = self.conversation_history.get_history(
            user_sub=user_sub,
            session_id=session_id,
        )
        if not messages:
            raise SessionNotFoundError("Tutor session history was not found")
        return messages

    def _record_user_message(self, **kwargs: Any) -> str | None:
        """Store the learner's message and return its ID, without failing the exchange.

        The Tutor runtime has already reviewed the message by the time this
        runs, so a history write failure is logged rather than surfaced.
        """
        try:
            return self.conversation_history.record_user_message(**kwargs)
        except ConversationHistoryError:
            logger.exception(
                "Failed to record learner message for session %s",
                kwargs.get("session_id"),
            )
            return None

    def _record_history(self, **kwargs: Any) -> str | None:
        """Store a conversation turn and return the Tutor message's ID.

        The Tutor runtime has already advanced by the time this runs, so a
        history write failure is logged rather than surfaced to the caller,
        and the message then has no ID.
        """
        try:
            return self.conversation_history.record_turn(**kwargs)
        except ConversationHistoryError:
            logger.exception(
                "Failed to record conversation history for session %s",
                kwargs.get("session_id"),
            )
            return None


def agent_communication_service() -> AgentCommunicationService:
    """Dependency injector for AgentCommunicationService"""
    return AgentCommunicationService()
