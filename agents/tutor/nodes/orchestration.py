from langchain_core.messages import AIMessage

from ..state import TutorState


def direct_message(state: TutorState) -> str:
    """Direct the message to the proper node.

    A learner turn runs in two graph invocations so the review can be shown before
    the story continues:

    1. The learner's message is added and routed to the reviewer, which ends the
       run and sets `pending_advance`.
    2. A run started while `pending_advance` is set continues the story from the
       state evaluator. The flag is cleared once the story message is produced.
    """
    if state.get("pending_advance", False):
        return "state_evaluator"
    if len(state.get("messages", [])) == 0:
        return "facilitator"
    return "reviewer"


def story_ending(state: TutorState) -> dict:
    """Present the story's ending once the learner has completed the final story state.

    The ending is written by the story designer's narrator, so it is used as the English
    message as is and then translated like any other facilitator message.
    """
    return {"messages_english": [AIMessage(content=state["ending"])]}
