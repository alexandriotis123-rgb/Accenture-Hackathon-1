"""Unit tests: the tool layer (FR05, FR06, FR15)."""

from __future__ import annotations

from hackathon_agent import tools
from hackathon_agent.config import get_settings
from hackathon_agent.contracts import Evidence
from hackathon_agent.mocks import backend


def test_investigation_tools_return_typed_evidence():
    """Every investigation tool returns Evidence and no error on the happy path."""
    calls = [
        (tools.search_logs, {"incident_id": "INC-1", "service": "payment-service",
                             "incident_text": "database connection timeout"}),
        (tools.get_service_metrics, {"incident_id": "INC-1", "service": "payment-service"}),
        (tools.search_knowledge_base, {"query": "database connection pool timeout"}),
        (tools.get_incident_history, {"incident_id": "INC-1", "service": "payment-service"}),
    ]
    for tool, kwargs in calls:
        evidence, error = tools.safe_invoke(tool, **kwargs)
        assert error is None, f"{tool.name} unexpectedly errored"
        assert isinstance(evidence, Evidence)
        assert evidence.summary
        assert not evidence.degraded


def test_tools_are_langchain_tools_with_schemas():
    """Tools are standard LangChain tools, so they carry an args schema and
    could be bound to a model if we ever wanted model-driven investigation."""
    assert len(tools.ALL_TOOLS) >= 3, "FR05 requires at least three tools"
    for tool in tools.ALL_TOOLS:
        assert tool.name
        assert tool.description, f"{tool.name} needs a docstring for its schema"
        assert tool.args is not None


def test_metrics_expose_signals_that_distinguish_the_fault():
    """Metrics must carry the numeric signals diagnosis reasons over."""
    evidence, _ = tools.safe_invoke(
        tools.get_service_metrics, incident_id="INC-1", service="payment-service"
    )
    assert evidence.signals["db_pool_utilization_pct"] == 100.0
    # CPU stays normal: this is contention, not saturation.
    assert evidence.signals["cpu_pct"] < 70


def test_tool_failure_is_absorbed_not_raised(monkeypatch):
    """FR15: an injected tool fault yields degraded evidence, not an exception."""
    monkeypatch.setenv("FAULT_INJECT_TOOLS", "get_service_metrics")
    get_settings.cache_clear()

    evidence, error = tools.safe_invoke(
        tools.get_service_metrics, incident_id="INC-1", service="payment-service"
    )

    assert error is not None
    assert error.tool == "get_service_metrics"
    assert evidence is not None and evidence.degraded
    assert evidence.source == "metrics", "degraded evidence keeps the right source"
    assert evidence.signals == {}


def test_tool_exception_is_converted_to_tool_error(monkeypatch):
    """A tool that genuinely raises is still absorbed by safe_invoke."""

    def boom(*_args, **_kwargs):
        raise RuntimeError("simulated backend crash")

    monkeypatch.setattr(backend, "search_kb", boom)
    evidence, error = tools.safe_invoke(tools.search_knowledge_base, query="anything")

    assert error is not None and "simulated backend crash" in error.message
    assert evidence is not None and evidence.degraded


def test_only_the_correct_action_clears_the_fault():
    """The mock world must not reward a wrong remediation -- otherwise the
    verify/replan loop would be theatre."""
    world = backend.get_world("INC-2", "payment-service", "database connection timeout")
    assert not world.healthy()

    tools.execute_action("INC-2", "payment-service", "restart_service")
    assert not world.healthy(), "wrong action must not resolve the incident"

    tools.execute_action("INC-2", "payment-service", "scale_connection_pool")
    assert world.healthy(), "correct action must resolve the incident"


def test_unknown_service_is_synthesised_not_crashed():
    """Generalisation guard for the hidden scenario."""
    world = backend.get_world(
        "INC-3", "totally-unknown-service", "login failures and token validation errors"
    )
    assert world.profile.synthetic

    evidence, error = tools.safe_invoke(
        tools.get_service_metrics, incident_id="INC-3", service="totally-unknown-service"
    )
    assert error is None
    assert evidence.signals, "an unseen service must still yield metrics"


def test_execute_action_rejects_unknown_action():
    result = tools.execute_action("INC-4", "payment-service", "delete_production_database")
    assert result.succeeded is False
    assert "Unknown action" in result.detail
