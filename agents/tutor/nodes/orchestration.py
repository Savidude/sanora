from ..state import TutorState


def direct_message(state: TutorState) -> str:
    """Direct the message to the proper node."""
    if len(state.get("messages", [])) == 0:
        return "facilitator"
    return "reviewer"
