"""Facilitator function for the tutor agent."""

import json
from functools import cache
from pathlib import Path
from typing import Literal

from langchain_anthropic import ChatAnthropic
from langchain_aws import ChatBedrockConverse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.types import Command

from ..state import TutorState, story_state_to_dict
from ..models import (
    FallbackContext,
    FallbackForcedOutput,
    FallbackNudgeOutput,
    LlmModel,
    NudgeCheckOutput,
    NudgeDraft,
    TutorModel,
)
from .conversation import latest_user_message, story_history

# Haiku 5.5 thinks before it answers, and its thinking counts toward max_tokens, so
# the limits are far above the length of the replies. The effort sets how much it thinks.
FACILITATOR_MODEL = TutorModel(
    model=LlmModel.ANTHROPIC_CLAUDE_HAIKU_5_5, max_tokens=4096
)
# At low and medium, most replies broke the prompt's length rules (two sentences, under
# 40 words). High adds about 1.5 seconds to the learner's wait.
FACILITATOR_EFFORT = "high"

NUDGE_MODEL = TutorModel(model=LlmModel.ANTHROPIC_CLAUDE_HAIKU_5_5, max_tokens=4096)
# The nudge checker accepted as many nudges as at medium, and the slowest were faster.
NUDGE_EFFORT = "low"

FORCED_MODEL = TutorModel(model=LlmModel.ANTHROPIC_CLAUDE_HAIKU_5_5, max_tokens=2048)
# The event and the forced action are given, and the learner waits.
FORCED_EFFORT = "low"

NUDGE_CHECKER_MODEL = TutorModel(model=LlmModel.OPENAI_GPT_OSS_120B, max_tokens=4096)
# The learner waits for the check. High took almost twice as long for about the
# same accuracy, and low rejected more good nudges.
NUDGE_CHECKER_REASONING = "medium"

# How many times a nudge is written before its narration is dropped.
MAX_NUDGE_ATTEMPTS = 2

# How many narrator messages a nudge sees, so it can vary its wording and stay
# consistent with obstacles that earlier nudges invented.
RECENT_NARRATION_LIMIT = 5

# What a nudge opens with. Nudges take turns through these because the model
# falls back on one sentence pattern when it is only asked to vary its wording.
NUDGE_OPENINGS = (
    "what another person or an animal in the scene does or says",
    "something the user hears, sees, or feels in this place",
    "the object or place the user's idea depends on",
)


# Each model is built on first use and reused across turns, so the underlying
# client and its credential resolution are not repeated on every call.
@cache
def _facilitator_llm():
    return ChatAnthropic(
        model=FACILITATOR_MODEL.model.value,
        max_tokens=FACILITATOR_MODEL.max_tokens,
        output_config={"effort": FACILITATOR_EFFORT},
    )


@cache
def _nudge_llm():
    return ChatAnthropic(
        model=NUDGE_MODEL.model.value,
        max_tokens=NUDGE_MODEL.max_tokens,
        output_config={"effort": NUDGE_EFFORT},
    ).with_structured_output(
        FallbackNudgeOutput,
        method="json_schema",
    )


@cache
def _nudge_checker_llm():
    return (
        ChatBedrockConverse(
            model_id=NUDGE_CHECKER_MODEL.model,
            max_tokens=NUDGE_CHECKER_MODEL.max_tokens,
            temperature=0,
            additional_model_request_fields={
                "reasoning_effort": NUDGE_CHECKER_REASONING
            },
        )
        # With function calling, the model sometimes answers in plain text.
        .with_structured_output(NudgeCheckOutput, method="json_schema")
        .with_retry(stop_after_attempt=3)
    )


@cache
def _forced_llm():
    return ChatAnthropic(
        model=FORCED_MODEL.model.value,
        max_tokens=FORCED_MODEL.max_tokens,
        output_config={"effort": FORCED_EFFORT},
    ).with_structured_output(
        FallbackForcedOutput,
        method="json_schema",
    )


def _get_system_prompt_for_facilitator(scenario: str) -> str:
    """Return the system prompt for the facilitator."""
    facilitator_prompt_path = (
        Path(__file__).parent.parent / "prompts" / "facilitator_prompt.md"
    )
    return facilitator_prompt_path.read_text(encoding="utf-8").replace(
        "<STARTING_SCENARIO>", scenario
    )


def _get_system_prompt_for_nudge(scenario: str) -> str:
    """Return the system prompt for a non-advancing fallback nudge."""
    nudge_prompt_path = (
        Path(__file__).parent.parent / "prompts" / "nudge_facilitator.md"
    )
    return nudge_prompt_path.read_text(encoding="utf-8").replace(
        "<STARTING_SCENARIO>", scenario
    )


