"""The workflow stages.

Every node takes the full `IncidentState` and returns a *partial* update.
Nodes never mutate the state they are given -- LangGraph merges the returned
dict, applying the reducers declared in `state.py`.
"""

from __future__ import annotations

import logging
import os

from langgraph.types import interrupt

from hackathon_agent.config import get_settings
from hackathon_agent.contracts import (
    ApprovalDecision,
    ApprovalStatus,
    AttemptRecord,
    Category,
    Diagnosis,
    Evidence,
    IncidentReport,
    IncidentStatus,
    RemediationPlan,
    RiskLevel,
    Severity,
    ToolError,
    VerificationResult,
)
from hackathon_agent.mocks import backend
from hackathon_agent.reasoning import get_reasoner, looks_like_it_incident
from hackathon_agent.state import IncidentState
from hackathon_agent import tools

logger = logging.getLogger(__name__)


def _collect(outcome: tuple[Evidence | None, ToolError | None]) -> dict:
    """Normalise a resilient tool's `(evidence, error)` into a state update."""
    evidence, error = outcome
    update: dict = {"evidence": [evidence] if evidence else []}
    if error is not None:
        update["tool_errors"] = [error]
    return update


# --------------------------------------------------------------------------
# Ingest (FR01)
# --------------------------------------------------------------------------


def ingest(state: IncidentState) -> dict:
    incident = state["incident"]
    # Materialise the simulated world for this incident so every tool sees a
    # consistent view of it.
    world = backend.get_world(
        incident.incident_id,
        incident.service,
        f"{incident.description} {incident.error}",
    )
    # Lets a demo or test force the retry path deterministically without
    # changing any workflow logic.
    if incident.metadata.get("simulate_transient_failure") or os.getenv(
        "SIMULATE_TRANSIENT_FAILURE", ""
    ).lower() in {"1", "true", "yes"}:
        world.arm_transient_failure("*", 1)
    logger.info("Ingested %s for %s", incident.incident_id, incident.service)
    return {"status": IncidentStatus.RECEIVED}


# --------------------------------------------------------------------------
# Triage (FR03)
# --------------------------------------------------------------------------


def triage(state: IncidentState) -> dict:
    incident = state["incident"]

    # Deterministic scope guard, applied before any model call.
    #
    # This deliberately does NOT rely on the reasoner. `is_it_incident` carries
    # a default, so it is not a required field in the schema the model sees --
    # the model simply omits it and Pydantic fills in True, which let "blabla"
    # through as a genuine incident. A guardrail cannot depend on a model
    # choosing to populate an optional field. Short-circuiting here also skips
    # the LLM call entirely for junk input.
    in_scope, scope_note = looks_like_it_incident(incident)
    if not in_scope:
        return {
            "category": Category.UNKNOWN,
            "severity": Severity.P4,
            "triage_rationale": "Report does not describe an IT incident.",
            "triage_confidence": 0.0,
            "is_it_incident": False,
            "scope_note": scope_note,
            "status": IncidentStatus.OUT_OF_SCOPE,
        }

    result = get_reasoner().triage(incident)
    return {
        "category": result.category,
        "severity": result.severity,
        "triage_rationale": result.rationale,
        "triage_confidence": result.confidence,
        "is_it_incident": result.is_it_incident,
        "scope_note": result.scope_note,
        "status": (
            IncidentStatus.INVESTIGATING
            if result.is_it_incident
            else IncidentStatus.OUT_OF_SCOPE
        ),
    }


# --------------------------------------------------------------------------
# Investigation (FR05, FR06) -- these four run in parallel
# --------------------------------------------------------------------------


def investigate_logs(state: IncidentState) -> dict:
    inc = state["incident"]
    return _collect(
        tools.safe_invoke(
            tools.search_logs,
            incident_id=inc.incident_id,
            service=inc.service,
            incident_text=f"{inc.description} {inc.error}",
        )
    )


def investigate_metrics(state: IncidentState) -> dict:
    inc = state["incident"]
    return _collect(
        tools.safe_invoke(
            tools.get_service_metrics,
            incident_id=inc.incident_id,
            service=inc.service,
            incident_text=f"{inc.description} {inc.error}",
        )
    )


def investigate_knowledge_base(state: IncidentState) -> dict:
    inc = state["incident"]
    category = state.get("category", Category.UNKNOWN)
    return _collect(
        tools.safe_invoke(
            tools.search_knowledge_base,
            query=f"{category.value} {inc.description} {inc.error}",
        )
    )


