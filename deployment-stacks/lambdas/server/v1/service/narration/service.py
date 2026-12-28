"""Narration: starting the worker and telling the client where the audio is.

When the Tutor writes a scene (`/initialize`, `/advance`), `prefetch` claims
the message and starts the `narration-worker` Lambda without waiting for it
(see `deployment-stacks/lambdas/narration_worker`). Making the audio takes
15-20 seconds, so it is usually ready by the time the learner presses play.
A learner's reply is read only when they listen to the finished story, which many
never do, so its audio is not made until the client asks for it.

`status` answers the client's `GET /audio`: a link when the audio is ready,
`pending` while it is being made, and `unavailable` once every attempt failed.
It starts the worker again for a message whose audio is missing, failed, or
has been pending for too long.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Any, Literal

from sanora_contracts import NarrationRequest

from exceptions import NarrationNotFoundError, NarrationStoreError
from v1.service.conversation_history import TUTOR_ROLE
from v1.service.narration.store import NarrationStore
from v1.service.story_audio import listening_ends_at, reply_text

logger = logging.getLogger(__name__)

# A worker that has not finished by then has died (its timeout is shorter).
STALE_PENDING = timedelta(minutes=3)
MAX_ATTEMPTS = 3
# How long the audio link works. The client asks again after it expires.
LINK_SECONDS = 3600


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class NarrationResult:
    """What the client is told about one message's audio."""

    status: Literal["ready", "pending", "unavailable"]
    audio_url: str | None = None
    expires_at: datetime | None = None


