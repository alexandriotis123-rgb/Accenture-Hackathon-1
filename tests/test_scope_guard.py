"""The scope guard: reports that are not IT incidents are answered, not diagnosed.

The workflow must not fabricate an incident out of small talk, and — just as
importantly — must not refuse a real incident merely because it is unfamiliar.
"""

from __future__ import annotations

import pytest

from hackathon_agent.contracts import ApprovalDecision, Incident, IncidentStatus
from hackathon_agent.nodes.routing import route_after_triage
from hackathon_agent.reasoning import HeuristicReasoner

reasoner = HeuristicReasoner()


def _triage(description: str, error: str = ""):
    return reasoner.triage(
        Incident(incident_id="X", service="svc", description=description, error=error)
    )


@pytest.mark.parametrize(
    "description",
    [
        "bla bla bla",
        "What is the weather in Athens?",
        "Write me a poem about cats",
        "hello how are you",
        "",
    ],
)
def test_non_it_reports_are_refused(description):
    assert _triage(description).is_it_incident is False


@pytest.mark.parametrize(
    "description,error",
    [
        ("Customers report payment failures.", "Database connection timeout."),
        ("Login failures increased. Token validation errors.", ""),
        ("Response time increased from 300 ms to 4.8 sec.", ""),
        # Vague, but still someone reporting a fault — must be investigated.
        ("Something feels off", ""),
        ("The thing is broken", ""),
        # An unfamiliar domain that is still clearly technical.
        ("The label printer queue is stuck and jobs are not draining", ""),
    ],
)
def test_real_incidents_are_not_refused(description, error):
    """A false refusal is far worse than investigating something odd, so the
    guard has to stay conservative — this is the regression that matters."""
    assert _triage(description, error).is_it_incident is True


def test_routing_sends_out_of_scope_reports_away_from_investigation():
    assert route_after_triage({"is_it_incident": False}) == ["out_of_scope"]

    targets = route_after_triage(
        {"is_it_incident": True, "category": None, "severity": None}
    )
    assert "out_of_scope" not in targets
    assert "investigate_logs" in targets


def test_out_of_scope_report_answers_without_inventing_an_incident(service):
    """End to end: no tools run, no remediation, but the person gets a reply."""
    result = service.submit(
        Incident(incident_id="INC-BLA", service="unknown", description="bla bla bla")
    )

    assert not result.awaiting_approval
    report = result.report
    assert report.status is IncidentStatus.OUT_OF_SCOPE
    assert report.evidence == [], "nothing should have been investigated"
    assert report.remediation is None
    assert report.execution is None
    assert report.verification is None
    assert report.root_cause == ""
    assert "IT incident" in report.summary


def test_a_real_incident_still_flows_all_the_way_through(service):
    """The guard must not have broken the normal path."""
    incident = Incident(
        incident_id="INC-OK",
        service="payment-service",
        description="Customers report payment failures.",
        error="Database connection timeout.",
    )
    result = service.submit(incident)
    assert result.awaiting_approval
    final = service.approve(
        incident.incident_id, ApprovalDecision(approved=True, approver="t")
    )
    assert final.report.status is IncidentStatus.RESOLVED


def test_guard_holds_even_when_the_reasoner_says_otherwise(service, monkeypatch):
    """The guard must not depend on the model populating an optional field.

    `TriageResult.is_it_incident` carries a default, so it is absent from the
    schema's `required` list. A model can simply omit it and Pydantic fills in
    True — which is exactly how "blabla" was once processed as a real incident
    on the Azure path. The node therefore decides scope itself, before any
    model call, and a reasoner insisting otherwise cannot override it.
    """
    from unittest.mock import MagicMock

    from hackathon_agent.contracts import Category, Severity, TriageResult
    from hackathon_agent.nodes import stages

    over_eager = MagicMock()
    over_eager.triage.return_value = TriageResult(
        category=Category.DATABASE,
        severity=Severity.P1,
        rationale="I am sure this is an incident",
        is_it_incident=True,
    )
    over_eager.general_reply.return_value = "This system handles IT incidents."
    monkeypatch.setattr(stages, "get_reasoner", lambda: over_eager)

    result = service.submit(
        Incident(incident_id="INC-BLA2", service="blabla", description="blabla")
    )

    assert result.report.status is IncidentStatus.OUT_OF_SCOPE
    over_eager.triage.assert_not_called(), "junk should not reach the model at all"


def test_in_scope_reports_do_reach_the_reasoner(service, monkeypatch):
    """The other half: the guard must not short-circuit a genuine incident."""
    from unittest.mock import MagicMock

    from hackathon_agent.contracts import Category, Severity, TriageResult
    from hackathon_agent.nodes import stages

    spy = MagicMock()
    spy.triage.return_value = TriageResult(
        category=Category.DATABASE, severity=Severity.P2, rationale="r"
    )
    real = stages.get_reasoner()
    spy.diagnose.side_effect = real.diagnose
    spy.plan.side_effect = real.plan
    spy.summarise.side_effect = real.summarise
    monkeypatch.setattr(stages, "get_reasoner", lambda: spy)

    service.submit(
        Incident(
            incident_id="INC-REAL",
            service="payment-service",
            description="Customers report payment failures.",
            error="Database connection timeout.",
        )
    )
    spy.triage.assert_called_once()
