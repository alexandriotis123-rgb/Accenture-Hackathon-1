"""Typed contracts shared by every node, tool and API surface.

This module is the integration contract for the whole system: nodes exchange
these models through `IncidentState`, tools return `Evidence` or `ActionResult`,
and the API serialises `IncidentReport`. Nothing here branches on a specific
service name -- the workflow must generalise to services it has never seen.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class Severity(StrEnum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"
    UNKNOWN = "UNKNOWN"


class Category(StrEnum):
    """Incident families. Drives which investigators fan out (FR04)."""

    DATABASE = "database"
    AUTHENTICATION = "authentication"
    PERFORMANCE = "performance"
    INFRASTRUCTURE = "infrastructure"
    PAYMENT = "payment"
    UNKNOWN = "unknown"


class RiskLevel(StrEnum):
    LOW = "low"
    HIGH = "high"


class IncidentStatus(StrEnum):
    RECEIVED = "received"
    INVESTIGATING = "investigating"
    AWAITING_APPROVAL = "awaiting_approval"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    RESOLVED = "resolved"
    ESCALATED = "escalated"
    REJECTED = "rejected"
    OUT_OF_SCOPE = "out_of_scope"


class ApprovalStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


# --------------------------------------------------------------------------
# Input (FR01)
# --------------------------------------------------------------------------


class Incident(BaseModel):
    """A structured IT incident as received from users or monitoring."""

    incident_id: str = Field(..., description="Stable identifier, e.g. INC-1042")
    service: str = Field(..., description="Affected service name")
    description: str = Field(default="", description="Free-text symptom report")
    error: str = Field(default="", description="Primary error string, if any")
    severity: Severity = Field(default=Severity.UNKNOWN)
    reported_at: str = Field(default_factory=_utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)

    def as_prompt_block(self) -> str:
        """Render the incident for an LLM prompt."""
        return (
            f"Incident ID: {self.incident_id}\n"
            f"Service: {self.service}\n"
            f"Severity: {self.severity.value}\n"
            f"Description: {self.description}\n"
            f"Error: {self.error}"
        )


# --------------------------------------------------------------------------
# Evidence (FR06)
# --------------------------------------------------------------------------


class Evidence(BaseModel):
    """One piece of diagnostic evidence returned by a tool.

    `evidence_id` is what the diagnosis must cite (FR07), which is how we make
    "supported by collected evidence" checkable rather than aspirational.
    """

    evidence_id: str
    source: Literal["logs", "metrics", "knowledge_base", "history", "health"]
    summary: str
    detail: Any = None
    signals: dict[str, float] = Field(
        default_factory=dict,
        description="Normalised numeric signals, e.g. {'db_pool_utilization_pct': 100.0}",
    )
    degraded: bool = Field(
        default=False, description="True when the tool failed and this is a placeholder"
    )
    collected_at: str = Field(default_factory=_utcnow)


class ToolError(BaseModel):
    """A tool failure that the workflow absorbed rather than crashed on (FR15)."""

    tool: str
    message: str
    recovered: bool = True
    occurred_at: str = Field(default_factory=_utcnow)


# --------------------------------------------------------------------------
# Reasoning outputs (FR03, FR07, FR08)
# --------------------------------------------------------------------------


class TriageResult(BaseModel):
    category: Category
    severity: Severity
    rationale: str
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    is_it_incident: bool = Field(
        default=True,
        description=(
            "False only when the report is clearly not about an IT, software or "
            "infrastructure problem. Defaults to True so an unfamiliar but genuine "
            "incident is still investigated."
        ),
    )
    scope_note: str = Field(
        default="",
        description="When is_it_incident is False, a short explanation for the reporter.",
    )


class Diagnosis(BaseModel):
    root_cause: str
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    cited_evidence_ids: list[str] = Field(default_factory=list)
    reasoning: str = ""


class RemediationPlan(BaseModel):
    action: str = Field(..., description="Tool name to execute, e.g. scale_connection_pool")
    parameters: dict[str, Any] = Field(default_factory=dict)
    risk_level: RiskLevel = RiskLevel.HIGH
    rationale: str = ""
    expected_effect: str = ""


class ActionResult(BaseModel):
    """Outcome of a simulated remediation action (FR11)."""

    action: str
    succeeded: bool
    detail: str = ""
    executed_at: str = Field(default_factory=_utcnow)


class VerificationResult(BaseModel):
    """Post-action verification (FR12)."""

    resolved: bool
    detail: str = ""
    signals: dict[str, float] = Field(default_factory=dict)
    checked_at: str = Field(default_factory=_utcnow)


class ApprovalDecision(BaseModel):
    """Human decision on a high-risk plan (FR10)."""

    approved: bool
    approver: str = "unknown"
    comment: str = ""
    decided_at: str = Field(default_factory=_utcnow)


class AttemptRecord(BaseModel):
    """One execute -> verify cycle. The replan loop appends to these (FR13)."""

    attempt: int
    plan: RemediationPlan
    result: ActionResult
    verification: VerificationResult


# --------------------------------------------------------------------------
# Final output (FR14)
# --------------------------------------------------------------------------


class IncidentReport(BaseModel):
    """The structured final report. Every field below is mandated by section 2
    of the handout ("The final output must provide, at minimum: ...")."""

    incident_id: str
    service: str
    classification: Category
    severity: Severity
    status: IncidentStatus
    evidence: list[Evidence] = Field(default_factory=list)
    root_cause: str = ""
    diagnosis_confidence: float = 0.0
    remediation: RemediationPlan | None = None
    risk_level: RiskLevel | None = None
    approval_status: ApprovalStatus = ApprovalStatus.NOT_REQUIRED
    approval: ApprovalDecision | None = None
    execution: ActionResult | None = None
    verification: VerificationResult | None = None
    attempts: list[AttemptRecord] = Field(default_factory=list)
    tool_errors: list[ToolError] = Field(default_factory=list)
    summary: str = ""
    generated_at: str = Field(default_factory=_utcnow)
