"""Unit tests: triage, diagnosis and the risk policy (FR03, FR07, FR08)."""

from __future__ import annotations

from hackathon_agent.contracts import Category, Evidence, Incident, RiskLevel, Severity
from hackathon_agent.reasoning import HeuristicReasoner, assess_risk

reasoner = HeuristicReasoner()


def _metric_evidence(**signals: float) -> Evidence:
    return Evidence(
        evidence_id="MET-test", source="metrics", summary="test metrics", signals=signals
    )


def test_triage_classifies_the_three_visible_scenarios():
    cases = [
        ("Customers report payment failures.", "Database connection timeout.", Category.DATABASE),
        ("Login failures increased. Token validation errors.", "Token validation error.", Category.AUTHENTICATION),
        ("Response time increased from 300 ms to 4.8 sec. Database query latency increased.", "", Category.DATABASE),
    ]
    for description, error, expected in cases:
        result = reasoner.triage(
            Incident(incident_id="X", service="svc", description=description, error=error)
        )
        assert result.category is expected


def test_triage_flags_customer_impact_as_high_severity():
    result = reasoner.triage(
        Incident(
            incident_id="X",
            service="svc",
            description="Customers report payment failures.",
            error="Database connection timeout.",
        )
    )
    assert result.severity is Severity.P2


def test_triage_admits_uncertainty_on_junk_input():
    result = reasoner.triage(
        Incident(incident_id="X", service="svc", description="Something feels off.")
    )
    assert result.category is Category.UNKNOWN
    assert result.confidence < 0.5


def test_diagnosis_distinguishes_contention_from_saturation():
    """Pool exhaustion and query degradation both show high latency; only the
    supporting signals tell them apart."""
    pool = reasoner.diagnose(
        Incident(incident_id="X", service="svc"),
        [_metric_evidence(db_pool_utilization_pct=100.0, db_connection_wait_ms=4800.0, cpu_pct=42.0)],
    )
    assert "pool exhaustion" in pool.root_cause.lower()

    query = reasoner.diagnose(
        Incident(incident_id="X", service="svc"),
        [_metric_evidence(db_query_p95_ms=4200.0, p95_response_ms=4800.0, cpu_pct=38.0)],
    )
    assert "query degradation" in query.root_cause.lower()


def test_diagnosis_cites_the_evidence_it_used():
    """FR07: a root cause must be traceable to collected evidence."""
    evidence = [_metric_evidence(db_pool_utilization_pct=100.0, cpu_pct=40.0)]
    diagnosis = reasoner.diagnose(Incident(incident_id="X", service="svc"), evidence)
    assert diagnosis.cited_evidence_ids == ["MET-test"]


def test_diagnosis_refuses_to_guess_without_evidence():
    diagnosis = reasoner.diagnose(Incident(incident_id="X", service="svc"), [])
    assert "not localised" in diagnosis.root_cause.lower()
    assert diagnosis.confidence < 0.5


def test_degraded_evidence_lowers_confidence():
    good = [_metric_evidence(db_pool_utilization_pct=100.0, cpu_pct=40.0)]
    degraded = good + [
        Evidence(evidence_id="LOG-x", source="logs", summary="unavailable", degraded=True)
    ]
    assert (
        reasoner.diagnose(Incident(incident_id="X", service="s"), degraded).confidence
        < reasoner.diagnose(Incident(incident_id="X", service="s"), good).confidence
    )


def test_risk_policy_protects_critical_services():
    """Anything touching a business-critical service needs a human, even an
    otherwise-reversible action."""
    assert assess_risk("enable_circuit_breaker", "critical") is RiskLevel.HIGH
    assert assess_risk("enable_circuit_breaker", "standard") is RiskLevel.LOW
    assert assess_risk("restart_service", "standard") is RiskLevel.HIGH


def test_planner_does_not_repeat_a_failed_action():
    """FR13: replanning must choose something new."""
    diagnosis = reasoner.diagnose(
        Incident(incident_id="X", service="svc"),
        [_metric_evidence(db_pool_utilization_pct=100.0, cpu_pct=40.0)],
    )
    available = ["scale_connection_pool", "restart_service", "enable_circuit_breaker"]
    plan = reasoner.plan(
        Incident(incident_id="X", service="svc"),
        diagnosis,
        [],
        tried_actions=["scale_connection_pool"],
        available_actions=available,
        service_tier="critical",
    )
    assert plan.action != "scale_connection_pool"


def test_missing_signal_is_reported_as_unknown_not_zero():
    """A signal that was never collected must not be printed as 0.

    '0%' reads as 'no errors, everything is fine' - the opposite of the truth
    when the metrics source was unavailable, and it contradicts the degraded-
    evidence note in the same sentence.
    """
    degraded = Evidence(
        evidence_id="MET-x", source="metrics", summary="unavailable", degraded=True
    )
    diagnosis = reasoner.diagnose(Incident(incident_id="X", service="svc"), [degraded])

    assert "0%" not in diagnosis.root_cause
    assert "not collected" in diagnosis.root_cause

    # And when it genuinely is measured, the number is still reported.
    measured = Evidence(
        evidence_id="MET-y", source="metrics", summary="m", signals={"error_rate_pct": 12.0}
    )
    assert "12%" in reasoner.diagnose(Incident(incident_id="X", service="svc"), [measured]).root_cause
