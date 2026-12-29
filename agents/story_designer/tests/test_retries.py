"""Tests for past decisions in the prompts, and for writing a line again after a failed check."""

from langchain_core.messages import AIMessage
from sanora_contracts import StoryTurnSummary

from story_designer.models.consistency import (
    ConsistencyVerdict,
    Problem,
    ReplyProblem,
    ReplyVerdict,
)
from story_designer.models.content import PhraseAnalysis
from story_designer.models.facts import StoryFacts, TurnUpdate
from story_designer.narration.decisions import NO_DECISIONS_YET, past_decisions_for_prompt
from story_designer.nodes import consistency_checker as checker_module
from story_designer.nodes import epilogue as epilogue_module
from story_designer.nodes import inspector as inspector_module
from story_designer.nodes import narrator as narrator_module
from story_designer.nodes import orchestration as orchestration_module
from story_designer.nodes import protagonist as protagonist_module
from story_designer.nodes import summarizer as summarizer_module

KEEP = "You decide to keep the stone."


def _state(**overrides) -> dict:
    return {
        "story_lines": [
            "--- You look for a stone. ---",
            "Narrator: You find it. Will you take it?",
            "Protagonist: I'll keep the stone.",
            "Narrator: Will you place the stone by the tree?",
        ],
        "turn_summaries": {
            2: StoryTurnSummary(event="e", protagonist_decision=KEEP),
            1: StoryTurnSummary(event="e", protagonist_decision="You look for the stone."),
        },
        "turn_count": 2,
        **overrides,
    }


class _Writer:
    """Returns the given answers in order and records the messages it was sent."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, **_kwargs):
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        return AIMessage(content=self.answers.pop(0))


class _Structured:
    """A structured-output model whose answer is computed from the last message."""

    def __init__(self, answer):
        self.answer = answer

    def __call__(self, **_kwargs):
        return self

    def with_structured_output(self, *_args, **_kwargs):
        return self

    def with_retry(self, **_kwargs):
        return self

    def invoke(self, messages):
        return self.answer(messages[-1].content)


def _patch(monkeypatch, module, llm, name="ChatBedrockConverse"):
    monkeypatch.setattr(module, name, llm)


def _reversal(text):
    problem = ReplyProblem(
        kind="reversal",
        draft_says="place the stone",
        earlier_said="keep the stone",
        explanation="You decided to keep it.",
    )
    reply = text.split("NEW REPLY:\n")[-1]
    return ReplyVerdict(problems=[problem] if "place the stone" in reply else [])


def test_decisions_are_listed_in_order():
    assert past_decisions_for_prompt(_state()["turn_summaries"]) == (
        f"- Turn 1: You look for the stone.\n- Turn 2: {KEEP}"
    )
    assert past_decisions_for_prompt(None) == NO_DECISIONS_YET


def test_everyone_sees_the_decisions(monkeypatch):
    protagonist, narrator, ending = _Writer("I go home."), _Writer("You go."), _Writer("The end.")
    _patch(monkeypatch, protagonist_module, protagonist)
    _patch(monkeypatch, narrator_module, narrator)
    _patch(monkeypatch, epilogue_module, ending)
    checked = []
    _patch(
        monkeypatch,
        checker_module,
        _Structured(lambda text: checked.append(text) or ConsistencyVerdict()),
    )
    state = _state(wind_down=True, wind_down_start_turn=2)
    protagonist_module.protagonist_turn(state)
    narrator_module.narrator_variation(state)
    epilogue_module.narrator_epilogue(state)

    for writer in (protagonist, narrator, ending):
        prompt = writer.calls[0][0].content
        assert KEEP in prompt and "<PAST_DECISIONS>" not in prompt
    assert len(checked) == 2 and all(KEEP in text for text in checked)


def test_protagonist_rewrites_a_reply_that_reverses_a_decision(monkeypatch):
    writer = _Writer("I'll place the stone by the tree.", "No, I'm taking it home.")
    _patch(monkeypatch, protagonist_module, writer)
    _patch(monkeypatch, checker_module, _Structured(_reversal))

    result = protagonist_module.protagonist_turn(_state())

    assert result["story_lines"][-1] == "Protagonist: No, I'm taking it home."
    assert result["turn_count"] == 3
    assert "You decided to keep it." in writer.calls[1][-1].content
    log = result["reply_log"][-1]
    assert log.turn == 3 and len(log.problems) == 1 and log.problems_kept == []


def test_protagonist_gets_only_one_retry(monkeypatch):
    writer = _Writer("I'll place the stone here.", "I'll place the stone there.")
    _patch(monkeypatch, protagonist_module, writer)
    _patch(monkeypatch, checker_module, _Structured(_reversal))

    result = protagonist_module.protagonist_turn(_state())

    assert len(writer.calls) == 2
    assert len(result["reply_log"][-1].problems_kept) == 1


def _draft_verdict(text):
    draft = text.split("NEW NARRATOR DRAFT")[-1]
    problem = Problem(
        kind="reversal",
        draft_says="You leave the stone",
        earlier_said="You look for a stone",
        explanation="No reason to leave it.",
    )
    return ConsistencyVerdict(problems=[problem] if "You leave the stone" in draft else [])


def test_epilogue_is_rewritten_when_it_contradicts_the_story(monkeypatch):
    writer = _Writer("You leave the stone.", "You carry it home.")
    _patch(monkeypatch, epilogue_module, writer)
    _patch(monkeypatch, checker_module, _Structured(_draft_verdict))

    result = epilogue_module.narrator_epilogue(_state())

    assert result["ending"] == "You carry it home." and result["ending_problems"] == []
    assert "No reason to leave it." in writer.calls[1][-1].content


def test_graph_writes_new_drafts_once_when_all_fail(monkeypatch):
    """Runs the real graph for one turn: three bad drafts, then three good ones."""
    from story_designer.graph import graph

    monkeypatch.setenv("MAX_STORY_TURNS", "1")
    narrator = _Writer(*["You leave the stone. Go?"] * 3, *["You see a cat. Pet it?"] * 3)
    _patch(monkeypatch, narrator_module, narrator)
    _patch(monkeypatch, protagonist_module, _Writer("I'll pet it."))
    _patch(monkeypatch, epilogue_module, _Writer("The cat purrs."))
    _patch(monkeypatch, orchestration_module, _Writer("Cat"))
    _patch(monkeypatch, checker_module, _Structured(_draft_verdict))
    _patch(
        monkeypatch,
        inspector_module,
        _Structured(lambda _text: PhraseAnalysis()),
        "ChatGoogleGenerativeAI",
    )
    update = TurnUpdate(event="e", protagonist_decision="d", story_facts=StoryFacts())
    _patch(monkeypatch, summarizer_module, _Structured(lambda _text: update), "ChatAnthropic")

    result = graph.invoke({"story_opening": "You look for a stone."})

    assert len(narrator.calls) == 6
    assert "No reason to leave it." in narrator.calls[-1][-1].content
    assert result["story_lines"][1:] == [
        "Narrator: You see a cat. Pet it?",
        "Protagonist: I'll pet it.",
        "Narrator: The cat purrs.",
    ]
    [log] = result["consistency_log"]
    assert (log.drafts, log.drafts_failed, log.retried, log.chosen_failed) == (6, 3, True, False)
