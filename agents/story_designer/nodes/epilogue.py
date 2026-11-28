"""Epilogue node: the narrator's final line that brings the story to a conclusion."""

from pathlib import Path

from common.logger import get_logger
from langchain_aws import ChatBedrockConverse

from ..characters import NARRATOR, PROTAGONIST, build_messages_for_character
from ..state import StoryState
from .util import extract_text

logger = get_logger(__name__)

EPILOGUE_PROMPT_PATH = (
    Path(__file__).parent.parent / "prompts" / "narrator_epilogue_prompt.md"
)
EPILOGUE_TEMPERATURE = 0.5
EPILOGUE_TURN_NOTE = (
    "The user's character has taken their final action. Write the ending of the "
    "story now. Do not ask a question."
)


def narrator_epilogue(state: StoryState) -> dict:
    """Have the narrator write the ending of the story, so that the narrator always gets the
    last word after the protagonist's final action.

    The epilogue is not analysed for grammar concepts and is not part of the turn summaries:
    it is stored separately as ``ending``. If the narrator fails to produce an ending, the
    story is wrapped up without one rather than failing the whole run.
    """
    llm = ChatBedrockConverse(
        model_id=NARRATOR.model,
        max_tokens=NARRATOR.max_tokens,
        temperature=EPILOGUE_TEMPERATURE,
    )

    messages = build_messages_for_character(
        story_lines=state.get("story_lines", []),
        speaker_name=NARRATOR.name,
        other_name=PROTAGONIST.name,
        system_prompt=EPILOGUE_PROMPT_PATH.read_text(encoding="utf-8"),
        turn_note=EPILOGUE_TURN_NOTE,
    )

    ending = ""
    # Sometimes the LLM might return an empty response, so we retry a few times before giving up
    for attempt in range(3):
        response = llm.invoke(messages)
        ending = extract_text(response.content).strip()
        if ending:
            break
        logger.warning(
            "Narrator returned an empty epilogue",
            extra={
                "attempt": attempt + 1,
                "stop_reason": response.response_metadata.get("stopReason"),
            },
        )

    if not ending:
        logger.error("Narrator failed to produce an epilogue; wrapping up without one")
        return {"ending": ""}

    return {
        "story_lines": list(state.get("story_lines", []))
        + [f"{NARRATOR.name}: {ending}"],
        "ending": ending,
    }
