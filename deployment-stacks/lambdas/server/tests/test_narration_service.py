"""Tests for starting and tracking scene narration."""

from datetime import UTC, datetime, timedelta
import pytest

from exceptions import NarrationNotFoundError
from v1.service.narration import service as service_module
from v1.service.narration.service import MAX_ATTEMPTS, NarrationService
from v1.service.narration.store import NarrationStatus

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
IDS = {"user_sub": "u1", "session_id": "s1", "message_id": "m1"}
TUTOR_RESPONSE = {
    "message": 'Liisa[[Liisa]] sanoo[[says]]: "Hei[[hi]]!" (hi) Tilaatko[[do you order]]?',
    "message_en": 'Liisa says: "Hi!" Do you order?',
}
MESSAGE = {"role": "tutor", "message_id": "m1", "tutor_response": TUTOR_RESPONSE}
# What the worker is sent: the message as stored, glosses included.
REQUEST = {**IDS, "role": "tutor", **TUTOR_RESPONSE}
REPLY = {
    "role": "user",
    "message_id": "m1",
    "message": "Avaan ovi.",
    "response_review": {
        "error_details": {"user_mistake": "Avaan ovi."},
        "corrected_message": "Avaan oven.",
    },
}
REPLY_REQUEST = {
    **IDS,
    "role": "learner",
    "message": "Avaan oven.",
    "message_en": None,
}


class FakeStore:
    def __init__(self, status=None, message=MESSAGE, cast=None):
        self.status = status
        self.message = message
        self.cast = dict(cast or {})
        self.audio = {}
        self.events = []
        self.started_at = NOW - timedelta(days=1)

    def story_started_at(self, **_ids):
        return self.started_at

    def find_message(self, **ids):
        return (
            self.message
            if self.message and ids["message_id"] == self.message["message_id"]
            else None
        )

    def get_status(self, **_ids):
        return self.status

    def mark_pending(self, *, now, stale_before, **_ids):
        current = self.status
        if current and (
            current.status == "ready"
            or (current.status == "pending" and current.updated_at >= stale_before)
        ):
            return False
        attempts = (current.attempts if current else 0) + 1
        self.status = NarrationStatus("pending", attempts, now)
        self.events.append("pending")
        return True

    def forget_expired(self, **_ids):
        self.status = None
        self.events.append("forgotten")

    def mark_failed(self, *, error, now, **_ids):
        attempts = self.status.attempts if self.status else 1
        self.status = NarrationStatus("failed", attempts, now)
        self.events.append(f"failed: {error}")

    def presigned_url(self, key, expires_in):
        return f"https://s3.example/{key}?expires={expires_in}"


def _service(store, started=None, start_error=None, prefetch=True):
    def start_worker(request):
        if start_error:
            raise start_error
        if started is not None:
            started.append(request.model_dump())

    return NarrationService(
        store=store,
        start_worker=start_worker,
        prefetch_enabled=prefetch,
        clock=lambda: NOW,
    )


# --- prefetch --------------------------------------------------------------


def test_prefetch_claims_the_message_and_starts_the_worker():
    store, started = FakeStore(), []

    _service(store, started).prefetch(**IDS, tutor_response=TUTOR_RESPONSE)

    assert started == [REQUEST]
    assert store.status.status == "pending"


def test_prefetch_never_raises_and_marks_a_failed_start():
    store = FakeStore()

    _service(store, start_error=RuntimeError("lambda down")).prefetch(
        **IDS, tutor_response=TUTOR_RESPONSE
    )

    assert store.status.status == "failed"


@pytest.mark.parametrize("kwargs", [{"prefetch": False}, {}])
def test_prefetch_is_skipped_when_off_or_without_a_message_id(kwargs):
    store, started = FakeStore(), []
    service = _service(store, started, **kwargs)

    if kwargs:
        service.prefetch(**IDS, tutor_response=TUTOR_RESPONSE)
    else:
        service.prefetch(
            user_sub="u1",
            session_id="s1",
            message_id=None,
            tutor_response=TUTOR_RESPONSE,
        )

    assert started == [] and store.status is None


def test_prefetch_without_finnish_text_claims_nothing():
    store, started = FakeStore(), []

    _service(store, started).prefetch(**IDS, tutor_response={"message": ""})

    assert started == [] and store.status is None


# --- status ----------------------------------------------------------------


def test_ready_audio_comes_with_a_link():
    store = FakeStore(NarrationStatus("ready", 1, NOW, "narration/u1/s1/m1.mp3"))

    result = _service(store).status(**IDS)

    assert result.status == "ready"
    assert result.audio_url.startswith("https://s3.example/narration/u1/s1/m1.mp3")
    assert result.expires_at == NOW + timedelta(hours=1)


