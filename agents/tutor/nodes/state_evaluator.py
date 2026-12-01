"""State evaluator function for the tutor agent."""

import json
from functools import cache
from pathlib import Path

from langchain_aws import ChatBedrockConverse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.graph import END
from langgraph.types import Command

from ..models import LlmModel, StateEvaluatorOutput, TutorModel
from ..state import TutorState, story_state_to_dict
from .conversation import latest_turn

MODEL = TutorModel(model=LlmModel.AMAZON_NOVA_2_LITE, max_tokens=512)

# Bedrock Converse rejects a conversation whose first non-system message is not
# from the user, so a leading narrator message needs a user message before it.
_CONVERSATION_START = HumanMessage(content="(The story begins. Narrator's message follows.)")


def _get_system_prompt_for_state_evaluator(scenario: str) -> str:
    """Return the system prompt for the state evaluator."""
    prompt_path = Path(__file__).parent.parent / "prompts" / "state_evaluator.md"
    return prompt_path.read_text(encoding="utf-8").replace(
        "<STARTING_SCENARIO>", scenario
    )


@cache
def _llm():
    """Build the evaluator model once and reuse it across turns."""
    return (
        ChatBedrockConverse(model_id=MODEL.model, max_tokens=MODEL.max_tokens)
        .with_structured_output(
            StateEvaluatorOutput,
            method="function_calling",
        )
        .with_retry(stop_after_attempt=3)
    )


def state_evaluator(state: TutorState) -> Command:
    """Evaluate whether the user's latest response matches the current decision."""
    current_story_state = state.get("current_story_state", 1)
    story_state = story_state_to_dict(state["story_states"][current_story_state])

    llm = _llm()

    messages = [
        SystemMessage(content=_get_system_prompt_for_state_evaluator(state["scenario"])),
        SystemMessage(
            content=(
                "CURRENT STORY STATE:\n"
                f"{json.dumps(
                    {
                        'event': story_state['event'],
                        'user_action': story_state['user_action'],
                    },
                    ensure_ascii=False,
                )}"
            )
        ),
    ]
    # Only the latest exchange is needed to judge one decision: the narrator's
    # question and the learner's reply to it.
    try:
        turn = latest_turn(state.get("messages_english", []))
    except ValueError as error:
        raise ValueError(
            "State evaluator requires a latest English user message"
        ) from error
    if isinstance(turn[0], AIMessage):
        turn = [_CONVERSATION_START, *turn]
    messages.extend(turn)

    evaluation = llm.invoke(messages)
    user_decision_match = evaluation.user_decision_match
    next_story_state = current_story_state + int(user_decision_match)
    update = {
        "current_story_state": next_story_state,
        "story_complete": next_story_state not in state["story_states"],
    }

    # `pending_advance` stays set until the turn's story message is produced, so a
    # run that fails after this step can be resumed rather than lost.
    if not user_decision_match:
        return Command(update=update, goto="force_decision_gate")

    update["fallback_context"] = None
    update["fallback_attempts"] = 0
    if next_story_state in state["story_states"]:
        return Command(update=update, goto="facilitator")
    if state.get("ending"):
        return Command(update=update, goto="story_ending")
    # The run ends here without a new story message.
    update["pending_advance"] = False
    return Command[str](update=update, goto=END)
