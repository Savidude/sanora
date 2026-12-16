"""Custom exceptions for the narration worker."""


class GeminiConfigurationError(Exception):
    """Raised when the Gemini API key is missing or cannot be read."""


class NarrationStoreError(Exception):
    """Raised when narration status, voices or audio cannot be read or written."""
