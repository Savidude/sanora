"""Custom exceptions for the API module."""


class AgentInvocationError(Exception):
    """Raised when there is an error invoking the agent runtime."""


class StoryNotFoundError(Exception):
    """Raised when no daily story exists for the requested date."""


class StorySelectionError(Exception):
    """Raised when the story-selection data cannot be read."""


class SessionNotFoundError(Exception):
    """Raised when a session is missing or is not owned by the caller."""


class SessionRegistryError(Exception):
    """Raised when the session registry cannot be accessed."""


class SessionAlreadyExistsError(SessionRegistryError):
    """Raised when a session registry key already exists."""


class ConversationHistoryError(Exception):
    """Raised when the conversation history table cannot be accessed."""


class NothingToClarifyError(Exception):
    """Raised when a session has no reviewed learner message to clarify."""


class ClarificationError(Exception):
    """Raised when the clarification LLM cannot be configured or invoked."""


class TurnConflictError(Exception):
    """Raised when a turn step does not fit the session's current turn."""

    def __init__(self, conflict: str, detail: str):
        super().__init__(detail)
        self.conflict = conflict
        self.detail = detail


class NarrationNotFoundError(Exception):
    """Raised when a message is not a Tutor message in the caller's session."""


class NarrationStoreError(Exception):
    """Raised when narration status or audio cannot be read or written."""


class SceneNotFoundError(Exception):
    """Raised when a scene read aloud is not in the caller's session."""


class XpStoreError(Exception):
    """Raised when the learner's XP cannot be read or written."""
