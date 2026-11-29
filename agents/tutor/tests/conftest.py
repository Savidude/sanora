"""Shared fixtures for tutor tests."""

import pytest

from tutor.nodes import facilitator, force_decision_gate, language, state_evaluator

_CACHED_LLM_BUILDERS = (
    state_evaluator._llm,
    force_decision_gate._llm,
    facilitator._facilitator_llm,
    facilitator._nudge_llm,
    facilitator._forced_llm,
    language._structured_llm,
)


@pytest.fixture(autouse=True)
def _clear_llm_caches():
    """Ensure each test builds models from its own patched client classes."""
    for builder in _CACHED_LLM_BUILDERS:
        builder.cache_clear()
    yield
    for builder in _CACHED_LLM_BUILDERS:
        builder.cache_clear()
