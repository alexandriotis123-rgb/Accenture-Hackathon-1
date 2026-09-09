"""Conditional edge functions (FR04, FR09).

These are plain functions of state with no side effects, which is what makes
the routing logic unit-testable on its own -- no graph, no LLM, no tools.
"""

from __future__ import annotations

from hackathon_agent.config import get_settings
from hackathon_agent.contracts import ApprovalStatus, Category, RiskLevel, Severity
from hackathon_agent.state import IncidentState

INVESTIGATOR_NODES = {
    "logs": "investigate_logs",
    "metrics": "investigate_metrics",
    "knowledge_base": "investigate_knowledge_base",
    "history": "investigate_history",
}


def route_after_triage(state: IncidentState) -> list[str]:
    """Refuse anything that is not an IT incident, otherwise investigate.

    Returning a single-element list keeps this the same shape as the fan-out
    below, so one conditional edge covers both outcomes.
    """
    if not state.get("is_it_incident", True):
        return ["out_of_scope"]
    return route_investigation(state)


def route_investigation(state: IncidentState) -> list[str]:
    """Fan out to a subset of investigators based on triage (FR04).

    Policy, in operational terms:
      * Logs and metrics are always collected -- they are the cheapest and most
        broadly useful signals.
      * Incident history is pulled for high-severity or unclassified incidents,
        where precedent is worth the extra call.
      * The knowledge base is consulted for every category except pure
        infrastructure faults, which are usually legible from metrics alone.

    Returning a list makes LangGraph run these nodes in parallel.
    """
    category = state.get("category", Category.UNKNOWN)
    severity = state.get("severity", Severity.UNKNOWN)

    selected = ["logs", "metrics"]
    if severity in (Severity.P1, Severity.P2) or category is Category.UNKNOWN:
        selected.append("history")
    if category is not Category.INFRASTRUCTURE:
        selected.append("knowledge_base")

    return [INVESTIGATOR_NODES[name] for name in selected]


def route_risk(state: IncidentState) -> str:
    """High-risk plans require a human (FR10); low-risk execute directly."""
    if state.get("risk_level") is RiskLevel.HIGH:
        return "human_approval"
    return "execute"


def route_approval(state: IncidentState) -> str:
    """A rejected plan is never executed."""
    if state.get("approval_status") is ApprovalStatus.APPROVED:
        return "execute"
    return "escalate"


def route_verification(state: IncidentState) -> str:
    """Resolved -> close. Not resolved -> replan while attempts remain (FR13)."""
    verification = state.get("verification")
    if verification is not None and verification.resolved:
        return "close"
    if state.get("attempt_count", 0) < get_settings().max_attempts:
        return "replan"
    return "escalate"
