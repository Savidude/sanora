"""Tests for the DynamoDB and S3 calls of the worker's store."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from botocore.exceptions import ClientError

from exceptions import NarrationStoreError
from models.narration import CastMember
from service.store import NarrationStore

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
A_WEEK_LATER = int(datetime(2026, 12, 22, 12, 0, tzinfo=UTC).timestamp())
IDS = {"user_sub": "u1", "session_id": "s1", "message_id": "m1"}


class FakeTable:
    def __init__(self, error_code=None, item=None):
        self.error_code = error_code
        self.item = item
        self.updates = []

    def update_item(self, **kwargs):
        self.updates.append(kwargs)
        if self.error_code:
            raise ClientError({"Error": {"Code": self.error_code}}, "UpdateItem")

    def get_item(self, **_kwargs):
        return {"Item": self.item} if self.item else {}


class FakeS3:
    def __init__(self):
        self.objects = []

    def put_object(self, **kwargs):
        self.objects.append(kwargs)


def test_mark_ready_records_the_audio_in_the_session_partition():
    table = FakeTable()

    NarrationStore(table, None, "bucket").mark_ready(
        **IDS, s3_key="narration/u1/s1/m1.mp3", seconds=12.34, now=NOW
    )

    update = table.updates[0]
    assert update["Key"] == {"PK": "USER#u1#SESSION#s1", "SK": "NARRATION#m1"}
    assert update["ExpressionAttributeValues"][":seconds"] == Decimal("12.3")
    assert update["ExpressionAttributeValues"][":expires"] == A_WEEK_LATER
    assert "REMOVE #error" in update["UpdateExpression"]


def test_mark_failed_keeps_the_item_for_another_week():
    table = FakeTable()

    NarrationStore(table, None, "bucket").mark_failed(**IDS, error="x" * 600, now=NOW)

    values = table.updates[0]["ExpressionAttributeValues"]
    assert values[":expires"] == A_WEEK_LATER
    assert len(values[":error"]) == 500


def test_dynamodb_errors_become_store_errors():
    with pytest.raises(NarrationStoreError):
        NarrationStore(FakeTable("InternalServerError"), None, "bucket").mark_failed(
            **IDS, error="boom", now=NOW
        )


def test_new_cast_members_never_replace_existing_voices():
    table = FakeTable(
        item={"cast": {"Liisa": {"voice": "Leda", "gender": "female", "age": "young"}}}
    )

    cast = NarrationStore(table, None, "bucket").add_cast_members(
        user_sub="u1",
        session_id="s1",
        members=[CastMember("Anna", "Despina", "female", "adult")],
        now=NOW,
    )

    assert table.updates[0]["Key"] == {"PK": "USER#u1#SESSION#s1", "SK": "NARRATION_CAST"}
    assert (
        table.updates[0]["UpdateExpression"]
        == "SET #cast = if_not_exists(#cast, :empty), expires_at = :expires"
    )
    assert table.updates[0]["ExpressionAttributeValues"][":expires"] == A_WEEK_LATER
    assert (
        table.updates[1]["UpdateExpression"]
        == "SET #cast.#n0 = if_not_exists(#cast.#n0, :m0)"
    )
    assert table.updates[1]["ExpressionAttributeNames"]["#n0"] == "Anna"
    assert cast["Liisa"].voice == "Leda"


def test_audio_is_stored_as_mp3():
    s3 = FakeS3()

    NarrationStore(FakeTable(), s3, "bucket").put_audio("narration/a.mp3", b"mp3")

    assert s3.objects[0]["Bucket"] == "bucket"
    assert s3.objects[0]["ContentType"] == "audio/mpeg"