def investigate_history(state: IncidentState) -> dict:
    inc = state["incident"]
    return _collect(
        tools.safe_invoke(
            tools.get_incident_history,
            incident_id=inc.incident_id,
            service=inc.service,
            incident_text=f"{inc.description} {inc.error}",
        )
    )


# --------------------------------------------------------------------------
# Diagnosis (FR07)
# --------------------------------------------------------------------------


def diagnose(state: IncidentState) -> dict:
    diagnosis: Diagnosis = get_reasoner().diagnose(
        state["incident"], state.get("evidence", [])
    )
    return {"diagnosis": diagnosis}


# --------------------------------------------------------------------------
# Remediation planning (FR08)
# --------------------------------------------------------------------------


def plan_remediation(state: IncidentState) -> dict:
    inc = state["incident"]
    world = backend.get_world(inc.incident_id, inc.service)
    plan: RemediationPlan = get_reasoner().plan(
        incident=inc,
        diagnosis=state.get("diagnosis", Diagnosis(root_cause="", confidence=0.0)),
        evidence=state.get("evidence", []),
        tried_actions=state.get("tried_actions", []),
        available_actions=world.available_actions(),
        service_tier=world.profile.tier,
    )
    approval_status = (
        ApprovalStatus.PENDING
        if plan.risk_level is RiskLevel.HIGH
        else ApprovalStatus.NOT_REQUIRED
    )
    return {
        "plan": plan,
        "risk_level": plan.risk_level,
        "approval_status": approval_status,
    }


# --------------------------------------------------------------------------
# Human approval (FR10)
# --------------------------------------------------------------------------


def human_approval(state: IncidentState) -> dict:
    """Halt the graph and wait for a human decision.

    `interrupt()` suspends the run and persists it via the checkpointer. The
    API resumes it with `Command(resume={...})`, so approval survives across
    separate HTTP requests rather than blocking a worker.
    """
    inc = state["incident"]
    plan = state["plan"]
    diagnosis = state.get("diagnosis")

    decision = interrupt(
        {
            "type": "approval_request",
            "incident_id": inc.incident_id,
            "service": inc.service,
            "root_cause": diagnosis.root_cause if diagnosis else "",
            "proposed_action": plan.action,
            "parameters": plan.parameters,
            "risk_level": plan.risk_level.value,
            "rationale": plan.rationale,
            "attempt": state.get("attempt_count", 0) + 1,
        }
    )

    if isinstance(decision, ApprovalDecision):
        approval = decision
    elif isinstance(decision, dict):
        approval = ApprovalDecision(
            approved=bool(decision.get("approved", False)),
            approver=str(decision.get("approver", "unknown")),
            comment=str(decision.get("comment", "")),
        )
    else:
        approval = ApprovalDecision(
            approved=bool(decision), approver="unknown", comment=""
        )

    return {
        "approval": approval,
        "approval_status": (
            ApprovalStatus.APPROVED if approval.approved else ApprovalStatus.REJECTED
        ),
        "status": (
            IncidentStatus.EXECUTING if approval.approved else IncidentStatus.REJECTED
        ),
    }


# --------------------------------------------------------------------------
# Execution (FR11)
# --------------------------------------------------------------------------


def execute(state: IncidentState) -> dict:
    inc = state["incident"]
    plan = state["plan"]
    result = tools.execute_action(
        inc.incident_id, inc.service, plan.action, plan.parameters
    )
    # An action only counts as "tried" if it actually took effect. A dispatch
    # that failed transiently is worth retrying, so we leave it out of
    # `tried_actions` and the planner is free to choose it again.
    return {
        "execution": result,
        "tried_actions": [plan.action] if result.succeeded else [],
        "status": IncidentStatus.VERIFYING,
    }


# --------------------------------------------------------------------------
# Verification (FR12)
# --------------------------------------------------------------------------


def verify(state: IncidentState) -> dict:
    inc = state["incident"]
    evidence, error = tools.safe_invoke(
        tools.check_service_health, incident_id=inc.incident_id, service=inc.service
    )
    healthy = bool(evidence and evidence.signals.get("healthy", 0.0) == 1.0)

    verification = VerificationResult(
        resolved=healthy,
        detail=(
            evidence.summary
            if evidence
            else "Health check unavailable; treating as unresolved."
        ),
        signals=evidence.signals if evidence else {},
    )

    attempt_no = state.get("attempt_count", 0) + 1
    update: dict = {
        "verification": verification,
        "attempt_count": attempt_no,
        "evidence": [evidence] if evidence else [],
        "attempts": [
            AttemptRecord(
                attempt=attempt_no,
                plan=state["plan"],
                result=state["execution"],
                verification=verification,
            )
        ],
    }
    if error is not None:
        update["tool_errors"] = [error]
    return update


