"""The single LangGraph state object (FR02).

Fields written by more than one node concurrently carry an explicit reducer.
The parallel investigation fan-out writes `evidence` and `tool_errors` from up
to four nodes at once; without `operator.add` those writes would clobber each
other and we would silently lose evidence.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from hackathon_agent.contracts import (
    ActionResult,
    ApprovalDecision,
    ApprovalStatus,
    AttemptRecord,
    Category,
    Diagnosis,
    Evidence,
    Incident,
    IncidentReport,
    IncidentStatus,
    RemediationPlan,
    RiskLevel,
    Severity,
    ToolError,
    VerificationResult,
)


def keep_last(current: Any, incoming: Any) -> Any:
    """Last writer wins, but never overwrite a real value with None."""
    return current if incoming is None else incoming


class IncidentState(TypedDict, total=False):
    # -- input -------------------------------------------------------------
    incident: Incident

    # -- triage (FR03) -----------------------------------------------------
    category: Category
    severity: Severity
    triage_rationale: str
    triage_confidence: float
    is_it_incident: bool
    scope_note: str

    # -- investigation (FR06) — written in parallel, hence the reducers -----
    investigators: list[str]
    evidence: Annotated[list[Evidence], operator.add]
    tool_errors: Annotated[list[ToolError], operator.add]

    # -- diagnosis (FR07) --------------------------------------------------
    diagnosis: Diagnosis

    # -- remediation planning (FR08) ---------------------------------------
    plan: RemediationPlan
    risk_level: RiskLevel

    # -- approval (FR10) ---------------------------------------------------
    approval_status: ApprovalStatus
    approval: ApprovalDecision | None

    # -- execution & verification (FR11, FR12) -----------------------------
    execution: ActionResult | None
    verification: VerificationResult | None

    # -- replanning (FR13) -------------------------------------------------
    attempts: Annotated[list[AttemptRecord], operator.add]
    attempt_count: int
    tried_actions: Annotated[list[str], operator.add]
    replan_notes: str

    # -- output (FR14) -----------------------------------------------------
    status: IncidentStatus
    report: IncidentReport | None


def initial_state(incident: Incident) -> IncidentState:
    """A fully-populated starting state, so no node has to guess a default."""
    return IncidentState(
        incident=incident,
        category=Category.UNKNOWN,
        severity=incident.severity,
        triage_rationale="",
        triage_confidence=0.0,
        is_it_incident=True,
        scope_note="",
        investigators=[],
        evidence=[],
        tool_errors=[],
        diagnosis=Diagnosis(root_cause="", confidence=0.0),
        plan=RemediationPlan(action="none", risk_level=RiskLevel.HIGH),
        risk_level=RiskLevel.HIGH,
        approval_status=ApprovalStatus.NOT_REQUIRED,
        approval=None,
        execution=None,
        verification=None,
        attempts=[],
        attempt_count=0,
        tried_actions=[],
        replan_notes="",
        status=IncidentStatus.RECEIVED,
        report=None,
    )
