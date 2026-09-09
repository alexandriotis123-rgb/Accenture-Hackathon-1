"""Tool layer: standard LangChain `@tool` functions plus `safe_invoke`."""

from hackathon_agent.tools.base import TOOL_SOURCES, degraded_evidence, safe_invoke
from hackathon_agent.tools.investigation import (
    get_incident_history,
    get_service_metrics,
    search_knowledge_base,
    search_logs,
)
from hackathon_agent.tools.remediation import (
    check_service_health,
    execute_action,
    execute_remediation,
)

# Every tool the agent can call. Also what `GET /health` reports (FR05).
ALL_TOOLS = [
    search_logs,
    get_service_metrics,
    search_knowledge_base,
    get_incident_history,
    execute_remediation,
    check_service_health,
]


def registered_tools() -> list[str]:
    return sorted(t.name for t in ALL_TOOLS)


__all__ = [
    "ALL_TOOLS",
    "TOOL_SOURCES",
    "check_service_health",
    "degraded_evidence",
    "execute_action",
    "execute_remediation",
    "get_incident_history",
    "get_service_metrics",
    "registered_tools",
    "safe_invoke",
    "search_knowledge_base",
    "search_logs",
]
