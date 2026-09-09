"""Remediation and health tools (FR11, FR12).

All actions are simulated against the in-memory mock world. Nothing here
touches a real system, per the handout's ground rules.
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import tool

from hackathon_agent.contracts import ActionResult, Evidence
from hackathon_agent.mocks import backend
from hackathon_agent.tools.base import evidence_id


@tool
def execute_remediation(
    incident_id: str, service: str, action: str, parameters: dict[str, Any] | None = None
) -> ActionResult:
    """Apply a simulated remediation action to a service and report the outcome."""
    world = backend.get_world(incident_id, service)
    applied, detail = world.apply_action(action)
    if parameters:
        detail = f"{detail} (parameters: {parameters})"
    return ActionResult(action=action, succeeded=applied, detail=detail)


@tool
def check_service_health(incident_id: str, service: str) -> Evidence:
    """Check whether a service is currently healthy, with its live metrics."""
    world = backend.get_world(incident_id, service)
    healthy = world.healthy()
    metrics = world.metrics()
    return Evidence(
        evidence_id=evidence_id("health"),
        source="health",
        summary=f"{service} health check: {'HEALTHY' if healthy else 'DEGRADED'}",
        detail={"healthy": healthy, "metrics": metrics},
        signals={**metrics, "healthy": 1.0 if healthy else 0.0},
    )


def execute_action(
    incident_id: str, service: str, action: str, parameters: dict[str, Any] | None = None
) -> ActionResult:
    """Run the remediation tool without letting a failure escape (FR15).

    Execution is the one place a raised exception would leave the incident in
    an unknown state, so it always resolves to an ActionResult.
    """
    try:
        return execute_remediation.invoke(
            {
                "incident_id": incident_id,
                "service": service,
                "action": action,
                "parameters": parameters,
            }
        )
    except Exception as exc:  # noqa: BLE001 - execution must never crash the graph
        return ActionResult(
            action=action,
            succeeded=False,
            detail=f"Execution failed: {type(exc).__name__}: {exc}",
        )
