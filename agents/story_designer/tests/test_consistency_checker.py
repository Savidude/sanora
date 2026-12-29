"""Tests for the consistency checker node and how the decider uses its verdicts."""

from story_designer.models.consistency import ConsistencyVerdict, DraftCheck, Problem
from story_designer.models.content import GrammarFinding, Phrase, PhraseAnalysis
from story_designer.models.facts import CastMember, StoryFacts
from story_designer.models.progress import GrammarConceptProgress, Progress
from story_designer.nodes import consistency_checker as checker_module
from story_designer.nodes.decider import decider


def _progress() -> Progress:
    return Progress(
        grammar_concept_progress=[
            GrammarConceptProgress(grammar_concept_code=code)
            for code in ("personal_pronouns", "to_be_verbs", "verb_forms")
        ],
        word_category_progress=[],
    )


def _phrase(content: str, *codes: str) -> Phrase:
    return Phrase(
        content=content,
        analysis=PhraseAnalysis(
            grammar_findings=[
                GrammarFinding(grammar_concept_code=c, matched_text="x") for c in codes
            ]
        ),
    )


def _state(phrases, checks, **extra):
    return {
        "story_lines": ["--- Your bus stops. ---"],
        "inspector_results": phrases,
        "consistency_results": checks,
        "progress": _progress(),
        "turn_count": 4,
        **extra,
    }


def test_decider_skips_a_draft_that_contradicts_the_story():
    rich_but_wrong = _phrase("Lisa the hairdresser drives the bus.", "personal_pronouns", "to_be_verbs")
    plain_but_right = _phrase("Mike the driver starts the bus.", "verb_forms")
    result = decider(
        _state(
            [rich_but_wrong, plain_but_right],
            [
                DraftCheck(content=rich_but_wrong.content, consistent=False, problems=["Lisa is a hairdresser."]),
                DraftCheck(content=plain_but_right.content, consistent=True),
            ],
        )
    )
    assert result["story_lines"][-1].endswith("Mike the driver starts the bus.")
    log = result["consistency_log"][-1]
    assert (log.turn, log.drafts, log.drafts_failed, log.chosen_failed) == (5, 2, 1, False)
    assert log.problems == ["Lisa is a hairdresser."]
    assert result["consistency_results"] is None


def test_decider_asks_for_new_drafts_when_all_fail():
    phrases = [_phrase("One."), _phrase("Two.")]
    checks = [
        DraftCheck(content="One.", consistent=False, problems=["a", "b"]),
        DraftCheck(content="Two.", consistent=False, problems=["b"]),
    ]
    result = decider(_state(phrases, checks))
    # Nothing is added to the story, and the failed drafts stay in the state as a fallback.
    assert result == {"narrator_candidates": None, "draft_feedback": ["a", "b"]}


def test_decider_uses_the_draft_with_fewest_problems_when_the_retry_fails_too():
    two = _phrase("Two problems.", "personal_pronouns", "to_be_verbs")
    one = _phrase("One problem.")
    result = decider(
        _state(
            [two, one],
            [
                DraftCheck(content=two.content, consistent=False, problems=["a", "b"]),
                DraftCheck(content=one.content, consistent=False, problems=["c"]),
            ],
            draft_feedback=["a", "b"],
        )
    )
    assert result["draft_feedback"] == []
    assert result["consistency_log"][-1].retried is True
    assert result["story_lines"][-1].endswith("One problem.")
    assert result["consistency_log"][-1].chosen_failed is True


def test_decider_still_works_without_checks():
    phrase = _phrase("A line.", "verb_forms")
    result = decider(_state([phrase], []))
    assert result["story_lines"][-1].endswith("A line.")
    assert result["consistency_log"][-1].drafts_failed == 0


class _FakeLlm:
    def __init__(self, verdict=None, error=None):
        self.verdict, self.error, self.messages = verdict, error, None

    def with_structured_output(self, *_args, **_kwargs):
        return self

    def with_retry(self, **_kwargs):
        return self

    def invoke(self, messages):
        self.messages = messages
        if self.error:
            raise self.error
        return self.verdict


def _checker_state():
    return {
        "_candidate_text": "Lisa drives the bus to the depot.",
        "story_lines": ["--- Your bus stops in the snow. ---", "Narrator: Lisa cuts hair.", "Protagonist: I wait."],
        "story_facts": StoryFacts(cast=[CastMember(name="Lisa", role="hairdresser", status="at the salon")]),
    }


def _problem(**overrides) -> Problem:
    fields = {
        "kind": "role",
        "draft_says": "Lisa drives the bus",
        "earlier_said": "Lisa: hairdresser",
        "explanation": "Lisa is a hairdresser, not a driver.",
    }
    return Problem(**{**fields, **overrides})


def _check(monkeypatch, *problems):
    fake = _FakeLlm(ConsistencyVerdict(problems=list(problems)))
    monkeypatch.setattr(checker_module, "ChatBedrockConverse", lambda **_kwargs: fake)
    return checker_module.consistency_checker(_checker_state())["consistency_results"][0], fake


def test_checker_sends_opening_facts_recent_turns_and_draft(monkeypatch):
    check, fake = _check(monkeypatch, _problem())

    human = fake.messages[1].content
    assert "OPENING SCENE:\nYour bus stops in the snow." in human
    assert "- Lisa: hairdresser. Now: at the salon" in human
    assert "Narrator: Lisa cuts hair." in human
    assert human.endswith("NEW NARRATOR DRAFT:\nLisa drives the bus to the depot.")
    assert check.consistent is False
    assert check.problems[0].startswith("[role] Lisa is a hairdresser, not a driver.")


def test_problems_with_quotes_that_cannot_be_found_are_dropped(monkeypatch):
    invented_earlier = _problem(kind="contradiction", earlier_said="Lisa has never driven anything")
    invented_draft = _problem(draft_says="Lisa crashes the bus")
    check, _ = _check(monkeypatch, invented_earlier, invented_draft)
    assert check.consistent is True and check.problems == []


def test_quotes_may_differ_slightly_from_the_text(monkeypatch):
    # Different case, punctuation and one changed word still count as a quote.
    check, _ = _check(monkeypatch, _problem(draft_says="lisa drives the bus, to a depot"))
    assert check.consistent is False


def test_narrator_voice_needs_no_earlier_quote(monkeypatch):
    check, _ = _check(
        monkeypatch, _problem(kind="narrator_voice", draft_says="Lisa drives", earlier_said="")
    )
    assert check.consistent is False


def test_a_failed_check_does_not_fail_the_story(monkeypatch):
    fake = _FakeLlm(error=RuntimeError("throttled"))
    monkeypatch.setattr(checker_module, "ChatBedrockConverse", lambda **_kwargs: fake)
    assert checker_module.consistency_checker(_checker_state())["consistency_results"][0].consistent is True


def test_an_unparsed_verdict_does_not_fail_the_story(monkeypatch):
    fake = _FakeLlm(verdict=None)
    monkeypatch.setattr(checker_module, "ChatBedrockConverse", lambda **_kwargs: fake)
    assert checker_module.consistency_checker(_checker_state())["consistency_results"][0].consistent is True


def test_state_keeps_the_checker_results():
    # LangGraph drops any key a node returns that is not in the state, without an error. If
    # these keys go missing, the checker still runs but the decider never sees its results.
    from story_designer.state import StoryState

    assert {
        "consistency_results",
        "consistency_log",
        "draft_feedback",
        "reply_log",
        "ending_problems",
    } <= set(StoryState.__annotations__)
