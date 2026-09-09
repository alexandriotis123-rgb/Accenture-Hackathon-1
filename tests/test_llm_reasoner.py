"""Unit tests for the LLM path, with the model mocked (class unit 17 idiom).

The deterministic reasoner is covered in `test_reasoning.py`. This file covers
`LLMReasoner` -- the Azure OpenAI path that actually runs in the demo -- by
replacing the model with a `MagicMock`, so the tests need no credentials, no
network and no token spend.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from hackathon_agent.contracts import (
    Category,
    Diagnosis,
    Evidence,
    Incident,
    RemediationPlan,
    RiskLevel,
    Severity,
    TriageResult,
)
from hackathon_agent.reasoning import FallbackReasoner, HeuristicReasoner, LLMReasoner


@pytest.fixture
def mock_llm():
    """Stands in for AzureChatOpenAI."""
    return MagicMock()


@pytest.fixture
def reasoner(mock_llm):
    return LLMReasoner(client=mock_llm)


def _structured_returns(mock_llm, value):
    """Wire up `llm.with_structured_output(Model).invoke(prompt) -> value`."""
    mock_llm.with_structured_output.return_value.invoke.return_value = value


INCIDENT = Incident(
    incident_id="INC-1042",
    service="payment-service",
    description="Customers report payment failures.",
    error="Database connection timeout.",
)


@pytest.mark.parametrize(
    "category,severity",
    [
        (Category.DATABASE, Severity.P1),
        (Category.AUTHENTICATION, Severity.P2),
        (Category.PERFORMANCE, Severity.P3),
        (Category.UNKNOWN, Severity.P4),
    ],
)
def test_triage_returns_the_models_classification(reasoner, mock_llm, category, severity):
    _structured_returns(
        mock_llm, TriageResult(category=category, severity=severity, rationale="because")
    )

    result = reasoner.triage(INCIDENT)

    assert result.category is category
    assert result.severity is severity
    # function_calling, not the default json_schema mode -- see LLMReasoner._structured
    mock_llm.with_structured_output.assert_called_once_with(
        TriageResult, method="function_calling"
    )


def test_triage_prompt_carries_the_incident_details(reasoner, mock_llm):
    _structured_returns(
        mock_llm, TriageResult(category=Category.DATABASE, severity=Severity.P2, rationale="r")
    )

    reasoner.triage(INCIDENT)

    prompt, *_ = mock_llm.with_structured_output.return_value.invoke.call_args.args
    assert "payment-service" in prompt
    assert "Database connection timeout." in prompt


def test_diagnosis_drops_evidence_ids_the_model_invented(reasoner, mock_llm):
    """FR07 means the root cause must be traceable to evidence we actually
    collected, so a hallucinated citation is discarded rather than reported."""
    _structured_returns(
        mock_llm,
        Diagnosis(
            root_cause="pool exhaustion",
            confidence=0.9,
            cited_evidence_ids=["MET-real", "MET-invented"],
        ),
    )
    evidence = [Evidence(evidence_id="MET-real", source="metrics", summary="m")]

    result = reasoner.diagnose(INCIDENT, evidence)

    assert result.cited_evidence_ids == ["MET-real"]


def test_risk_policy_overrides_the_model(reasoner, mock_llm):
    """A model must not be able to talk its way past the approval gate, so the
    risk level it returns is replaced by policy (FR08/FR10)."""
    _structured_returns(
        mock_llm,
        RemediationPlan(
            action="restart_service",
            risk_level=RiskLevel.LOW,  # the model claims this is safe
            rationale="looks fine to me",
        ),
    )

    plan = reasoner.plan(
        INCIDENT,
        Diagnosis(root_cause="x", confidence=0.9),
        evidence=[],
        tried_actions=[],
        available_actions=["restart_service", "scale_connection_pool"],
        service_tier="critical",
    )

    assert plan.risk_level is RiskLevel.HIGH


def test_planner_does_not_repeat_an_action_already_tried(reasoner, mock_llm):
    """FR13: if the model proposes something already attempted, pick another."""
    _structured_returns(
        mock_llm, RemediationPlan(action="restart_service", risk_level=RiskLevel.HIGH)
    )

    plan = reasoner.plan(
        INCIDENT,
        Diagnosis(root_cause="x", confidence=0.9),
        evidence=[],
        tried_actions=["restart_service"],
        available_actions=["restart_service", "scale_connection_pool"],
        service_tier="standard",
    )

    assert plan.action == "scale_connection_pool"


def test_summary_uses_the_models_prose(reasoner, mock_llm):
    mock_llm.invoke.return_value.content = "  All good in the end.  "

    assert reasoner.summarise(INCIDENT, {"status": "resolved"}) == "All good in the end."


def test_fallback_reasoner_survives_a_dead_model(mock_llm):
    """A rate limit mid-demo should degrade the answer, not end the run."""
    mock_llm.with_structured_output.return_value.invoke.side_effect = RuntimeError(
        "429 rate limit exceeded"
    )
    fallback = FallbackReasoner(LLMReasoner(client=mock_llm), HeuristicReasoner())

    result = fallback.triage(INCIDENT)

    assert result.category is Category.DATABASE, "heuristic reasoner took over"
    assert fallback.degradations, "the degradation should be recorded, not hidden"
