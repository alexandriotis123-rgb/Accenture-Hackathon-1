"""The three visible incident scenarios from the handout (section 10).

These are development fixtures only. Nothing in the workflow reads this module
-- the graph must behave identically on an incident it has never seen, which is
what the hidden scenario tests.
"""

from __future__ import annotations

from hackathon_agent.contracts import Incident, Severity

SCENARIOS: dict[str, Incident] = {
    "A": Incident(
        incident_id="INC-1042",
        service="payment-service",
        description=(
            "Customers report payment failures for approximately 15 minutes. "
            "Payment failures increased to 18%. Database connections at 100%."
        ),
        error="Database connection timeout.",
        severity=Severity.UNKNOWN,
    ),
    "B": Incident(
        incident_id="INC-1043",
        service="identity-service",
        description=(
            "Login failures increased. Token validation errors observed. "
            "Identity provider latency is normal."
        ),
        error="Token validation error.",
        severity=Severity.UNKNOWN,
    ),
    "C": Incident(
        incident_id="INC-1044",
        service="order-service",
        description=(
            "Response time increased from 300 ms to 4.8 sec. "
            "CPU utilization is normal. Database query latency increased substantially."
        ),
        error="",
        severity=Severity.UNKNOWN,
    ),
}


def get_scenario(key: str) -> Incident:
    try:
        return SCENARIOS[key.upper()].model_copy(deep=True)
    except KeyError:
        raise KeyError(
            f"Unknown scenario '{key}'. Available: {', '.join(sorted(SCENARIOS))}"
        ) from None
