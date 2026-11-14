"""Custom exceptions for the API module."""


class InvalidRuntimeError(Exception):
    """Raised when an invalid agent runtime is specified."""


class AgentInvocationError(Exception):
    """Raised when there is an error invoking the agent runtime."""


class UnexpectedAgentResponseError(Exception):
    """Raised when the agent runtime returns an unexpected response."""


class StoryNotFoundError(Exception):
    """Raised when no daily story exists for the requested date."""


class SessionNotFoundError(Exception):
    """Raised when a session is missing or is not owned by the caller."""


class SessionRegistryError(Exception):
    """Raised when the session registry cannot be accessed."""


class SessionAlreadyExistsError(SessionRegistryError):
    """Raised when a session registry key already exists."""
