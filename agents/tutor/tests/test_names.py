"""Tests for giving the story's people names common in the language being taught."""

from unittest.mock import MagicMock, patch

from langchain_core.messages import HumanMessage, SystemMessage

from tutor import names
from tutor.models import NameLocalizerOutput, NameMapping

SCENARIO = "Your friend Mia calls from Miami. Mia's train is late."
ENDING = "Mia hugs you, and Dr. Lisa Park waves."
STORY_STATES = {
    1: {"event": "Mia asks you to meet Lisa.", "user_action": "Call Lisa"},
    2: {"event": "Dr. Park opens the door.", "user_action": "Thank Dr. Park"},
}
CHARACTERS = ["Mia", "Dr. Lisa Park", "the bus driver"]


def _llm(*pairs: tuple[str, str]) -> MagicMock:
    llm = MagicMock()
    llm.with_structured_output.return_value = llm
    llm.with_retry.return_value = llm
    llm.invoke.return_value = NameLocalizerOutput(
        names=[NameMapping(original=o, also_english_word=False, localized=l) for o, l in pairs]
    )
    return llm


def _localize(llm: MagicMock, **overrides) -> names.LocalizedStory:
    arguments = {
        "scenario": SCENARIO,
        "ending": ENDING,
        "story_states": STORY_STATES,
        "characters": CHARACTERS,
    }
    arguments.update(overrides)
    with patch.object(names, "ChatBedrockConverse", return_value=llm):
        return names.localize_story(**arguments)


def test_renames_the_scenario_states_and_ending():
    story = _localize(_llm(("Mia", "Aino"), ("Lisa", "Liisa"), ("Park", "Virtanen")))

    assert story.scenario == "Your friend Aino calls from Miami. Aino's train is late."
    assert story.ending == "Aino hugs you, and Dr. Liisa Virtanen waves."
    assert story.story_states[1] == {
        "event": "Aino asks you to meet Liisa.",
        "user_action": "Call Liisa",
    }
    assert story.story_states[2]["event"] == "Dr. Virtanen opens the door."
    assert story.name_map == {"Mia": "Aino", "Lisa": "Liisa", "Park": "Virtanen"}


def test_renames_states_that_use_the_old_field_name():
    legacy = {1: {"event": "Mia waits.", "protagonist_decision": "Wave to Mia"}}

    story = _localize(_llm(("Mia", "Aino")), story_states=legacy)

    assert story.story_states[1]["event"] == "Aino waits."
    assert story.story_states[1]["user_action"] == "Wave to Aino"


def test_replaces_only_whole_words():
    story = _localize(_llm(("Mia", "Aino")))

    assert "Miami" in story.scenario


def test_drops_words_that_are_not_part_of_a_cast_name():
    story = _localize(_llm(("Mia", "Aino"), ("train", "juna"), ("Dr.", "Tri")))

    assert story.name_map == {"Mia": "Aino"}
    assert "train" in story.scenario
    assert "Dr." in story.ending


def test_drops_lowercase_words_from_descriptions():
    story = _localize(_llm(("bus", "Bussi"), ("driver", "Kuski")))

    assert story.name_map == {}


def test_two_people_never_get_the_same_name():
    story = _localize(_llm(("Mia", "Aino"), ("Lisa", "Aino")))

    assert story.name_map == {"Mia": "Aino"}
    assert "Lisa" in story.ending


def test_a_new_name_is_never_one_already_in_the_story():
    story = _localize(_llm(("Lisa", "Mia")))

    assert story.name_map == {}
    assert story.scenario == SCENARIO


def test_a_new_name_is_not_replaced_again():
    text = names.apply_name_map("Lisa met Anna.", {"Lisa": "Anna", "Anna": "Liisa"})

    assert text == "Anna met Liisa."


def test_names_the_model_leaves_out_stay_unchanged():
    story = _localize(
        _llm(("Mia", "Aino")),
        scenario="Will says hello. Will you answer?",
        characters=["Mia", "Will"],
    )

    assert story.scenario == "Will says hello. Will you answer?"


def test_a_failed_call_keeps_the_english_names():
    llm = _llm()
    llm.invoke.side_effect = RuntimeError("Bedrock is down")

    story = _localize(llm)

    assert story.scenario == SCENARIO
    assert story.story_states is STORY_STATES
    assert story.name_map == {}


def test_no_answer_keeps_the_english_names():
    llm = _llm()
    llm.invoke.return_value = None

    assert _localize(llm).name_map == {}


def test_a_story_without_a_cast_makes_no_call():
    llm = _llm(("Mia", "Aino"))

    story = _localize(llm, characters=[])

    llm.invoke.assert_not_called()
    assert story.scenario == SCENARIO


def test_the_prompt_names_the_language_and_lists_the_people():
    llm = _llm(("Mia", "Aino"))

    _localize(llm, language="Swedish")

    system, human = llm.invoke.call_args.args[0]
    assert isinstance(system, SystemMessage) and isinstance(human, HumanMessage)
    assert "Swedish" in system.content
    assert "<TARGET_LANGUAGE>" not in system.content
    assert "- Dr. Lisa Park" in human.content
    assert "What you do: Call Lisa" in human.content


def test_a_name_the_model_marks_as_a_word_is_never_replaced():
    llm = _llm(("Mia", "Aino"))
    llm.invoke.return_value.names.append(
        NameMapping(original="Lisa", also_english_word=True, localized="Liisa")
    )

    story = _localize(llm)

    assert story.name_map == {"Mia": "Aino"}
    assert "Lisa" in story.ending


def test_a_name_the_story_also_uses_as_a_word_is_never_replaced():
    story = _localize(
        _llm(("Will", "Jussi"), ("Hope", "Anna"), ("Ben", "Pekka")),
        scenario="Will knocks. Will you help? Ben says you will. Hope waves.",
        ending="",
        story_states={1: {"event": "I hope so, says Ben.", "user_action": "Thank Ben"}},
        characters=["Will", "Hope", "Ben"],
    )

    assert story.name_map == {"Ben": "Pekka"}
    assert story.scenario == "Will knocks. Will you help? Pekka says you will. Hope waves."


def test_a_word_name_the_story_never_uses_as_a_word_is_left_to_the_model():
    story = _localize(
        _llm(("Grace", "Marja")),
        scenario="Grace waves.",
        ending="",
        story_states={},
        characters=["Grace"],
    )

    assert story.name_map == {"Grace": "Marja"}