def test_recent_pending_audio_is_left_alone():
    store, started = (
        FakeStore(NarrationStatus("pending", 1, NOW - timedelta(seconds=30))),
        [],
    )

    assert _service(store, started).status(**IDS).status == "pending"
    assert started == []


@pytest.mark.parametrize(
    "current",
    [
        None,
        NarrationStatus("failed", 1, NOW),
        NarrationStatus("pending", 1, NOW - timedelta(minutes=5)),
    ],
)
def test_missing_failed_or_stuck_audio_is_started_again(current):
    store, started = FakeStore(current), []

    assert _service(store, started).status(**IDS).status == "pending"
    assert started == [REQUEST]


def test_expired_audio_is_made_again_with_fresh_attempts():
    expired = NarrationStatus(
        "failed",
        MAX_ATTEMPTS,
        NOW - timedelta(days=8),
        expires_at=int((NOW - timedelta(days=1)).timestamp()),
    )
    store, started = FakeStore(expired), []

    assert _service(store, started).status(**IDS).status == "pending"
    assert store.events == ["forgotten", "pending"]
    assert store.status.attempts == 1
    assert started == [REQUEST]


def test_audio_is_unavailable_once_every_attempt_failed():
    store, started = FakeStore(NarrationStatus("failed", MAX_ATTEMPTS, NOW)), []

    assert _service(store, started).status(**IDS).status == "unavailable"
    assert started == []


def test_an_unknown_message_is_not_found():
    with pytest.raises(NarrationNotFoundError):
        _service(FakeStore(message=None)).status(**IDS)


def test_a_replys_missing_audio_is_made_from_the_corrected_message():
    store, started = FakeStore(message=REPLY), []

    assert _service(store, started).status(**IDS).status == "pending"
    assert started == [REPLY_REQUEST]


@pytest.mark.parametrize("started_at", [NOW - timedelta(days=7), None])
def test_a_reply_is_not_read_a_week_after_the_story_started(started_at):
    store, started = FakeStore(message=REPLY), []
    store.started_at = started_at

    with pytest.raises(NarrationNotFoundError):
        _service(store, started).status(**IDS)
    assert started == []


def test_a_reply_without_a_corrected_message_is_not_found():
    old = {**REPLY, "response_review": {"error_details": {"user_mistake": "x"}}}

    with pytest.raises(NarrationNotFoundError):
        _service(FakeStore(message=old)).status(**IDS)


# --- wiring ----------------------------------------------------------------


def test_without_the_worker_name_nothing_is_prefetched(monkeypatch):
    monkeypatch.setenv("NARRATION_AUDIO_BUCKET_NAME", "bucket")
    monkeypatch.setenv("NARRATION_TABLE_NAME", "narration-table")
    monkeypatch.setenv("CONVERSATION_HISTORY_TABLE_NAME", "table")
    monkeypatch.delenv("NARRATION_WORKER_FUNCTION_NAME", raising=False)
    service_module._store.cache_clear()

    service = service_module.narration_service()

    assert isinstance(service.store, service_module.NarrationStore)
    assert not service.prefetch_enabled
    service_module._store.cache_clear()


def test_the_messaging_environment_prefetches(monkeypatch):
    monkeypatch.setenv("NARRATION_AUDIO_BUCKET_NAME", "bucket")
    monkeypatch.setenv("NARRATION_TABLE_NAME", "narration-table")
    monkeypatch.setenv("CONVERSATION_HISTORY_TABLE_NAME", "table")
    monkeypatch.setenv("NARRATION_WORKER_FUNCTION_NAME", "narration-worker")
    monkeypatch.delenv("NARRATION_PREFETCH", raising=False)
    service_module._store.cache_clear()

    assert service_module.narration_service().prefetch_enabled
    service_module._store.cache_clear()


@pytest.mark.parametrize(
    "missing", ["NARRATION_AUDIO_BUCKET_NAME", "NARRATION_TABLE_NAME"]
)
def test_without_the_table_or_bucket_narration_is_unavailable(monkeypatch, missing):
    monkeypatch.setenv("NARRATION_AUDIO_BUCKET_NAME", "bucket")
    monkeypatch.setenv("NARRATION_TABLE_NAME", "narration-table")
    monkeypatch.delenv(missing)

    service = service_module.narration_service()

    assert not service.prefetch_enabled
    with pytest.raises(Exception, match="not configured"):
        service.status(**IDS)