class NarrationService:
    """Starts and tracks the narration of Tutor messages and learner replies."""

    def __init__(
        self,
        *,
        store: NarrationStore,
        start_worker: Callable[[NarrationRequest], None],
        prefetch_enabled: bool = True,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.store = store
        self.start_worker = start_worker
        self.prefetch_enabled = prefetch_enabled
        self.clock = clock

    # --- Starting the worker -----------------------------------------------

    def prefetch(
        self,
        *,
        user_sub: str,
        session_id: str,
        message_id: str | None,
        tutor_response: dict[str, Any],
    ) -> None:
        """Start making a new Tutor message's audio. Never raises.

        Runs inside `/initialize` and `/advance`, which must not fail because
        of narration.
        """
        if not self.prefetch_enabled or not message_id:
            return
        try:
            self._launch(_request(user_sub, session_id, message_id, tutor_response))
        except Exception:
            logger.exception("Failed to start narration for message %s", message_id)

    def _launch(self, request: NarrationRequest) -> None:
        """Claim the message and start the worker, unless another attempt is running."""
        ids = {
            "user_sub": request.user_sub,
            "session_id": request.session_id,
            "message_id": request.message_id,
        }
        now = self.clock()
        if not self.store.mark_pending(
            **ids, now=now, stale_before=now - STALE_PENDING
        ):
            return
        try:
            self.start_worker(request)
        except Exception as error:
            # Marked failed, so the next status check tries again.
            self.store.mark_failed(
                **ids, error=f"Failed to start the worker: {error}", now=self.clock()
            )
            raise

    # --- The client asking for the audio -----------------------------------

    def status(
        self, *, user_sub: str, session_id: str, message_id: str
    ) -> NarrationResult:
        """Return the audio link, or say it is still being made or unavailable.

        Raises NarrationNotFoundError if the message is not in the caller's
        session, or is a learner message that can no longer be read aloud.
        """
        now = self.clock()
        ids = {"user_sub": user_sub, "session_id": session_id, "message_id": message_id}
        current = self.store.get_status(**ids)
        if current is not None and current.expired(now):
            # DynamoDB has not deleted it yet. Start over with fresh attempts.
            self.store.forget_expired(**ids, now=now)
            current = None

        if current is not None and current.status == "ready" and current.s3_key:
            return NarrationResult(
                status="ready",
                audio_url=self.store.presigned_url(current.s3_key, LINK_SECONDS),
                expires_at=now + timedelta(seconds=LINK_SECONDS),
            )
        if (
            current is not None
            and current.status == "pending"
            and now - current.updated_at < STALE_PENDING
        ):
            return NarrationResult(status="pending")
        if current is not None and current.attempts >= MAX_ATTEMPTS:
            return NarrationResult(status="unavailable")

        # The worker needs the message's text, which also proves the message
        # is in the caller's session.
        message = self.store.find_message(**ids)
        if message is None:
            raise NarrationNotFoundError("That message has no narration")
        reply = (
            None
            if message.get("role") == TUTOR_ROLE
            else self._reply_to_narrate(message, user_sub, session_id, now)
        )

        try:
            self._launch(
                _reply_request(user_sub, session_id, message_id, reply)
                if reply is not None
                else _request(
                    user_sub, session_id, message_id, message.get("tutor_response") or {}
                )
            )
        except Exception:
            logger.exception("Failed to restart narration for message %s", message_id)
        return NarrationResult(status="pending")

    def _reply_to_narrate(
        self, message: dict[str, Any], user_sub: str, session_id: str, now: datetime
    ) -> str:
        """The learner's corrected message, if the story can still be listened to."""
        text = reply_text(message.get("message") or "", message.get("response_review"))
        if text is None:
            raise NarrationNotFoundError("That message has no narration")
        started_at = self.store.story_started_at(
            user_sub=user_sub, session_id=session_id
        )
        if started_at is None or now >= listening_ends_at(started_at):
            raise NarrationNotFoundError("That story can no longer be listened to")
        return text


def _request(
    user_sub: str, session_id: str, message_id: str, tutor_response: dict[str, Any]
) -> NarrationRequest:
    """What the worker is asked to read aloud. Raises if there is no text."""
    return NarrationRequest(
        user_sub=user_sub,
        session_id=session_id,
        message_id=message_id,
        message=str(tutor_response.get("message") or ""),
        message_en=tutor_response.get("message_en") or None,
    )


def _reply_request(
    user_sub: str, session_id: str, message_id: str, text: str
) -> NarrationRequest:
    return NarrationRequest(
        user_sub=user_sub,
        session_id=session_id,
        message_id=message_id,
        role="learner",
        message=text,
    )


# --- Wiring for the Lambda -----------------------------------------------------


@cache
def _lambda_invoker(function_name: str) -> Callable[[NarrationRequest], None]:
    import boto3

    client = boto3.client("lambda", region_name="eu-central-1")

    def start(request: NarrationRequest) -> None:
        client.invoke(
            FunctionName=function_name,
            InvocationType="Event",
            Payload=request.model_dump_json().encode("utf-8"),
        )

    return start


def _not_configured(_: NarrationRequest) -> None:
    raise RuntimeError("NARRATION_WORKER_FUNCTION_NAME is not set")


@cache
def _store() -> NarrationStore:
    import boto3

    dynamodb = boto3.resource("dynamodb", region_name="eu-central-1")
    return NarrationStore(
        history_table=dynamodb.Table(os.environ["CONVERSATION_HISTORY_TABLE_NAME"]),
        narration_table=dynamodb.Table(os.environ["NARRATION_TABLE_NAME"]),
        s3_client=s3_client(),
        bucket=os.environ["NARRATION_AUDIO_BUCKET_NAME"],
    )


def s3_client(region: str = "eu-central-1") -> Any:
    """An S3 client whose audio links work as soon as the bucket exists.

    Links must name the bucket's regional endpoint
    (`<bucket>.s3.eu-central-1.amazonaws.com`): the global one sends requests
    for a new bucket to us-east-1, which rejects a link signed for this region.
    """
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        region_name=region,
        endpoint_url=f"https://s3.{region}.amazonaws.com",
        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
    )


def narration_service() -> NarrationService:
    """Build the service from the Lambda's environment.

    Without the narration table or the audio bucket (for example when running
    the API locally) narration is unavailable. Without the worker's name, or with
    NARRATION_PREFETCH=false, nothing is prefetched.
    """
    if not (os.getenv("NARRATION_TABLE_NAME") and os.getenv("NARRATION_AUDIO_BUCKET_NAME")):
        return NarrationService(
            store=_UnconfiguredStore(),  # type: ignore[arg-type]
            start_worker=_not_configured,
            prefetch_enabled=False,
        )
    worker = os.getenv("NARRATION_WORKER_FUNCTION_NAME")
    prefetch = os.getenv("NARRATION_PREFETCH", "true").lower() == "true"
    return NarrationService(
        store=_store(),
        start_worker=_lambda_invoker(worker) if worker else _not_configured,
        prefetch_enabled=bool(worker) and prefetch,
    )


class _UnconfiguredStore:
    """Stands in for the store when narration is not configured."""

    def __getattr__(self, _name: str) -> Any:
        def unavailable(*_args: Any, **_kwargs: Any) -> Any:
            raise NarrationStoreError("Narration is not configured")

        return unavailable
