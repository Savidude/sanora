"""Tests that each message is paid once, and each text once per story."""

from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError

from exceptions import XpStoreError
from v1.service.xp.store import XpStore


class FakeTable:
    """Keeps items in memory, with DynamoDB's all-or-nothing transactions."""

    name = "learner-xp-table"

    def __init__(self):
        self.items = {}
        self.error = None
        self.meta = SimpleNamespace(
            client=SimpleNamespace(transact_write_items=self._transact)
        )

    @staticmethod
    def _id(key):
        return key["PK"], key["SK"]

    def _transact(self, TransactItems):
        if self.error:
            raise self.error
        puts = [entry["Put"]["Item"] for entry in TransactItems if "Put" in entry]
        reasons = [
            "ConditionalCheckFailed" if self._id(item) in self.items else "None"
            for item in puts
        ]
        if "ConditionalCheckFailed" in reasons:
            raise _cancelled(*reasons, "None")
        for item in puts:
            self.items[self._id(item)] = item
        (update,) = [entry["Update"] for entry in TransactItems if "Update" in entry]
        total = self.items.setdefault(self._id(update["Key"]), {"xp": 0})
        total["xp"] += update["ExpressionAttributeValues"][":xp"]

    def get_item(self, Key, ConsistentRead):
        if self.error:
            raise self.error
        item = self.items.get(self._id(Key))
        return {"Item": item} if item else {}


def _cancelled(*codes):
    return ClientError(
        {
            "Error": {"Code": "TransactionCanceledException", "Message": ""},
            "CancellationReasons": [{"Code": code} for code in codes],
        },
        "TransactWriteItems",
    )


@pytest.fixture
def table():
    return FakeTable()


@pytest.fixture
def store(table):
    return XpStore(table)


def _award(store, message_id="m1", message="Avaan oven.", xp=4, **kwargs):
    return store.award(
        **{"user_sub": "u1", "story_id": "story1", "severity": 0, **kwargs},
        message_id=message_id,
        message=message,
        xp=xp,
    )


def test_a_new_learner_has_no_xp(store):
    assert store.total("u1") == 0


def test_new_messages_add_up_for_each_learner(store):
    assert _award(store) == 4
    assert _award(store, "m2", "Avaan oven ja menen sisään.", 10) == 10
    assert _award(store, "m3", user_sub="u2") == 4

    assert (store.total("u1"), store.total("u2")) == (14, 4)


def test_the_same_text_earns_once_per_story(store):
    _award(store)

    assert _award(store, "m2", "avaan  OVEN!") == 0
    assert store.total("u1") == 4
    assert _award(store, "m3", story_id="story2") == 4


def test_a_corrected_message_earns_xp(store):
    _award(store, message="Avaan ovi.", xp=3)

    assert _award(store, "m2", "Avaan oven.") == 4
    assert store.total("u1") == 7


def test_a_retry_returns_the_original_amount_without_paying_again(store):
    _award(store)

    assert _award(store, xp=99) == 4
    assert store.total("u1") == 4


def test_a_message_worth_nothing_can_still_be_paid_later(store, table):
    assert _award(store, xp=0) == 0
    assert table.items == {}
    assert _award(store, "m2") == 4


@pytest.mark.parametrize(
    "error",
    [
        _cancelled("None", "None", "TransactionConflict"),
        ReadTimeoutError(endpoint_url="https://dynamodb"),
    ],
)
def test_other_failures_are_store_errors(store, table, error):
    table.error = error

    with pytest.raises(XpStoreError):
        _award(store)
    with pytest.raises(XpStoreError):
        store.total("u1")


def test_a_missing_table_name_is_a_store_error_on_use(monkeypatch):
    monkeypatch.delenv("LEARNER_XP_TABLE_NAME", raising=False)

    with pytest.raises(XpStoreError):
        XpStore().total("u1")
