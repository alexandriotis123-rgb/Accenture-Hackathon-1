"""Unit tests: conditional routing (FR04, FR09).

Routing functions are pure, so every branch is testable without building a
graph, calling a model, or touching a tool.
"""

from __future__ import annotations

from hackathon_agent.contracts import (
    ApprovalStatus,
    Category,
    RiskLevel,
    Severity,
    VerificationResult,
)
from hackathon_agent.nodes.routing import (
    route_approval,
    route_investigation,
    route_risk,
    route_verification,
)


def test_investigation_fans_out_in_parallel():
    """A high-severity, categorised incident uses every investigator."""
    targets = route_investigation({"category": Category.DATABASE, "severity": Severity.P1})
    assert set(targets) == {
        "investigate_logs",
        "investigate_metrics",
        "investigate_history",
        "investigate_knowledge_base",
    }


def test_low_severity_incident_skips_history():
    """Cost control: precedent lookups are reserved for P1/P2 or unknowns."""
    targets = route_investigation({"category": Category.PERFORMANCE, "severity": Severity.P3})
    assert "investigate_history" not in targets
    assert {"investigate_logs", "investigate_metrics"}.issubset(targets)


def test_infrastructure_incident_skips_knowledge_base():
    targets = route_investigation(
        {"category": Category.INFRASTRUCTURE, "severity": Severity.P2}
    )
    assert "investigate_knowledge_base" not in targets
    assert "investigate_metrics" in targets


def test_unknown_category_casts_the_widest_net():
    targets = route_investigation({"category": Category.UNKNOWN, "severity": Severity.P4})
    assert len(targets) == 4


def test_logs_and_metrics_are_always_collected():
    for category in Category:
        for severity in Severity:
            targets = route_investigation({"category": category, "severity": severity})
            assert "investigate_logs" in targets
            assert "investigate_metrics" in targets


def test_high_risk_requires_approval_low_risk_does_not():
    assert route_risk({"risk_level": RiskLevel.HIGH}) == "human_approval"
    assert route_risk({"risk_level": RiskLevel.LOW}) == "execute"


def test_rejected_plan_is_never_executed():
    assert route_approval({"approval_status": ApprovalStatus.APPROVED}) == "execute"
    assert route_approval({"approval_status": ApprovalStatus.REJECTED}) == "escalate"


def test_verification_routes_close_replan_escalate():
    resolved = VerificationResult(resolved=True)
    unresolved = VerificationResult(resolved=False)

    assert route_verification({"verification": resolved, "attempt_count": 1}) == "close"
    assert route_verification({"verification": unresolved, "attempt_count": 1}) == "replan"
    # Attempt budget exhausted (default max_attempts = 2).
    assert route_verification({"verification": unresolved, "attempt_count": 2}) == "escalate"


def test_missing_verification_is_treated_as_unresolved():
    assert route_verification({"verification": None, "attempt_count": 0}) == "replan"