# --------------------------------------------------------------------------
# Replanning (FR13)
# --------------------------------------------------------------------------


def replan(state: IncidentState) -> dict:
    tried = state.get("tried_actions", [])
    verification = state.get("verification")
    note = (
        f"Attempt {state.get('attempt_count', 0)} with action "
        f"'{state['plan'].action}' did not resolve the incident "
        f"({verification.detail if verification else 'no verification detail'}). "
        f"Actions already attempted: {tried}. Selecting an alternative."
    )
    logger.info("Replanning %s: %s", state["incident"].incident_id, note)
    return {
        "replan_notes": note,
        "approval_status": ApprovalStatus.NOT_REQUIRED,
        "approval": None,
        "status": IncidentStatus.INVESTIGATING,
    }


# --------------------------------------------------------------------------
# Terminal states
# --------------------------------------------------------------------------


def out_of_scope(state: IncidentState) -> dict:
    """Terminal branch for a report that is not an IT incident.

    Nothing is investigated, no tool runs and no remediation is planned -- the
    agent answers the person instead."""
    logger.info(
        "Out of scope: %s (%s)",
        state["incident"].incident_id,
        state.get("scope_note", ""),
    )
    return {"status": IncidentStatus.OUT_OF_SCOPE}


def close(state: IncidentState) -> dict:
    return {"status": IncidentStatus.RESOLVED}


def escalate(state: IncidentState) -> dict:
    if state.get("approval_status") is ApprovalStatus.REJECTED:
        return {"status": IncidentStatus.REJECTED}
    return {"status": IncidentStatus.ESCALATED}


# --------------------------------------------------------------------------
# Final report (FR14)
# --------------------------------------------------------------------------


def report(state: IncidentState) -> dict:
    inc = state["incident"]
    diagnosis = state.get("diagnosis")
    plan = state.get("plan")
    verification = state.get("verification")
    status = state.get("status", IncidentStatus.ESCALATED)

    if status is IncidentStatus.OUT_OF_SCOPE:
        try:
            message = get_reasoner().general_reply(inc, state.get("scope_note", ""))
        except Exception as exc:  # noqa: BLE001 - always answer the reporter
            logger.warning("Out-of-scope reply failed (%s); using a fixed message", exc)
            message = (
                "This system handles IT incidents for the company's services, and "
                "this report does not appear to be one. Please resend with the "
                "affected service, what you observed, and any error message."
            )
        return {
            "report": IncidentReport(
                incident_id=inc.incident_id,
                service=inc.service,
                classification=Category.UNKNOWN,
                severity=state.get("severity", Severity.P4),
                status=status,
                summary=message,
            )
        }

    facts = {
        "incident_id": inc.incident_id,
        "service": inc.service,
        "category": state.get("category", Category.UNKNOWN).value,
        "severity": state.get("severity").value if state.get("severity") else "UNKNOWN",
        "root_cause": diagnosis.root_cause if diagnosis else "",
        "action": plan.action if plan else "none",
        "risk_level": plan.risk_level.value if plan else "unknown",
        "approval_status": state.get("approval_status", ApprovalStatus.NOT_REQUIRED).value,
        "resolved": bool(verification and verification.resolved),
        "attempts": state.get("attempt_count", 0),
        "status": status.value,
        "tool_errors": [e.model_dump() for e in state.get("tool_errors", [])],
    }

    try:
        summary = get_reasoner().summarise(inc, facts)
    except Exception as exc:  # noqa: BLE001 - a report must always be produced
        logger.warning("Summary generation failed (%s); using structured fallback", exc)
        summary = (
            f"Incident {inc.incident_id} on {inc.service}: {facts['root_cause']} "
            f"Action '{facts['action']}' -> status {facts['status']}."
        )

    final = IncidentReport(
        incident_id=inc.incident_id,
        service=inc.service,
        classification=state.get("category", Category.UNKNOWN),
        severity=state.get("severity"),
        status=status,
        evidence=state.get("evidence", []),
        root_cause=diagnosis.root_cause if diagnosis else "",
        diagnosis_confidence=diagnosis.confidence if diagnosis else 0.0,
        remediation=plan,
        risk_level=plan.risk_level if plan else None,
        approval_status=state.get("approval_status", ApprovalStatus.NOT_REQUIRED),
        approval=state.get("approval"),
        execution=state.get("execution"),
        verification=verification,
        attempts=state.get("attempts", []),
        tool_errors=state.get("tool_errors", []),
        summary=summary,
    )
    return {"report": final}
