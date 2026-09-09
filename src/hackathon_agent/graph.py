"""LangGraph workflow assembly (FR02, FR04, FR09, FR13).

The graph deliberately demonstrates all seven patterns listed in the handout:

  sequential            ingest -> triage -> ... -> report
  scope guard           triage refuses anything that is not an IT incident
  conditional routing   route_investigation / route_risk / route_approval /
                        route_verification
  parallel fan-out      triage fans out to up to four investigator nodes that
                        run concurrently and fan back in to diagnose
  tool calling          investigators and execute/verify call the tool layer
  human-in-the-loop     human_approval suspends the run via interrupt()
  loop / replanning     verify -> replan -> plan_remediation -> execute -> verify
  specialised nodes     one node per operational stage, each with a single job
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from hackathon_agent import nodes
from hackathon_agent.nodes.routing import (
    INVESTIGATOR_NODES,
    route_after_triage,
    route_approval,
    route_risk,
    route_verification,
)
from hackathon_agent.state import IncidentState

INVESTIGATOR_NAMES = list(INVESTIGATOR_NODES.values())


def build_graph(checkpointer: Any | None = None):
    """Construct and compile the incident resolution workflow.

    A checkpointer is required for the human-in-the-loop path: `interrupt()`
    persists the run so a later HTTP request can resume it.
    """
    graph = StateGraph(IncidentState)

    graph.add_node("ingest", nodes.ingest)
    graph.add_node("triage", nodes.triage)
    graph.add_node("investigate_logs", nodes.investigate_logs)
    graph.add_node("investigate_metrics", nodes.investigate_metrics)
    graph.add_node("investigate_knowledge_base", nodes.investigate_knowledge_base)
    graph.add_node("investigate_history", nodes.investigate_history)
    graph.add_node("out_of_scope", nodes.out_of_scope)
    graph.add_node("diagnose", nodes.diagnose)
    graph.add_node("plan_remediation", nodes.plan_remediation)
    graph.add_node("human_approval", nodes.human_approval)
    graph.add_node("execute", nodes.execute)
    graph.add_node("verify", nodes.verify)
    graph.add_node("replan", nodes.replan)
    graph.add_node("close", nodes.close)
    graph.add_node("escalate", nodes.escalate)
    graph.add_node("report", nodes.report)

    graph.add_edge(START, "ingest")
    graph.add_edge("ingest", "triage")

    # Triage either refuses the report as not-an-IT-incident, or fans out to
    # the investigators it selected. One conditional edge covers both.
    graph.add_conditional_edges(
        "triage", route_after_triage, INVESTIGATOR_NAMES + ["out_of_scope"]
    )
    graph.add_edge("out_of_scope", "report")

    # Fan back in: diagnose runs once, after every selected investigator.
    for investigator in INVESTIGATOR_NAMES:
        graph.add_edge(investigator, "diagnose")

    graph.add_edge("diagnose", "plan_remediation")

    # Risk gate: high-risk plans go to a human first (FR10).
    graph.add_conditional_edges(
        "plan_remediation",
        route_risk,
        {"human_approval": "human_approval", "execute": "execute"},
    )
    graph.add_conditional_edges(
        "human_approval",
        route_approval,
        {"execute": "execute", "escalate": "escalate"},
    )

    graph.add_edge("execute", "verify")

    # Verification gate: resolved, retry, or give up (FR12, FR13).
    graph.add_conditional_edges(
        "verify",
        route_verification,
        {"close": "close", "replan": "replan", "escalate": "escalate"},
    )

    # The replan loop re-enters planning so a *different* action is chosen,
    # and that new plan is risk-assessed and approved again on its own merits.
    graph.add_edge("replan", "plan_remediation")

    graph.add_edge("close", "report")
    graph.add_edge("escalate", "report")
    graph.add_edge("report", END)

    return graph.compile(checkpointer=checkpointer)


def graph_mermaid() -> str:
    """Mermaid source for the architecture docs."""
    return build_graph().get_graph().draw_mermaid()
