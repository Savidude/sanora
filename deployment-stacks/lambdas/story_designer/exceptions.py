"""Custom exceptions for the StoryDesigner Lambda."""


class ScenarioGenerationError(Exception):
    """Raised when the scenario model returns no usable story opening."""


class AgentInvocationError(Exception):
    """Raised when the StoryDesigner AgentCore runtime cannot be invoked."""
