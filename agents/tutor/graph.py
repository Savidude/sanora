"""Defines the state graph for the tutor agent.
"""

import os

from langgraph_checkpoint_aws import DynamoDBSaver
from langgraph.graph import END, START, StateGraph

from .nodes.facilitator import fallback_facilitator, facilitator
from .nodes.force_decision_gate import force_decision_gate
from .nodes.orchestration import direct_message, story_ending
from .nodes.state_evaluator import state_evaluator
from .nodes.language import reviewer, translator
from .state import TutorState

builder = StateGraph(TutorState)

builder.add_node("reviewer", reviewer)
builder.add_node("facilitator", facilitator)
builder.add_node("translator", translator)
builder.add_node("fallback_facilitator", fallback_facilitator)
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
builder.add_edge("fallback_facilitator", "translator")
builder.add_edge("story_ending", "translator")
builder.add_edge("translator", END)

_CHECKPOINT_TTL_SECONDS = 30 * 24 * 60 * 60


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

    return DynamoDBSaver(
        table_name=checkpoint_table_name,
        region_name=os.getenv("AWS_REGION", "eu-central-1"),
        ttl_seconds=_CHECKPOINT_TTL_SECONDS,
        enable_checkpoint_compression=True,
    )


graph = builder.compile(checkpointer=_checkpointer())
