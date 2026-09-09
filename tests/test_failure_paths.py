"""Failure, retry and replanning paths (FR13, FR15).

The handout asks for at least one failure/replanning path. These cover three
distinct ones: a tool that fails, an action that does not take effect, and an
attempt budget that runs out.
"""

from __future__ import annotations

from hackathon_agent.contracts import ApprovalDecision, Incident, IncidentStatus
from hackathon_agent.config import get_settings


def _drive(service, incident, approve=True, limit=8):
    """Run to completion, answering approval requests as they arrive."""
    result = service.submit(incident)
    guard = 0
    while result.awaiting_approval and guard < limit:
        guard += 1
        result = service.approve(
            incident.incident_id,
            ApprovalDecision(approved=approve, approver="tester"),
        )
    return result


def test_workflow_survives_a_failing_tool(service, payment_incident, monkeypatch):
    """FR15: a dead evidence source degrades the answer, it does not crash the run."""
    monkeypatch.setenv("FAULT_INJECT_TOOLS", "get_service_metrics")
    get_settings.cache_clear()

    result = _drive(service, payment_incident)
    report = result.report

    assert report is not None, "the workflow must still produce a report"
    assert report.tool_errors, "the failure should be recorded, not swallowed silently"
    assert report.tool_errors[0].tool == "get_service_metrics"
    assert any(e.degraded for e in report.evidence)
    # Losing the metrics makes the cause unlocalisable; the agent must say so
    # rather than invent one.
    assert report.diagnosis_confidence < 0.5
    assert report.status in {IncidentStatus.RESOLVED, IncidentStatus.ESCALATED}


def test_transient_execution_failure_triggers_a_retry(service):
    """FR13 (retry arm): an action that fails to apply is tried again."""
    incident = Incident(
        incident_id="INC-RETRY",
        service="payment-service",
        description="Customers report payment failures. Database connections at 100%.",
        error="Database connection timeout.",
        metadata={"simulate_transient_failure": True},
    )
    report = _drive(service, incident).report

    assert len(report.attempts) == 2, "a failed dispatch should be retried"
    assert report.attempts[0].result.succeeded is False
    assert report.attempts[0].verification.resolved is False
    assert report.attempts[1].result.succeeded is True
    assert report.status is IncidentStatus.RESOLVED


def test_replanning_selects_a_different_action_then_escalates(service, payment_incident, monkeypatch):
    """FR13 (replan arm): when the evidence is too thin to localise the fault,
    the agent tries an alternative and then gives up rather than looping."""
    monkeypatch.setenv("FAULT_INJECT_TOOLS", "get_service_metrics")
    get_settings.cache_clear()

    report = _drive(service, payment_incident).report

    actions = [a.plan.action for a in report.attempts]
    assert len(actions) == len(set(actions)), "replanning must not repeat an action"
    assert len(report.attempts) >= 2
    assert report.status is IncidentStatus.ESCALATED
    assert not report.verification.resolved


def test_attempt_budget_is_enforced(service, payment_incident, monkeypatch):
    """The retry loop must terminate -- an agent that loops forever in front of
    judges is worse than one that escalates."""
    monkeypatch.setenv("FAULT_INJECT_TOOLS", "get_service_metrics")
    get_settings.cache_clear()

    report = _drive(service, payment_incident).report
    assert len(report.attempts) <= get_settings().max_attempts


def test_empty_incident_is_refused_not_invented(service):
    """An incident with nothing in it must not be given a fabricated diagnosis."""
    incident = Incident(incident_id="INC-JUNK", service="", description="", error="")
    result = _drive(service, incident)

    assert result.report is not None
    assert result.report.status is IncidentStatus.OUT_OF_SCOPE
    assert result.report.summary
    assert result.report.root_cause == "", "nothing to diagnose, so nothing claimed"
