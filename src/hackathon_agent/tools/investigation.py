"""Investigation tools (FR05, FR06).

Standard LangChain `@tool` functions, per class unit 08. Each returns raw
observable evidence -- never a conclusion. Inferring the root cause from these
is the diagnosis node's job.
"""

from __future__ import annotations

from langchain_core.tools import tool

from hackathon_agent.contracts import Evidence
from hackathon_agent.mocks import backend
from hackathon_agent.tools.base import evidence_id


@tool
def search_logs(incident_id: str, service: str, incident_text: str = "") -> Evidence:
    """Search application logs for a service and return the recent lines."""
    world = backend.get_world(incident_id, service, incident_text)
    lines = world.logs()
    error_lines = [ln for ln in lines if " ERROR " in ln]
    return Evidence(
        evidence_id=evidence_id("logs"),
        source="logs",
        summary=(
            f"{len(lines)} log lines retrieved for {service}; "
            f"{len(error_lines)} at ERROR level."
        ),
        detail={"lines": lines},
        signals={"error_log_count": float(len(error_lines))},
    )


@tool
def get_service_metrics(incident_id: str, service: str, incident_text: str = "") -> Evidence:
    """Get current performance and resource metrics for a service."""
    world = backend.get_world(incident_id, service, incident_text)
    metrics = world.metrics()
    notable = sorted(metrics.items(), key=lambda kv: kv[1], reverse=True)[:3]
    return Evidence(
        evidence_id=evidence_id("metrics"),
        source="metrics",
        summary=(
            f"Metrics for {service}: " + ", ".join(f"{k}={v:g}" for k, v in notable)
        ),
        detail={"metrics": metrics, "tier": world.profile.tier},
        signals=metrics,
    )


@tool
def search_knowledge_base(query: str) -> Evidence:
    """Search the operational knowledge base for runbook articles matching a query."""
    articles = backend.search_kb(query)
    return Evidence(
        evidence_id=evidence_id("knowledge_base"),
        source="knowledge_base",
        summary=(
            f"{len(articles)} knowledge-base article(s) matched: "
            + ", ".join(f"{a['article_id']} {a['title']}" for a in articles)
            if articles
            else "No knowledge-base article matched the query."
        ),
        detail={"articles": articles},
        signals={"kb_matches": float(len(articles))},
    )


@tool
def get_incident_history(incident_id: str, service: str, incident_text: str = "") -> Evidence:
    """Look up past incidents for a service, or ones with a similar fault signature."""
    world = backend.get_world(incident_id, service, incident_text)
    rows = backend.history_for(service, world.profile.fault)
    scope = "same service" if any(r["service"] == service for r in rows) else "similar signature"
    return Evidence(
        evidence_id=evidence_id("history"),
        source="history",
        summary=(
            f"{len(rows)} prior incident(s) found ({scope}): "
            + "; ".join(f"{r['incident_id']} {r['summary']}" for r in rows)
            if rows
            else f"No prior incidents recorded for {service}."
        ),
        detail={"incidents": rows, "match_scope": scope},
        signals={"history_matches": float(len(rows))},
    )
