"""Request/response models for the HTTP API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hackathon_agent.contracts import Incident, IncidentReport, Severity


class IncidentRequest(BaseModel):
    """Incoming incident (FR01).

    Only `service` is strictly required; an incident ID is generated when the
    caller does not supply one, so the API accepts the minimal payload a
    monitoring system would send.
    """

    service: str
    description: str = ""
    error: str = ""
    incident_id: str | None = None
    severity: Severity = Severity.UNKNOWN
    metadata: dict[str, Any] = Field(default_factory=dict)

    def to_incident(self, generated_id: str) -> Incident:
        return Incident(
            incident_id=self.incident_id or generated_id,
            service=self.service,
            description=self.description,
            error=self.error,
            severity=self.severity,
            metadata=self.metadata,
        )


class ApprovalRequestBody(BaseModel):
    """Human decision on a high-risk remediation (FR10)."""

    approved: bool
    approver: str = "unknown"
    comment: str = ""


class IncidentResponse(BaseModel):
    incident_id: str
    status: str
    awaiting_approval: bool = False
    approval_request: dict[str, Any] | None = None
    report: IncidentReport | None = None


class HealthResponse(BaseModel):
    status: str
    reasoner: str
    tracing_enabled: bool
    tools: list[str]
