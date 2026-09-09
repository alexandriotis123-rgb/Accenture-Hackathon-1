"""HTTP surface (handout section 8)."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, HTTPException

from hackathon_agent.api.schemas import (
    ApprovalRequestBody,
    HealthResponse,
    IncidentRequest,
    IncidentResponse,
)
from hackathon_agent.contracts import ApprovalDecision
from hackathon_agent.observability import get_client
from hackathon_agent.reasoning import get_reasoner
from hackathon_agent.service import IncidentService, RunResult
from hackathon_agent.tools import registered_tools

logger = logging.getLogger(__name__)
router = APIRouter()

_service: IncidentService | None = None


def get_service() -> IncidentService:
    """Lazily construct the service so importing the app never opens a
    database or reaches for credentials."""
    global _service
    if _service is None:
        _service = IncidentService(durable=True)
    return _service


def _to_response(result: RunResult) -> IncidentResponse:
    return IncidentResponse(
        incident_id=result.incident_id,
        status=result.status,
        awaiting_approval=result.awaiting_approval,
        approval_request=result.approval_request,
        report=result.report,
    )


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        reasoner=get_reasoner().name,
        tracing_enabled=get_client() is not None,
        tools=registered_tools(),
    )


@router.post("/incidents", response_model=IncidentResponse, status_code=201)
def create_incident(body: IncidentRequest) -> IncidentResponse:
    """Submit an incident and run the workflow.

    Returns the final report, or `awaiting_approval` with the approval request
    when the plan is high risk and the run has suspended.
    """
    incident = body.to_incident(f"INC-{uuid.uuid4().hex[:6].upper()}")
    try:
        result = get_service().submit(incident)
    except Exception as exc:  # noqa: BLE001 - surface a clean 500, never a stack trace
        logger.exception("Incident run failed for %s", incident.incident_id)
        raise HTTPException(
            status_code=500, detail=f"Workflow failed: {type(exc).__name__}: {exc}"
        ) from exc
    return _to_response(result)


@router.post("/incidents/{incident_id}/approve", response_model=IncidentResponse)
def approve_incident(incident_id: str, body: ApprovalRequestBody) -> IncidentResponse:
    """Resume a suspended run with a human approval decision (FR10)."""
    service = get_service()
    state = service.get_state(incident_id)
    if state is None:
        raise HTTPException(status_code=404, detail=f"Unknown incident '{incident_id}'")
    if not state["awaiting_approval"]:
        raise HTTPException(
            status_code=409,
            detail=f"Incident '{incident_id}' is not awaiting approval (status: {state['status']})",
        )
    try:
        result = service.approve(
            incident_id,
            ApprovalDecision(
                approved=body.approved, approver=body.approver, comment=body.comment
            ),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Approval resume failed for %s", incident_id)
        raise HTTPException(
            status_code=500, detail=f"Resume failed: {type(exc).__name__}: {exc}"
        ) from exc
    return _to_response(result)


@router.get("/incidents/{incident_id}", response_model=IncidentResponse)
def get_incident(incident_id: str) -> IncidentResponse:
    state = get_service().get_state(incident_id)
    if state is None:
        raise HTTPException(status_code=404, detail=f"Unknown incident '{incident_id}'")
    return IncidentResponse(
        incident_id=incident_id,
        status=state["status"],
        awaiting_approval=state["awaiting_approval"],
        report=state["report"],
    )
