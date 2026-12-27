"""Defines the state graph for the tutor agent.
"""

import os

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph_checkpoint_aws import DynamoDBSaver
from sanora_contracts import MessageScore

from .models import (
    Annotation,
    ErrorDetails,
    Expression,
    FallbackContext,
    NudgeDraft,
    Review,
    Span,
    State,
    Translation,
)
from .nodes.facilitator import facilitator, fallback_facilitator, nudge_checker
from .nodes.force_decision_gate import force_decision_gate
from .nodes.language import annotator, reviewer, translator
from .nodes.orchestration import direct_message, story_ending
from .nodes.severity import severity
from .nodes.state_evaluator import state_evaluator
from .state import TutorState

builder = StateGraph(TutorState)

builder.add_node("reviewer", reviewer)
builder.add_node("facilitator", facilitator)
builder.add_node("translator", translator)
builder.add_node("annotator", annotator)
builder.add_node("severity", severity)
builder.add_node("fallback_facilitator", fallback_facilitator)
builder.add_node("nudge_checker", nudge_checker)
builder.add_node("force_decision_gate", force_decision_gate)
builder.add_node("state_evaluator", state_evaluator)
builder.add_node("story_ending", story_ending)

builder.add_conditional_edges(
    START,
    direct_message,
    ["facilitator", "reviewer", "state_evaluator"],
)

# The review is returned on its own; the story continues in a separate run.
builder.add_edge("reviewer", END)
builder.add_edge("facilitator", "translator")
builder.add_edge("story_ending", "translator")
# The translation is checkpointed before it is annotated, so an advance that
# stops in the annotator resumes there without translating again.
builder.add_edge("translator", "annotator")
builder.add_edge("annotator", END)
builder.add_edge("translator", "severity")
builder.add_edge("severity", END)

_CHECKPOINT_TTL_SECONDS = 30 * 24 * 60 * 60

# Tutor types stored in checkpoints. LangGraph only rebuilds types that are
# allowlisted (or on its built-in safe list, which covers LangChain messages);
# a type missing here comes back from a checkpoint as raw data.
CHECKPOINT_TYPES = (
    Annotation,
    ErrorDetails,
    Expression,
    FallbackContext,
    MessageScore,
    NudgeDraft,
    Review,
    Span,
    State,
    Translation,
)


def checkpoint_serde() -> JsonPlusSerializer:
    """Return the checkpoint serializer, restricted to the tutor's own types."""
    return JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)


def _checkpointer() -> DynamoDBSaver | None:
    """Choose persistence for the process that imports this graph.

    `langgraph dev` sets LANGSMITH_LANGGRAPH_API_VARIANT=local_dev before
    import and refuses to load a graph that already has a checkpointer.
    AgentCore leaves that variable unset, so the deployed graph keeps DynamoDB.
    """
    if os.getenv("LANGSMITH_LANGGRAPH_API_VARIANT") == "local_dev":
        return None

    checkpoint_table_name = os.getenv("TUTOR_CHECKPOINT_TABLE_NAME")
    if not checkpoint_table_name:
        raise RuntimeError("TUTOR_CHECKPOINT_TABLE_NAME is not configured")

    saver = DynamoDBSaver(
        table_name=checkpoint_table_name,
        region_name=os.getenv("AWS_REGION", "eu-central-1"),
        ttl_seconds=_CHECKPOINT_TTL_SECONDS,
        enable_checkpoint_compression=True,
    )
    # DynamoDBSaver takes no serializer argument, and wraps the default one in
    # its own (de)compressing serializer when constructed, so replace both.
    serde = checkpoint_serde()
    saver.serde = serde
    saver.serializer.serde = serde
    return saver


graph = builder.compile(checkpointer=_checkpointer())
