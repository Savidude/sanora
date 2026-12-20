"""Tests for scenario generation, story storage and the handler flow."""

import json
import random
from datetime import date, datetime, timezone

import pytest
from sanora_contracts import StoryDesignerResponse

from exceptions import AgentInvocationError, ScenarioGenerationError
from models.story import StoryRecord
from service.agent_runtime import StoryDesignerRuntime
from service.scenario_generator import ScenarioGenerator
from service.story_repository import StoryRepository

STORY = {
    "scenario": "Mia hears music from the empty lighthouse.",
    "title": "The Lighthouse Song",
    "ending": "She plays along.",
    "story_states": {},
    "grammar_progress": [
        {"grammar_concept_code": "PARTITIVE", "identified": True},
        {"grammar_concept_code": "GENITIVE", "identified": False},
    ],
    "characters": ["Mia", "the bus driver"],
}


class FakeBedrock:
    def __init__(self, text):
        self.text = text
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return {"output": {"message": {"content": [{"text": self.text}]}}}


class FakeBatch:
    def __init__(self, items):
        self.items = items

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def put_item(self, Item):
        self.items.append(Item)


class FakeTable:
    def __init__(self, index_items=None, stories=None):
        self.index_items = index_items or {}
        self.stories = stories or {}
        self.written = []

    def query(self, **kwargs):
        pk = kwargs["KeyConditionExpression"].get_expression()["values"][1]
        return {"Items": self.index_items.get(pk, [])[: kwargs["Limit"]]}

    def get_item(self, Key, **kwargs):
        story = self.stories.get(Key["PK"])
        return {"Item": story} if story else {}

    def batch_writer(self):
        return FakeBatch(self.written)


class FakeS3:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objects[(Bucket, Key)] = json.loads(Body)


def _repository(table, s3=None):
    return StoryRepository(story_table=table, s3_client=s3 or FakeS3(), bucket_name="b")


def test_prompt_lists_recent_scenarios_as_negative_examples():
    generator = ScenarioGenerator(bedrock_client=FakeBedrock("x"), rng=random.Random(1))
    prompt = generator.build_prompt(["She found a key."])
    assert "- Genre: " in prompt
    assert "- She found a key." in prompt


def test_generate_returns_stripped_text_and_rejects_empty():
    bedrock = FakeBedrock("  You hear music.  ")
    assert ScenarioGenerator(bedrock_client=bedrock).generate([]) == "You hear music."
    with pytest.raises(ScenarioGenerationError):
        ScenarioGenerator(bedrock_client=FakeBedrock(" ")).generate([])


def test_recent_scenarios_spans_current_and_previous_month():
    table = FakeTable(
        index_items={
            "MONTH#2026-12": [{"id": "a"}],
            "MONTH#2026-11": [{"id": "b"}, {"id": "c"}],
        },
        stories={
            "STORY#a": {"scenario": "A"},
            "STORY#b": {"scenario": "B"},
            "STORY#c": {"scenario": "C"},
        },
    )
    recent = _repository(table).recent_scenarios(limit=2, today=date(2026, 12, 3))
    assert recent == ["A", "B"]


def test_recent_scenarios_failure_returns_empty_list():
    class BrokenTable(FakeTable):
        def query(self, **kwargs):
            raise RuntimeError("boom")

    assert _repository(BrokenTable()).recent_scenarios() == []


def test_story_record_uses_helsinki_calendar_day():
    record = StoryRecord.new(datetime(2026, 12, 2, 22, 30, tzinfo=timezone.utc))
    assert record.created_at == "2026-12-02T22:30:00.000Z"
    assert record.local_date == "2026-12-03"
    assert record.story_object_path == f"2026-12-03/{record.story_id}.json"


def test_save_writes_states_story_and_concept_items():
    table, s3 = FakeTable(), FakeS3()
    record = StoryRecord("abc", "2026-12-03T00:00:00.000Z", "2026-12-03")
    _repository(table, s3).save(StoryDesignerResponse.model_validate(STORY), record)

    assert ("b", "2026-12-03/abc.json") in s3.objects
    meta, identified, not_identified = table.written
    assert meta["SK"] == "META"
    assert meta["date_index_pk"] == "MONTH#2026-12"
    assert "grammar_progress" not in meta
    assert meta["characters"] == ["Mia", "the bus driver"]
    assert identified["concept_index_pk"] == "IDENTIFIED#PARTITIVE"
    assert "concept_index_pk" not in not_identified


def test_runtime_wraps_invalid_response():
    class Body:
        def read(self):
            return b"not json"

    class FakeAgentCore:
        def invoke_agent_runtime(self, **kwargs):
            return {"response": Body()}

    runtime = StoryDesignerRuntime(agentcore_client=FakeAgentCore(), runtime_arn="arn")
    with pytest.raises(AgentInvocationError):
        runtime.design_story("Mia hears music.")


class SequenceBedrock(FakeBedrock):
    def __init__(self, texts):
        super().__init__("")
        self.texts = list(texts)

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return {"output": {"message": {"content": [{"text": self.texts.pop(0)}]}}}


def test_prompt_asks_for_a_second_person_opening():
    bedrock = FakeBedrock("You hear music.")
    ScenarioGenerator(bedrock_client=bedrock).generate([])
    assert '"you"' in bedrock.calls[0]["system"][0]["text"]


def test_third_person_opening_is_retried():
    bedrock = SequenceBedrock(["Mia hears music.", "Your partner is late again."])
    assert ScenarioGenerator(bedrock_client=bedrock).generate([]) == "Your partner is late again."
    assert len(bedrock.calls) == 2


def test_last_opening_is_used_when_every_attempt_is_third_person():
    bedrock = SequenceBedrock(["Mia hears music."] * 3)
    assert ScenarioGenerator(bedrock_client=bedrock).generate([]) == "Mia hears music."
    assert len(bedrock.calls) == 3