def _get_system_prompt_for_nudge_checker() -> str:
    """Return the system prompt for checking a nudge against the whole story."""
    checker_prompt_path = (
        Path(__file__).parent.parent / "prompts" / "nudge_checker.md"
    )
    return checker_prompt_path.read_text(encoding="utf-8")


def _get_system_prompt_for_forced_facilitator(scenario: str) -> str:
    """Return the system prompt for a forced story continuation."""
    forced_prompt_path = (
        Path(__file__).parent.parent / "prompts" / "forced_facilitator.md"
    )
    return forced_prompt_path.read_text(encoding="utf-8").replace(
        "<STARTING_SCENARIO>", scenario
    )


def _get_upcoming_story(
    state: TutorState, current_story_state: int
) -> list[dict[str, str]]:
    """Return the events and decisions that follow the current state."""
    upcoming = []
    for story_state_number in sorted(state["story_states"]):
        if story_state_number <= current_story_state:
            continue

        next_story_state = story_state_to_dict(
            state["story_states"][story_state_number]
        )
        upcoming.append(
            {
                "state": str(story_state_number),
                "event": next_story_state["event"],
                "user_action": next_story_state["user_action"],
            }
        )
    return upcoming


def _get_recent_narration(state: TutorState) -> list[str]:
    """Return the narrator's latest messages, oldest first."""
    narration = [
        message.content
        for message in state.get("messages_english", [])
        if isinstance(message, AIMessage)
    ]
    return narration[-RECENT_NARRATION_LIMIT:]


def _get_nudge_opening(state: TutorState) -> str:
    """Return the next opening, moving on by one with every narrator message."""
    narrator_messages = sum(
        isinstance(message, AIMessage) for message in state.get("messages_english", [])
    )
    return NUDGE_OPENINGS[narrator_messages % len(NUDGE_OPENINGS)]


def facilitator(state: TutorState) -> dict:
    """Facilitate the tutor's turn"""
    llm = _facilitator_llm()

    current_story_state = state["current_story_state"]
    story_state = story_state_to_dict(state["story_states"][current_story_state])
    previous_states = story_history(state, current_story_state)
    messages = [
        SystemMessage(content=_get_system_prompt_for_facilitator(state["scenario"])),
    ]
    if previous_states:
        messages.append(
            SystemMessage(
                content=(
                    "TRUSTED STORY HISTORY (earlier states, in order):\n"
                    f"{json.dumps(previous_states, ensure_ascii=False)}"
                )
            )
        )
    messages.append(
        SystemMessage(
            content=(
                "AUTHORITATIVE CURRENT STORY CONTEXT:\n"
                f"{json.dumps(
                    {
                        'event': story_state['event'],
                        'expected_user_action': story_state['user_action'],
                    },
                    ensure_ascii=False,
                )}"
            )
        )
    )
    messages.append(
        SystemMessage(
            content=(
                "TURN BOUNDARY: Narrate the current event before the "
                "expected_user_action. Do not perform that action, continue "
                "past it, or invent its consequences. Ask the user to choose "
                "the expected_user_action."
            )
        )
    )

    # The Anthropic API needs at least one user message.
    messages.append(HumanMessage(content="Narrate the current event now."))

    response = llm.invoke(messages)
    # The content can also hold thinking blocks; only the text is the narration.
    narration = str(response.text).strip()
    if not narration:
        # Refused, or cut off while thinking. Failing here lets the step be retried.
        raise RuntimeError(
            "The facilitator returned no text (stop reason: "
            f"{response.response_metadata.get('stop_reason')})"
        )
    return {
        "messages_english": [AIMessage(content=narration)],
    }


def _nudge_instruction(state: TutorState, rejected: NudgeDraft | None) -> str:
    """Return the request for a nudge, or for a new version of a rejected one."""
    instruction = (
        "Write the structured nudge now. Open the narration with "
        f"{_get_nudge_opening(state)}. Give a reason that belongs to this story "
        "and differs from the recent narration. Then make the trusted "
        "user_action feel like a natural next step."
    )
    if rejected is None:
        return instruction
    return (
        f"{instruction}\n\n"
        f"Your previous version was: {rejected.text}\n"
        f"It does not fit the story: {rejected.problem}\n"
        "Write a new version with a different reason."
    )


