"""Workflow nodes. Each is a plain function `(state) -> partial state update`."""

from hackathon_agent.nodes.stages import (
    close,
    diagnose,
    escalate,
    execute,
    human_approval,
    ingest,
    investigate_history,
    investigate_knowledge_base,
    investigate_logs,
    investigate_metrics,
    out_of_scope,
    plan_remediation,
    replan,
    report,
    triage,
    verify,
)

__all__ = [
    "close",
    "diagnose",
    "escalate",
    "execute",
    "human_approval",
    "ingest",
    "out_of_scope",
    "investigate_history",
    "investigate_knowledge_base",
    "investigate_logs",
    "investigate_metrics",
    "plan_remediation",
    "replan",
    "report",
    "triage",
    "verify",
]
