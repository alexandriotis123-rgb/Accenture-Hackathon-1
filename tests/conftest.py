"""Shared fixtures.

The whole suite runs on the deterministic reasoner: no credentials, no
network, no token spend, and identical results on every machine.
"""

from __future__ import annotations

import os

import pytest

os.environ["REASONER_MODE"] = "heuristic"
os.environ.pop("FAULT_INJECT_TOOLS", None)

from hackathon_agent.config import get_settings  # noqa: E402
from hackathon_agent.contracts import Incident  # noqa: E402
from hackathon_agent.mocks import backend  # noqa: E402
from hackathon_agent.service import IncidentService  # noqa: E402


@pytest.fixture(autouse=True)
def clean_world():
    """Every test starts against a fresh simulated estate."""
    backend.reset_world()
    get_settings.cache_clear()
    yield
    backend.reset_world()
    get_settings.cache_clear()


@pytest.fixture
def service() -> IncidentService:
    """In-memory checkpointer: fast, isolated, no files on disk."""
    return IncidentService(durable=False)


@pytest.fixture
def payment_incident() -> Incident:
    return Incident(
        incident_id="INC-TEST-A",
        service="payment-service",
        description="Customers report payment failures. Database connections at 100%.",
        error="Database connection timeout.",
    )


@pytest.fixture
def low_risk_incident() -> Incident:
    """A standard-tier service whose remediation is reversible, so the plan is
    low risk and the workflow executes without human approval."""
    return Incident(
        incident_id="INC-TEST-LOW",
        service="notification-service",
        description="Upstream provider returning 503 errors for most requests.",
        error="upstream connect error",
    )
