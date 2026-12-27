"""Shared fixtures for tutor tests."""

import os

import pytest

# Import the graph without a DynamoDB checkpointer, as `langgraph dev` does.
os.environ.setdefault("LANGSMITH_LANGGRAPH_API_VARIANT", "local_dev")

from tutor import names
from tutor.nodes import facilitator, language, severity, state_evaluator

_CACHED_LLM_BUILDERS = (
    state_evaluator._llm,
    facilitator._facilitator_llm,
    facilitator._nudge_llm,
    facilitator._nudge_checker_llm,
    facilitator._forced_llm,
    language._structured_llm,
    names._llm,
    severity._severity_llm,
    severity._relatedness_llm,
)


@pytest.fixture(autouse=True)
def _clear_llm_caches():
    """Ensure each test builds models from its own patched client classes."""
    for builder in _CACHED_LLM_BUILDERS:
        builder.cache_clear()
    yield
    for builder in _CACHED_LLM_BUILDERS:
        builder.cache_clear()