def _write_nudge(state: TutorState, story_state: dict[str, str]) -> NudgeDraft:
    """Draft a non-advancing nudge for the user's response.

    The writer is not given the upcoming story, because it leaks what it can see.
    The nudge checker reads it instead.
    """
    rejected = state.get("nudge_draft")
    messages = [
        SystemMessage(content=_get_system_prompt_for_nudge(state["scenario"])),
        SystemMessage(
            content=json.dumps(
                {
                    "event": story_state["event"],
                    "user_action": story_state["user_action"],
                    "story_so_far": story_history(
                        state, state.get("current_story_state", 1)
                    ),
                    "recent_narration": _get_recent_narration(state),
                },
                ensure_ascii=False,
            )
        ),
    ]
    user_message = latest_user_message(state)
    if user_message is not None:
        messages.append(user_message)
    messages.append(HumanMessage(content=_nudge_instruction(state, rejected)))

    response = _nudge_llm().invoke(messages)
    narration = response.narration.strip()
    question = response.question.strip()
    if narration and narration[-1] not in ".!?":
        narration += "."
    if question and not question.endswith("?"):
        question += "?"
    return NudgeDraft(
        narration=narration,
        question=question,
        attempt=rejected.attempt + 1 if rejected else 1,
    )


def _forced_fallback_facilitator(
    state: TutorState,
    story_state: dict[str, str],
    fallback_context: FallbackContext,
) -> dict:
    """Generate a creative continuation after the trusted action was forced."""
    llm = _forced_llm()
    user_message = latest_user_message(state)
    latest_user_choice = (
        user_message.content if user_message is not None else ""
    )
    messages = [
        SystemMessage(
            content=_get_system_prompt_for_forced_facilitator(state["scenario"])
        )
    ]
    messages.append(
        SystemMessage(
            content=json.dumps(
                {
                    **story_state,
                    "user_choice": latest_user_choice,
                    "fallback_mode": fallback_context.mode,
                    "forced_action": fallback_context.forced_action,
                },
                ensure_ascii=False,
            )
        )
    )
    messages.append(HumanMessage(content="Write the forced continuation now."))

    response = llm.invoke(messages)
    acknowledgement = response.acknowledgement.strip()
    continuation = response.continuation.strip()
    if acknowledgement and acknowledgement[-1] not in ".!?":
        acknowledgement += "."
    if continuation and "?" not in continuation:
        continuation = continuation.rstrip(".!?") + "?"
    return {
        "messages_english": [
            AIMessage(content=f"{acknowledgement} {continuation}".strip())
        ],
        "fallback_context": None,
    }


def fallback_facilitator(
    state: TutorState,
) -> Command[Literal["nudge_checker", "translator"]]:
    """Write the reply to a response that does not match the story.

    A nudge is only a draft until the nudge checker accepts it.
    """
    current_story_state = state.get("current_story_state", 1)
    story_state = story_state_to_dict(state["story_states"][current_story_state])
    fallback_context = state.get("fallback_context") or FallbackContext(
        mode="nudge",
        forced_action=None,
    )

    if fallback_context.mode == "nudge":
        return Command(
            update={"nudge_draft": _write_nudge(state, story_state)},
            goto="nudge_checker",
        )
    return Command(
        update=_forced_fallback_facilitator(state, story_state, fallback_context),
        goto="translator",
    )


def _check_nudge(state: TutorState, draft: NudgeDraft) -> NudgeCheckOutput:
    """Ask the model whether the draft fits the rest of the story."""
    current_story_state = state.get("current_story_state", 1)
    story_state = story_state_to_dict(state["story_states"][current_story_state])
    user_message = latest_user_message(state)
    context = {
        "story_so_far": story_history(state, current_story_state),
        "event": story_state["event"],
        "user_action": story_state["user_action"],
        "later_events": _get_upcoming_story(state, current_story_state),
        "ending": state.get("ending", ""),
        "user_response": user_message.content if user_message else "",
        "message": draft.text,
    }
    return _nudge_checker_llm().invoke(
        [
            SystemMessage(content=_get_system_prompt_for_nudge_checker()),
            HumanMessage(content=json.dumps(context, ensure_ascii=False)),
        ]
    )


def nudge_checker(
    state: TutorState,
) -> Command[Literal["fallback_facilitator", "translator"]]:
    """Accept the drafted nudge as the story message, or send it back once."""
    draft = state["nudge_draft"]
    check = _check_nudge(state, draft)

    if not check.is_valid and draft.attempt < MAX_NUDGE_ATTEMPTS:
        return Command(
            update={"nudge_draft": draft.model_copy(update={"problem": check.problem})},
            goto="fallback_facilitator",
        )

    # A plain question is better than a reason that breaks the story.
    nudge = draft.text if check.is_valid else draft.question or draft.text
    return Command(
        update={
            "messages_english": [AIMessage(content=nudge)],
            "nudge_draft": None,
            "fallback_context": None,
        },
        goto="translator",
    )
