from langchain_core.messages import AIMessage

from ..state import TutorState


def direct_message(state: TutorState) -> str:
    """Direct the message to the proper node."""
    if len(state.get("messages", [])) == 0:
        return "facilitator"
    return "reviewer"


def story_ending(state: TutorState) -> dict:
    """Present the story's ending once the learner has completed the final story state.

    The ending is written by the story designer's narrator, so it is used as the English
    message as is and then translated like any other facilitator message.
    """
    return {"messages_english": [AIMessage(content=state["ending"])]}
