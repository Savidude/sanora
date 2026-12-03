"""Tests for giving each narrator candidate its own focus grammar concepts."""

from story_designer.models.progress import GrammarConceptProgress, Progress
from story_designer.nodes.narrator import (
    GRAMMAR_TARGETS_PER_CANDIDATE,
    STORY_TEMPERATURES,
    _assign_grammar_targets,
    _build_system_prompt_for_narrator,
    narrator_fan_out,
)

CODES = [
    "to_be_verbs",
    "plural",
    "imperative_form",
    "simple_past_tense",
    "how_many_adjective",
    "comitative_case",
    "spatial_deixis",
    "where_to_where_from",
    "demonstrative_pronouns",
    "negative_sentences",
]


def _state(codes: list[str], identified: set[str] = frozenset(), **overrides) -> dict:
    state = {
        "story_lines": ["--- A quiet train station at night. ---"],
        "progress": Progress(
            grammar_concept_progress=[
                GrammarConceptProgress(grammar_concept_code=c, identified=c in identified)
                for c in codes
            ],
            word_category_progress=[],
        ),
        "turn_count": 2,
        "wind_down": False,
    }
    state.update(overrides)
    return state


def test_targets_are_disjoint_when_there_are_enough_concepts():
    groups = _assign_grammar_targets(CODES, candidates=3, per_candidate=3)

    assert [len(g) for g in groups] == [3, 3, 3]
    flat = [c for g in groups for c in g]
    assert len(set(flat)) == 9
    assert set(flat) <= set(CODES)


def test_every_candidate_gets_targets_when_few_concepts_remain():
    groups = _assign_grammar_targets(["plural", "comitative_case"], 3, 3)

    assert all(groups)
    assert all(len(set(g)) == len(g) for g in groups)
    assert {c for g in groups for c in g} == {"plural", "comitative_case"}


def test_no_targets_when_everything_is_covered():
    assert _assign_grammar_targets([], 3, 3) == [[], [], []]


def test_fan_out_only_targets_unused_concepts():
    state = _state(CODES, identified={"to_be_verbs", "plural"})
    sends = narrator_fan_out(state)

    assert len(sends) == len(STORY_TEMPERATURES)
    for send in sends:
        targets = send.arg["_grammar_targets"]
        assert len(targets) == GRAMMAR_TARGETS_PER_CANDIDATE
        assert not {"to_be_verbs", "plural"} & set(targets)


def test_prompt_shows_only_the_focus_concept():
    prompt = _build_system_prompt_for_narrator(
        _state(CODES, _grammar_targets=["comitative_case"])
    )

    assert "GRAMMAR FOR THIS TURN" in prompt
    assert "comitative_case" in prompt
    # The other unused concepts are not listed: the inspector checks them anyway.
    assert "spatial_deixis" not in prompt
    assert "plural" not in prompt
    assert "<GRAMMAR_FOCUS>" not in prompt
    assert "<GRAMMAR_TARGETS>" not in prompt


def test_prompt_has_no_grammar_section_once_everything_is_covered():
    prompt = _build_system_prompt_for_narrator(
        _state(CODES, identified=set(CODES), _grammar_targets=[])
    )

    assert "GRAMMAR FOR THIS TURN" not in prompt
    assert "BUILDING THE STORY" in prompt
    assert "<GRAMMAR_FOCUS>" not in prompt


def test_prompt_says_the_user_is_the_openings_main_character():
    prompt = _build_system_prompt_for_narrator(_state(CODES))
    assert "THE USER'S CHARACTER" in prompt


def test_inspector_drops_codes_that_are_not_in_the_curriculum():
    from story_designer.models.content import GrammarFinding, PhraseAnalysis
    from story_designer.nodes.inspector import _drop_unknown_findings

    analysis = PhraseAnalysis(
        grammar_findings=[
            GrammarFinding(grammar_concept_code="plural", matched_text="cats"),
            GrammarFinding(grammar_concept_code="adjectives", matched_text="big"),
        ]
    )
    cleaned = _drop_unknown_findings(analysis, _state(CODES)["progress"])

    assert [f.grammar_concept_code for f in cleaned.grammar_findings] == ["plural"]


def test_protagonist_prompt_forbids_talking_about_itself_by_name():
    from story_designer.nodes.protagonist import PROMPTS_DIR as PROTAGONIST_PROMPTS

    prompt = (PROTAGONIST_PROMPTS / "protagonist_prompt.md").read_text(encoding="utf-8")
    assert "Never say your own name" in prompt
