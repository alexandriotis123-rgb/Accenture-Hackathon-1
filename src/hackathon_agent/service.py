"""Orchestration layer shared by the API and the CLI.

Keeps graph mechanics -- checkpointer threads, interrupts, resume commands --
in one place so the two entry points cannot drift apart.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from langgraph.types import Command

from hackathon_agent.contracts import (
    ApprovalDecision,
    Incident,
    IncidentReport,
    IncidentStatus,
)
from hackathon_agent.graph import build_graph
from hackathon_agent.mocks import backend
from hackathon_agent.observability import flush, run_config
from hackathon_agent.persistence import memory_checkpointer, sqlite_checkpointer
from hackathon_agent.state import initial_state

logger = logging.getLogger(__name__)


@dataclass
class RunResult:
    """What the caller gets back from a submit or an approve."""

    incident_id: str
    status: str
    report: IncidentReport | None = None
    approval_request: dict[str, Any] | None = None

    @property
    def awaiting_approval(self) -> bool:
        return self.approval_request is not None


class IncidentService:
    def __init__(self, durable: bool = True, checkpoint_path: str | None = None) -> None:
        checkpointer = (
            sqlite_checkpointer(checkpoint_path) if durable else memory_checkpointer()
        )
        self.graph = build_graph(checkpointer=checkpointer)

    # -- internals --------------------------------------------------------
    @staticmethod
    def _interrupt_payload(output: dict) -> dict[str, Any] | None:
        interrupts = output.get("__interrupt__")
        if not interrupts:
            return None
        first = interrupts[0]
        return getattr(first, "value", first)

    def _result(self, incident_id: str, output: dict) -> RunResult:
        pending = self._interrupt_payload(output)
        if pending is not None:
            return RunResult(
                incident_id=incident_id,
                status=IncidentStatus.AWAITING_APPROVAL.value,
                approval_request=pending,
            )
        report = output.get("report")
        return RunResult(
            incident_id=incident_id,
            status=report.status.value if report else IncidentStatus.ESCALATED.value,
            report=report,
        )

    # -- public API -------------------------------------------------------
    def submit(self, incident: Incident) -> RunResult:
        """Start a new incident run. Returns either a final report or an
        approval request if the workflow paused for a human."""
        backend.reset_world(incident.incident_id)
        config = run_config(incident.incident_id, service=incident.service)
        try:
            output = self.graph.invoke(initial_state(incident), config)
        finally:
            flush()
        return self._result(incident.incident_id, output)

    def approve(self, incident_id: str, decision: ApprovalDecision) -> RunResult:
        """Resume a suspended run with a human decision (FR10)."""
        config = run_config(incident_id)
        try:
            output = self.graph.invoke(
                Command(resume=decision.model_dump()), config
            )
        finally:
            flush()
        return self._result(incident_id, output)

    def get_state(self, incident_id: str) -> dict[str, Any] | None:
        """Current persisted state for an incident, or None if unknown."""
        snapshot = self.graph.get_state({"configurable": {"thread_id": incident_id}})
        if snapshot is None or not snapshot.values:
            return None
        values = snapshot.values
        report = values.get("report")
        pending = bool(snapshot.next and "human_approval" in snapshot.next)
        return {
            "incident_id": incident_id,
            "status": (
                IncidentStatus.AWAITING_APPROVAL.value
                if pending
                else values.get("status", IncidentStatus.RECEIVED).value
                if hasattr(values.get("status"), "value")
                else str(values.get("status", "unknown"))
            ),
            "awaiting_approval": pending,
            "report": report,
            "next_nodes": list(snapshot.next or ()),
        }
