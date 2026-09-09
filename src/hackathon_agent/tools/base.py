"""Tool plumbing.

Tools are defined with LangChain's `@tool` decorator, following the class
material (units 08, 14, 16). They are invoked deterministically from graph
nodes rather than chosen by a model, because the workflow's control flow lives
in the graph.

`@tool` raises on failure, but FR15 requires the workflow to survive a dead
tool. `safe_invoke` is the one adjustment: it turns any failure into *degraded*
evidence plus a `ToolError` record, so a node always gets something back.
"""

from __future__ import annotations

import uuid
from typing import Any

from hackathon_agent.config import get_settings
from hackathon_agent.contracts import Evidence, ToolError

# Which evidence source each tool reports. Needed when a tool fails and we have
# to build a placeholder Evidence without having run the tool body.
TOOL_SOURCES: dict[str, str] = {
    "search_logs": "logs",
    "get_service_metrics": "metrics",
    "search_knowledge_base": "knowledge_base",
    "get_incident_history": "history",
    "check_service_health": "health",
}


def evidence_id(source: str) -> str:
    return f"{source[:3].upper()}-{uuid.uuid4().hex[:6]}"


def degraded_evidence(tool_name: str, message: str) -> Evidence:
    """Placeholder evidence standing in for a source we could not collect."""
    source = TOOL_SOURCES.get(tool_name, "logs")
    return Evidence(
        evidence_id=evidence_id(source),
        source=source,  # type: ignore[arg-type]
        summary=f"{tool_name} unavailable - evidence not collected ({message})",
        detail={"error": message},
        signals={},
        degraded=True,
    )


def safe_invoke(tool: Any, **kwargs: Any) -> tuple[Evidence, ToolError | None]:
    """Invoke a `@tool` and guarantee it never raises (FR15).

    Returns `(evidence, None)` on success and `(degraded evidence, error)` on
    failure. Putting the failure in the return type means a call site cannot
    quietly forget to handle it.
    """
    name = tool.name

    if name in get_settings().fault_inject_tools:
        error = ToolError(
            tool=name,
            message="Injected fault: simulated backend unavailable (FAULT_INJECT_TOOLS)",
        )
        return degraded_evidence(name, error.message), error

    try:
        return tool.invoke(kwargs), None
    except Exception as exc:  # noqa: BLE001 - deliberate catch-all (FR15)
        error = ToolError(tool=name, message=f"{type(exc).__name__}: {exc}")
        return degraded_evidence(name, error.message), error
