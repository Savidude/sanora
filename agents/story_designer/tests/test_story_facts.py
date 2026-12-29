"""Tests for keeping the cast and story facts consistent between turns."""

from types import SimpleNamespace

from story_designer.models.facts import CastMember, StoryFacts, TurnUpdate
from story_designer.narration.story_facts import (
    MAX_FACTS,
    NO_FACTS_YET,
    format_story_facts,
    merge_story_facts,
)
from story_designer.nodes import summarizer as summarizer_module

LISA = CastMember(name="Lisa", role="hairdresser at the salon", status="cutting hair")
REYES = CastMember(name="Mr. Reyes", role="bus dispatcher", status="on the phone")


def test_role_is_fixed_and_only_status_changes():
    previous = StoryFacts(cast=[LISA])
    update = StoryFacts(
        cast=[CastMember(name="lisa", role="bus driver", status="driving the bus")]
    )

    merged = merge_story_facts(previous, update)

    assert merged.cast == [
        CastMember(name="Lisa", role="hairdresser at the salon", status="driving the bus")
    ]


def test_people_the_summarizer_leaves_out_stay_in_the_cast():
    merged = merge_story_facts(
        StoryFacts(cast=[LISA, REYES]),
        StoryFacts(cast=[CastMember(name="Dan", role="passer-by", status="holding a rope")]),
    )
    assert [m.name for m in merged.cast] == ["Lisa", "Mr. Reyes", "Dan"]


def test_facts_are_replaced_but_an_empty_list_keeps_the_old_ones():
    previous = StoryFacts(facts=["The wedding is at 6 p.m."])

    assert merge_story_facts(previous, StoryFacts(facts=["The cake is delivered."])).facts == [
        "The cake is delivered."
    ]
    assert merge_story_facts(previous, StoryFacts(facts=[" "])).facts == [
        "The wedding is at 6 p.m."
    ]


def test_facts_are_capped():
    update = StoryFacts(facts=[f"fact {i}" for i in range(MAX_FACTS + 5)])
    assert len(merge_story_facts(None, update).facts) == MAX_FACTS


def test_format_lists_people_and_facts():
    text = format_story_facts(StoryFacts(cast=[LISA], facts=["You have only $4."]))
    assert "- Lisa: hairdresser at the salon. Now: cutting hair" in text
    assert "- You have only $4." in text
    assert format_story_facts(StoryFacts()) == ""


def _state(**overrides):
    from story_designer.models.progress import GrammarConceptProgress, Progress

    state = {
        "story_lines": ["--- You walk into the salon. ---"],
        "progress": Progress(
            grammar_concept_progress=[
                GrammarConceptProgress(grammar_concept_code="plural", identified=False)
            ],
            word_category_progress=[],
        ),
        "turn_count": 3,
        "wind_down": False,
        "story_facts": StoryFacts(cast=[LISA], facts=["It is snowing."]),
    }
    state.update(overrides)
    return state


def test_every_character_prompt_shows_the_story_facts():
    from story_designer.nodes.epilogue import EPILOGUE_PROMPT_PATH
    from story_designer.nodes.narrator import _build_system_prompt_for_narrator
    from story_designer.nodes.protagonist import _get_system_prompt_for_protagonist

    for prompt in (
        _build_system_prompt_for_narrator(_state()),
        _build_system_prompt_for_narrator(_state(wind_down=True)),
        _get_system_prompt_for_protagonist(_state()),
    ):
        assert "Lisa: hairdresser at the salon" in prompt
        assert "It is snowing." in prompt
        assert "<STORY_FACTS>" not in prompt
    assert "<STORY_FACTS>" in EPILOGUE_PROMPT_PATH.read_text(encoding="utf-8")


def test_prompt_says_nothing_is_established_before_the_first_summary():
    from story_designer.nodes.narrator import _build_system_prompt_for_narrator

    assert NO_FACTS_YET in _build_system_prompt_for_narrator(_state(story_facts=None))


def test_summarizer_stores_the_summary_and_merges_the_facts(monkeypatch):
    returned = TurnUpdate(
        event="Lisa offers to drive.",
        protagonist_decision="You accept.",
        story_facts=StoryFacts(
            cast=[CastMember(name="Lisa", role="bus driver", status="in the bus")],
            facts=["The roads are closed."],
        ),
    )

    class FakeLlm:
        def with_structured_output(self, *args, **kwargs):
            return self

        def with_retry(self, **kwargs):
            return self

        def invoke(self, messages):
            assert "Lisa: hairdresser at the salon" in messages[1].content
            return returned

    client_settings = {}

    def fake_client(**kwargs):
        client_settings.update(kwargs)
        return FakeLlm()

    monkeypatch.setattr(summarizer_module, "ChatAnthropic", fake_client)
    result = summarizer_module.summarizer(
        _state(story_lines=["--- x ---", "Narrator: Hi.", "Protagonist: Hello."])
    )

    assert client_settings == {
        "model": "claude-haiku-5-5",
        "max_tokens": 8192,
        "output_config": {"effort": "high"},
    }
    assert result["turn_summaries"][3].event == "Lisa offers to drive."
    assert result["story_facts"].cast[0].role == "hairdresser at the salon"
    assert result["story_facts"].facts == ["The roads are closed."]


def test_summarizer_sees_the_opening_scene():
    from story_designer.nodes.summarizer import _build_story_so_far

    content = _build_story_so_far(
        ["--- Your bakery opens at 4 a.m. ---", "Narrator: The oven is cold.", "Protagonist: I'll check it."],
        {},
    )
    assert content.startswith("Opening scene:\nYour bakery opens at 4 a.m.")
    assert "Latest turn:\nNarrator: The oven is cold." in content


def test_merge_matches_names_with_and_without_article():
    previous = StoryFacts(cast=[CastMember(name="the bus driver", role="driver", status="left")])
    update = StoryFacts(cast=[CastMember(name="Bus driver", role="mechanic", status="came back")])
    merged = merge_story_facts(previous, update)
    assert len(merged.cast) == 1
    assert merged.cast[0].role == "driver"
    assert merged.cast[0].status == "came back"
