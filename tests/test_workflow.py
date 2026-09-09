"""Integration tests: whole graph paths (FR02, FR09, FR10, FR11, FR12)."""

from __future__ import annotations

from hackathon_agent.contracts import ApprovalDecision, ApprovalStatus, IncidentStatus
from hackathon_agent.scenarios import get_scenario


def test_high_risk_path_suspends_for_approval_then_resolves(service, payment_incident):
    """The full human-in-the-loop cycle across two separate invocations."""
    pending = service.submit(payment_incident)

    assert pending.awaiting_approval, "a high-risk plan must not auto-execute"
    assert pending.report is None
    assert pending.approval_request["risk_level"] == "high"
    assert pending.approval_request["proposed_action"] == "scale_connection_pool"
    # The approver is given the reasoning, not just the action.
    assert pending.approval_request["root_cause"]

    # State survived between calls -- this is the checkpointer doing its job.
    snapshot = service.get_state(payment_incident.incident_id)
    assert snapshot["awaiting_approval"]
    assert snapshot["next_nodes"] == ["human_approval"]

    resumed = service.approve(
        payment_incident.incident_id,
        ApprovalDecision(approved=True, approver="tester"),
    )
    report = resumed.report
    assert report is not None
    assert report.status is IncidentStatus.RESOLVED
    assert report.approval_status is ApprovalStatus.APPROVED
    assert report.approval.approver == "tester"
    assert report.verification.resolved is True


def test_rejected_plan_is_not_executed(service, payment_incident):
    """FR10 safety control: rejection must stop the action, not just log it."""
    service.submit(payment_incident)
    result = service.approve(
        payment_incident.incident_id,
        ApprovalDecision(approved=False, approver="tester", comment="not during peak"),
    )

    report = result.report
    assert report.status is IncidentStatus.REJECTED
    assert report.approval_status is ApprovalStatus.REJECTED
    assert report.execution is None, "a rejected plan must never execute"
    assert report.verification is None


def test_low_risk_path_executes_without_a_human(service, low_risk_incident):
    """The other side of the risk gate: no approval, straight to execution."""
    result = service.submit(low_risk_incident)

    assert not result.awaiting_approval
    report = result.report
    assert report.approval_status is ApprovalStatus.NOT_REQUIRED
    assert report.approval is None
    assert report.remediation.risk_level.value == "low"
    assert report.execution is not None
    assert report.status is IncidentStatus.RESOLVED


def test_parallel_investigation_collects_from_every_source(service, payment_incident):
    """Fan-out plus additive reducers: nothing is lost on merge."""
    service.submit(payment_incident)
    result = service.approve(
        payment_incident.incident_id, ApprovalDecision(approved=True, approver="t")
    )

    sources = {e.source for e in result.report.evidence}
    assert {"logs", "metrics", "knowledge_base", "history"}.issubset(sources)
    ids = [e.evidence_id for e in result.report.evidence]
    assert len(ids) == len(set(ids)), "evidence was duplicated during fan-in"


def test_all_three_visible_scenarios_reach_a_supported_diagnosis(service):
    """The handout's expected diagnostic directions, end to end."""
    expected = {
        "A": "pool exhaustion",
        "B": "signing key",
        "C": "query degradation",
    }
    for key, phrase in expected.items():
        incident = get_scenario(key)
        result = service.submit(incident)
        if result.awaiting_approval:
            result = service.approve(
                incident.incident_id, ApprovalDecision(approved=True, approver="t")
            )
        report = result.report
        assert phrase in report.root_cause.lower(), f"scenario {key}: {report.root_cause}"
        assert report.diagnosis_confidence > 0.5
        assert report.status is IncidentStatus.RESOLVED
        # The remediation must be one the mock world actually accepts, which
        # means the plan followed from the evidence rather than from the
        # service name.
        assert report.execution.succeeded
        assert report.verification.resolved
