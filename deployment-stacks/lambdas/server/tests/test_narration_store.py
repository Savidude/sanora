"""Tests for the DynamoDB expressions of the narration store."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from botocore.exceptions import ClientError

from exceptions import NarrationStoreError
from v1.service.narration.store import NarrationStore

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
A_WEEK_LATER = int(datetime(2026, 12, 22, 12, 0, tzinfo=UTC).timestamp())
IDS = {"user_sub": "u1", "session_id": "s1", "message_id": "m1"}


class FakeTable:
    def __init__(self, error_code=None, item=None):
        self.error_code = error_code
        self.item = item
        self.updates = []
        self.deletes = []

    def delete_item(self, **kwargs):
        self.deletes.append(kwargs)
        if self.error_code:
            raise ClientError({"Error": {"Code": self.error_code}}, "DeleteItem")

    def update_item(self, **kwargs):
        self.updates.append(kwargs)
        if self.error_code:
            raise ClientError({"Error": {"Code": self.error_code}}, "UpdateItem")

    def get_item(self, **_kwargs):
        return {"Item": self.item} if self.item else {}


def _store(table, history_table=None):
    return NarrationStore(
        history_table=history_table,
        narration_table=table,
        s3_client=None,
        bucket="bucket",
    )


def test_mark_pending_claims_within_the_session_partition():
    table = FakeTable()

    assert _store(table).mark_pending(**IDS, now=NOW, stale_before=NOW)

    update = table.updates[0]
    assert update["Key"] == {"PK": "USER#u1#SESSION#s1", "SK": "NARRATION#m1"}
    assert (
        "attempts = if_not_exists(attempts, :zero) + :one" in update["UpdateExpression"]
    )
    assert ":ready" in update["ConditionExpression"]
    assert update["ExpressionAttributeValues"][":expires"] == A_WEEK_LATER


def test_get_status_reads_the_expiry():
    item = {
        "status": "ready",
        "attempts": 1,
        "updated_at": NOW.isoformat(),
        "s3_key": "narration/u1/s1/m1.mp3",
        "expires_at": Decimal(A_WEEK_LATER),
    }

    status = _store(FakeTable(item=item)).get_status(**IDS)

    assert status.expires_at == A_WEEK_LATER
    assert not status.expired(NOW)
    assert status.expired(datetime(2026, 12, 22, 12, 0, tzinfo=UTC))


def test_items_without_an_expiry_never_count_as_expired():
    item = {"status": "ready", "attempts": 1, "updated_at": NOW.isoformat()}

    assert not _store(FakeTable(item=item)).get_status(**IDS).expired(NOW)


def test_forget_expired_deletes_only_an_expired_item():
    table = FakeTable()

    _store(table).forget_expired(**IDS, now=NOW)

    delete = table.deletes[0]
    assert delete["Key"] == {"PK": "USER#u1#SESSION#s1", "SK": "NARRATION#m1"}
    assert delete["ConditionExpression"] == "expires_at <= :now"
    assert delete["ExpressionAttributeValues"][":now"] == int(NOW.timestamp())


def test_forget_expired_leaves_a_renewed_item_alone():
    _store(FakeTable("ConditionalCheckFailedException")).forget_expired(**IDS, now=NOW)


def test_mark_pending_returns_false_when_another_attempt_holds_it():
    table = FakeTable("ConditionalCheckFailedException")

    assert not _store(table).mark_pending(**IDS, now=NOW, stale_before=NOW)


def test_other_dynamodb_errors_become_store_errors():
    with pytest.raises(NarrationStoreError):
        _store(FakeTable("ProvisionedThroughputExceededException")).mark_pending(
            **IDS, now=NOW, stale_before=NOW
        )


def test_mark_failed_records_the_error():
    table = FakeTable()

    _store(table).mark_failed(**IDS, error="x" * 600, now=NOW)

    update = table.updates[0]
    assert update["Key"] == {"PK": "USER#u1#SESSION#s1", "SK": "NARRATION#m1"}
    assert update["ExpressionAttributeValues"][":failed"] == "failed"
    assert update["ExpressionAttributeValues"][":expires"] == A_WEEK_LATER
    assert len(update["ExpressionAttributeValues"][":error"]) == 500


def test_audio_links_use_the_regional_endpoint(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    from v1.service.narration.service import s3_client

    store = NarrationStore(
        history_table=None,
        narration_table=None,
        s3_client=s3_client(),
        bucket="audio-bucket",
    )
    url = store.presigned_url("narration/u1/s1/m1.mp3", 3600)

    assert url.startswith(
        "https://audio-bucket.s3.eu-central-1.amazonaws.com/narration/u1/s1/m1.mp3?"
    )
    assert "eu-central-1%2Fs3%2Faws4_request" in url
