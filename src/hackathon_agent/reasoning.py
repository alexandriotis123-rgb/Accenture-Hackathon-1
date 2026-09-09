"""The reasoning layer: triage, diagnosis, planning and report prose.

Two interchangeable implementations behind one interface:

* `LLMReasoner`      -- Azure OpenAI with structured (Pydantic) outputs. The
                        primary path, and what runs in the demo.
* `HeuristicReasoner` -- a deterministic reasoner over the *same evidence*.
                        It exists so the workflow degrades gracefully when the
                        model is unreachable, and so the test suite runs
                        without credentials or network.

Both reason **only from collected evidence**. Neither is allowed to look at the
mock world's ground truth, and neither branches on a literal service name --
that is what lets the workflow generalise to the hidden scenario.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Protocol

from hackathon_agent.config import get_settings
from hackathon_agent.contracts import (
    Category,
    Diagnosis,
    Evidence,
    Incident,
    RemediationPlan,
    RiskLevel,
    Severity,
    TriageResult,
)

logger = logging.getLogger(__name__)

# Candidate remediations per finding, in preference order. The planner walks
# this list, skipping anything already attempted, which is what gives the
# replan loop somewhere to go.
FINDING_ACTIONS: dict[str, list[str]] = {
    "db_pool_exhaustion": ["scale_connection_pool", "restart_service"],
    "signing_key_mismatch": ["rotate_signing_key", "restart_service"],
    "query_degradation": ["rebuild_query_index", "clear_query_cache", "restart_service"],
    "memory_exhaustion": ["restart_service"],
    "upstream_failure": ["enable_circuit_breaker", "restart_service"],
    "unlocalised": ["restart_service", "enable_circuit_breaker"],
}

LOW_RISK_ACTIONS = {"clear_query_cache", "enable_circuit_breaker"}


def assess_risk(action: str, service_tier: str) -> RiskLevel:
    """Safety policy (FR08/FR10).

    An action is low risk only when it is inherently reversible *and* the
    service is not business critical. Anything touching a critical-tier service
    goes to a human, which is the conservative reading of the handout's
    "preserving appropriate controls over risky actions".
    """
    if service_tier == "critical":
        return RiskLevel.HIGH
    return RiskLevel.LOW if action in LOW_RISK_ACTIONS else RiskLevel.HIGH


def evidence_digest(evidence: list[Evidence]) -> str:
    """Render evidence for a prompt, keyed by the IDs the model must cite."""
    blocks = []
    for ev in evidence:
        block = [f"[{ev.evidence_id}] source={ev.source}"]
        if ev.degraded:
            block.append("  STATUS: UNAVAILABLE (tool failed; reason with what remains)")
        block.append(f"  summary: {ev.summary}")
        if ev.signals:
            block.append(
                "  signals: " + ", ".join(f"{k}={v:g}" for k, v in ev.signals.items())
            )
        detail = ev.detail
        if isinstance(detail, dict):
            if "lines" in detail:
                block.append("  log lines:")
                block.extend(f"    {ln}" for ln in detail["lines"][:6])
            if "articles" in detail:
                for a in detail["articles"][:3]:
                    block.append(f"    {a['article_id']} {a['title']}")
                    block.append(f"      diagnosis:  {a['diagnosis']}")
                    # The resolution names the action that actually fixes this
                    # class of fault. Dropping it left the planner guessing.
                    block.append(f"      resolution: {a['resolution']}")
            if "incidents" in detail:
                for h in detail["incidents"][:3]:
                    block.append(
                        f"    {h['incident_id']} {h['summary']} -> {h['root_cause']} "
                        f"(resolved by: {h['resolution']})"
                    )
        blocks.append("\n".join(block))
    return "\n".join(blocks) if blocks else "(no evidence collected)"


def merged_signals(evidence: list[Evidence]) -> dict[str, float]:
    out: dict[str, float] = {}
    for ev in evidence:
        out.update(ev.signals)
    return out


# Vocabulary that marks a report as belonging to IT operations at all.
# Deliberately broad: a false "out of scope" on a real incident is far
# worse than investigating something odd, so anything technical counts.
IT_TERMS: tuple[str, ...] = (
    "error", "fail", "crash", "down", "outage", "latency", "slow", "timeout",
    "service", "server", "database", "db", "sql", "query", "api", "endpoint",
    "login", "token", "auth", "session", "password", "certificate",
    "deploy", "release", "rollback", "container", "pod", "node", "cluster",
    "memory", "cpu", "disk", "network", "connection", "pool", "cache",
    "exception", "stack trace", "500", "503", "404", "http", "request",
    "queue", "job", "batch", "sync", "replication", "backup", "throughput",
    "unavailable", "degraded", "unresponsive", "restart", "leak", "spike",
    "response", "performance", "degrad", "p95", "p99", "uptime", "sla",
)
# Weaker signals: not technical words, but how a person reports a fault.
PROBLEM_TERMS: tuple[str, ...] = (
    "problem", "issue", "broken", "not working", "doesn't work", "wrong",
    "off", "weird", "stuck", "cannot", "can't", "unable", "complain",
)

def looks_like_it_incident(incident: Incident) -> tuple[bool, str]:
    """Is this a report of an IT problem at all?

    Guards the workflow against being handed something it has no business
    diagnosing. Conservative by design: any technical or fault-reporting
    vocabulary counts as in scope, so an unfamiliar real incident is still
    investigated. Only a report with no such signal at all is refused.
    """
    text = f"{incident.description} {incident.error}".lower().strip()
    if not text:
        return False, "No description or error was provided, so there is nothing to investigate."
    if any(t in text for t in IT_TERMS):
        return True, ""
    if any(t in text for t in PROBLEM_TERMS):
        return True, ""
    return False, (
        "This does not describe an IT, software or infrastructure problem, "
        "so it was not investigated as an incident."
    )


class Reasoner(Protocol):
    name: str

    def triage(self, incident: Incident) -> TriageResult: ...

    def diagnose(self, incident: Incident, evidence: list[Evidence]) -> Diagnosis: ...

    def plan(
        self,
        incident: Incident,
        diagnosis: Diagnosis,
        evidence: list[Evidence],
        tried_actions: list[str],
        available_actions: list[str],
        service_tier: str,
    ) -> RemediationPlan: ...

    def summarise(self, incident: Incident, facts: dict) -> str: ...

    def general_reply(self, incident: Incident, scope_note: str) -> str: ...


# --------------------------------------------------------------------------
# Deterministic reasoner
# --------------------------------------------------------------------------


class HeuristicReasoner:
    """Rule-based reasoning over evidence signals.

    The rules are written against *signal semantics* (what a metric means), not
    against service identity, so an unseen service is handled the same way as a
    known one.
    """

    name = "heuristic"

    # Declaration order doubles as the tie-break priority, so a tie never
    # resolves on an arbitrary detail like enum name ordering.
    _CATEGORY_TERMS: list[tuple[Category, tuple[str, ...]]] = [
        (Category.AUTHENTICATION, ("login", "token", "auth", "jwt", "signature", "credential", "sso", "unauthorized")),
        (Category.DATABASE, ("database", "sql", "connection pool", "db ", "query", "deadlock", "connection timeout")),
        (Category.PAYMENT, ("payment", "checkout", "card", "transaction", "billing")),
        (Category.PERFORMANCE, ("slow", "latency", "response time", "degrad", "throughput", "p95")),
        (Category.INFRASTRUCTURE, ("memory", "cpu", "disk", "oom", "pod", "node", "container", "network")),
    ]

    def triage(self, incident: Incident) -> TriageResult:
        in_scope, scope_note = looks_like_it_incident(incident)
        if not in_scope:
            return TriageResult(
                category=Category.UNKNOWN,
                severity=Severity.P4,
                rationale="Report does not describe an IT incident.",
                confidence=0.0,
                is_it_incident=False,
                scope_note=scope_note,
            )

        # The error string is the technical signal and the description is the
        # business symptom; when they disagree ("payment failures" caused by a
        # "database connection timeout") the technical signal is the more
        # useful classification because it drives which investigators run.
        description = (incident.description or "").lower()
        error = (incident.error or "").lower()
        scores: list[tuple[int, int, Category]] = []
        for priority, (category, terms) in enumerate(self._CATEGORY_TERMS):
            score = sum(1 for t in terms if t in description)
            score += sum(2 for t in terms if t in error)
            if score:
                scores.append((score, -priority, category))
        scores.sort(reverse=True)
        category = scores[0][2] if scores else Category.UNKNOWN
        text = f"{description} {error}"

        # Severity reflects reported blast radius. Explicit customer-facing
        # impact outranks the category, because a contained database blip and a
        # database fault that is failing customer payments are not the same
        # incident even though they classify identically.
        customer_impact = any(
            t in text
            for t in ("customer", "users report", "user report", "all users", "cannot", "unable to")
        )
        if incident.severity != Severity.UNKNOWN:
            severity = incident.severity
        elif any(t in text for t in ("outage", "all users", "down", "critical", "complete failure")):
            severity = Severity.P1
        elif customer_impact or category in (Category.PAYMENT, Category.AUTHENTICATION):
            severity = Severity.P2
        elif category is Category.UNKNOWN:
            severity = Severity.P4
        else:
            severity = Severity.P3

        return TriageResult(
            category=category,
            severity=severity,
            rationale=(
                f"Classified as {category.value} from reported symptoms; "
                f"severity {severity.value} from impact wording and category."
            ),
            confidence=0.75 if scores else 0.35,
        )

    def diagnose(self, incident: Incident, evidence: list[Evidence]) -> Diagnosis:
        sig = merged_signals(evidence)
        cited = [e.evidence_id for e in evidence if not e.degraded]
        degraded = [e for e in evidence if e.degraded]

        def g(key: str, default: float = 0.0) -> float:
            return sig.get(key, default)

        finding: str
        cause: str
        confidence: float

        if g("db_pool_utilization_pct") >= 95:
            finding, confidence = "db_pool_exhaustion", 0.88
            cause = (
                "Database connection pool exhaustion: pool utilisation is at "
                f"{g('db_pool_utilization_pct'):g}% with connection waits of "
                f"{g('db_connection_wait_ms'):g}ms, while CPU ({g('cpu_pct'):g}%) and "
                "memory are normal. Requests fail waiting for a connection rather "
                "than from compute saturation."
            )
        elif g("token_validation_failure_rate_pct") > 20 and g("idp_latency_ms", 0) < 500:
            finding, confidence = "signing_key_mismatch", 0.85
            cause = (
                "Token signing key / configuration mismatch: token validation is "
                f"failing at {g('token_validation_failure_rate_pct'):g}% while identity "
                f"provider latency is normal ({g('idp_latency_ms'):g}ms). A healthy "
                "provider with failing validation points at stale key material, not an outage."
            )
        elif g("db_query_p95_ms") > 1000 and g("cpu_pct", 100) < 70:
            finding, confidence = "query_degradation", 0.84
            cause = (
                "Database query degradation: query p95 is "
                f"{g('db_query_p95_ms'):g}ms against a service p95 of "
                f"{g('p95_response_ms'):g}ms with CPU at {g('cpu_pct'):g}%. Latency is "
                "dominated by database time, not by compute."
            )
        elif g("memory_pct") > 90 or g("oom_kills_1h") > 0:
            finding, confidence = "memory_exhaustion", 0.82
            cause = (
                f"Memory exhaustion: memory at {g('memory_pct'):g}% with "
                f"{g('oom_kills_1h'):g} OOM kill(s) in the last hour."
            )
        elif g("upstream_error_rate_pct") > 20:
            finding, confidence = "upstream_failure", 0.8
            cause = (
                "Upstream dependency failure: upstream error rate at "
                f"{g('upstream_error_rate_pct'):g}% with local CPU at "
                f"{g('cpu_pct'):g}%. Errors originate downstream."
            )
        else:
            finding, confidence = "unlocalised", 0.35
            # Distinguish "measured at 0%" from "never measured". Printing 0%
            # for a missing signal reads as "no errors, all fine", which is the
            # opposite of the truth when the metrics source was unavailable.
            rate = sig.get("error_rate_pct")
            observed = (
                "Error rate was not collected"
                if rate is None
                else f"Error rate is {rate:g}%"
            )
            cause = (
                f"Cause not localised from available evidence. {observed} and "
                "no single signal dominates."
            )

        if degraded:
            confidence = max(0.2, confidence - 0.15 * len(degraded))
            cause += (
                f" Note: {len(degraded)} evidence source(s) were unavailable "
                "(" + ", ".join(sorted({e.source for e in degraded})) + "), "
                "so confidence is reduced."
            )

        return Diagnosis(
            root_cause=cause,
            confidence=round(confidence, 2),
            cited_evidence_ids=cited,
            reasoning=f"finding={finding}",
        )

    _FINDING_TERMS: list[tuple[str, tuple[str, ...]]] = [
        ("db_pool_exhaustion", ("pool exhaustion", "connection pool", "pooled connection")),
        ("signing_key_mismatch", ("signing key", "jwks", "signature", "key rotation", "token validation")),
        ("query_degradation", ("query degradation", "missing index", "sequential scan", "query latency")),
        ("memory_exhaustion", ("memory exhaustion", "out of memory", "oom", "heap")),
        ("upstream_failure", ("upstream", "dependency failure", "circuit")),
    ]

    def _finding_from(self, diagnosis: Diagnosis) -> str:
        """Recover the finding key from a diagnosis.

        Our own `diagnose()` stamps `finding=<key>` into `reasoning`. A
        diagnosis written by the LLM will not, so fall back to matching the
        root-cause prose -- otherwise every LLM diagnosis degrades to
        "unlocalised" and gets a generic remediation.
        """
        for line in diagnosis.reasoning.splitlines():
            if "finding=" in line:
                key = line.split("finding=", 1)[1].strip()
                if key in FINDING_ACTIONS:
                    return key
        text = f"{diagnosis.root_cause} {diagnosis.reasoning}".lower()
        for key, terms in self._FINDING_TERMS:
            if any(t in text for t in terms):
                return key
        return "unlocalised"

    def plan(
        self,
        incident: Incident,
        diagnosis: Diagnosis,
        evidence: list[Evidence],
        tried_actions: list[str],
        available_actions: list[str],
        service_tier: str,
    ) -> RemediationPlan:
        finding = self._finding_from(diagnosis)
        candidates = [
            a
            for a in FINDING_ACTIONS.get(finding, FINDING_ACTIONS["unlocalised"])
            if a in available_actions and a not in tried_actions
        ]
        if not candidates:
            candidates = [a for a in available_actions if a not in tried_actions]
        action = candidates[0] if candidates else "escalate_to_human"

        params: dict[str, object] = {}
        if action == "scale_connection_pool":
            params = {"target_max_connections": 180}
        elif action == "rebuild_query_index":
            params = {"table": "primary query table identified in logs"}

        risk = assess_risk(action, service_tier)
        return RemediationPlan(
            action=action,
            parameters=params,
            risk_level=risk,
            rationale=(
                f"Selected '{action}' for finding '{finding}'."
                + (f" Previously attempted without success: {tried_actions}." if tried_actions else "")
            ),
            expected_effect="Fault condition clears and health check returns healthy.",
        )

    def general_reply(self, incident: Incident, scope_note: str) -> str:
        return (
            "This system handles IT incidents for the company's services. "
            f"{scope_note} "
            "If you are reporting a technical problem, please resend it with the "
            "affected service, what you observed, and any error message."
        )

    def summarise(self, incident: Incident, facts: dict) -> str:
        return (
            f"Incident {incident.incident_id} on {incident.service} was classified as "
            f"{facts.get('category')} / {facts.get('severity')}. "
            f"Root cause: {facts.get('root_cause')} "
            f"Remediation '{facts.get('action')}' ({facts.get('risk_level')} risk, "
            f"approval: {facts.get('approval_status')}) was executed and verification "
            f"returned {'resolved' if facts.get('resolved') else 'not resolved'} after "
            f"{facts.get('attempts')} attempt(s). Final status: {facts.get('status')}."
        )


# --------------------------------------------------------------------------
# LLM reasoner
# --------------------------------------------------------------------------

TRIAGE_PROMPT = """You are the triage stage of an IT incident resolution agent.

FIRST decide whether this is even an IT incident. Set `is_it_incident` to false
only when the report clearly is not about an IT, software or infrastructure
problem -- for example small talk, a general question, or nonsense text. When
it is false, write a short, courteous `scope_note` for the reporter explaining
that this system only handles IT incidents. Be conservative: a vague or
unfamiliar report about something not working IS an IT incident, so default to
true whenever there is any doubt.

If it is not an IT incident, still return a category of "unknown" and a
severity of "P4", and stop there.

Otherwise, classify the incident below. Choose the category that best matches the reported
symptoms and assign a severity:
  P1 = critical, broad customer impact or full outage
  P2 = significant impact to a business-critical capability
  P3 = degraded but contained
  P4 = minor or unclear impact

Base your answer only on what is reported. Do not assume a root cause yet.

INCIDENT
{incident}
"""

DIAGNOSIS_PROMPT = """You are the diagnosis stage of an IT incident resolution agent.

Determine the most probable root cause using ONLY the evidence below. Rules:
- Every claim must be traceable to the evidence. Cite the evidence IDs you used
  in `cited_evidence_ids`.
- Distinguish saturation from contention: high latency with normal CPU/memory
  means waiting on an external resource (pool, lock, query, dependency), not a
  compute shortage.
- A healthy dependency alongside failing local validation points at configuration
  or credential state, not an outage.
- If some evidence was unavailable, say so and lower your confidence.
- If the evidence does not support a specific cause, say it is unlocalised and
  give a low confidence. Do not guess.

In `reasoning`, end with exactly one line of the form `finding=<key>` where key
is one of: db_pool_exhaustion, signing_key_mismatch, query_degradation,
memory_exhaustion, upstream_failure, unlocalised.

INCIDENT
{incident}

EVIDENCE
{evidence}
"""

PLAN_PROMPT = """You are the remediation planning stage of an IT incident resolution agent.

Choose the ONE action from AVAILABLE ACTIONS that directly fixes the diagnosed
root cause. Pick the action that addresses the cause itself, not one that merely
contains the symptom -- shedding traffic or clearing a cache does not fix an
exhausted connection pool, a stale signing key, or a missing index.

The knowledge-base entries in the evidence name the action that resolves each
class of fault. Follow that guidance.

Set `risk_level` to high; it is re-assessed by policy afterwards.

Do not choose an action listed under ALREADY ATTEMPTED -- it did not work.

AVAILABLE ACTIONS: {available}
ALREADY ATTEMPTED (do not repeat): {tried}

DIAGNOSIS
{diagnosis}

EVIDENCE
{evidence}
"""

OUT_OF_SCOPE_PROMPT = """A report was submitted to an IT incident resolution
system, but it does not describe an IT problem.

Reply directly to the person in 2-3 short sentences: say plainly that this
system handles IT incidents for the company's services, that their message does
not appear to be one, and what they could send instead (the affected service,
what they observed, and any error message). Be courteous and do not be
condescending. Do not invent an incident, a diagnosis or a remediation.

WHAT THEY SENT
{report}
"""

SUMMARY_PROMPT = """Write a concise incident resolution report for an on-call
engineer: 3-5 sentences, plain prose, no bullet points, no preamble. State what
happened, the evidence-backed root cause, what action was taken, whether it was
approved by a human, and the verified outcome.

FACTS
{facts}
"""


class LLMReasoner:
    """Azure OpenAI reasoning with Pydantic structured outputs."""

    name = "azure-openai"

    def __init__(self, client=None) -> None:
        if client is not None:
            self._llm = client
            return
        from langchain_openai import AzureChatOpenAI

        s = get_settings()
        self._llm = AzureChatOpenAI(
            azure_endpoint=s.azure_endpoint,
            api_version=s.azure_api_version,
            azure_deployment=s.azure_deployment,
            api_key=s.azure_api_key,
            temperature=0,
            timeout=45,
            max_retries=2,
        )

    def _structured(self, model, prompt: str):
        # `method="function_calling"` (class unit 09) rather than the default
        # json_schema mode: OpenAI's structured outputs reject an open
        # `dict[str, Any]` field, which RemediationPlan.parameters needs, and
        # the resulting 400 silently demoted every plan to the fallback.
        return self._llm.with_structured_output(
            model, method="function_calling"
        ).invoke(prompt)

    def triage(self, incident: Incident) -> TriageResult:
        return self._structured(
            TriageResult, TRIAGE_PROMPT.format(incident=incident.as_prompt_block())
        )

    def diagnose(self, incident: Incident, evidence: list[Evidence]) -> Diagnosis:
        result: Diagnosis = self._structured(
            Diagnosis,
            DIAGNOSIS_PROMPT.format(
                incident=incident.as_prompt_block(), evidence=evidence_digest(evidence)
            ),
        )
        valid = {e.evidence_id for e in evidence}
        result.cited_evidence_ids = [e for e in result.cited_evidence_ids if e in valid]
        return result

    def plan(
        self,
        incident: Incident,
        diagnosis: Diagnosis,
        evidence: list[Evidence],
        tried_actions: list[str],
        available_actions: list[str],
        service_tier: str,
    ) -> RemediationPlan:
        result: RemediationPlan = self._structured(
            RemediationPlan,
            PLAN_PROMPT.format(
                available=", ".join(available_actions),
                tried=", ".join(tried_actions) or "none",
                diagnosis=f"{diagnosis.root_cause}\n(confidence {diagnosis.confidence})",
                evidence=evidence_digest(evidence),
            ),
        )
        # The risk policy is a safety control: enforce it in code rather than
        # trusting the model to have applied it.
        result.risk_level = assess_risk(result.action, service_tier)
        if result.action in tried_actions:
            remaining = [a for a in available_actions if a not in tried_actions]
            if remaining:
                result.action = remaining[0]
                result.risk_level = assess_risk(result.action, service_tier)
        return result

    def summarise(self, incident: Incident, facts: dict) -> str:
        response = self._llm.invoke(SUMMARY_PROMPT.format(facts=json.dumps(facts, indent=2)))
        return getattr(response, "content", str(response)).strip()

    def general_reply(self, incident: Incident, scope_note: str) -> str:
        response = self._llm.invoke(
            OUT_OF_SCOPE_PROMPT.format(report=incident.as_prompt_block())
        )
        return getattr(response, "content", str(response)).strip()


class FallbackReasoner:
    """Try the LLM; fall back to heuristics if a call fails.

    Keeps a live demo alive through a rate limit or a network blip, and records
    which path produced each answer.
    """

    def __init__(self, primary: Reasoner, backup: Reasoner) -> None:
        self.primary, self.backup = primary, backup
        self.name = f"{primary.name}+fallback"
        self.degradations: list[str] = []

    def _call(self, method: str, *args, **kwargs):
        try:
            return getattr(self.primary, method)(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - demo resilience
            logger.warning("LLM %s failed (%s); using heuristic reasoner", method, exc)
            self.degradations.append(f"{method}: {type(exc).__name__}")
            return getattr(self.backup, method)(*args, **kwargs)

    def triage(self, incident):
        return self._call("triage", incident)

    def diagnose(self, incident, evidence):
        return self._call("diagnose", incident, evidence)

    def plan(self, incident, diagnosis, evidence, tried_actions, available_actions, service_tier):
        return self._call(
            "plan", incident, diagnosis, evidence, tried_actions, available_actions, service_tier
        )

    def summarise(self, incident, facts):
        return self._call("summarise", incident, facts)

    def general_reply(self, incident, scope_note):
        return self._call("general_reply", incident, scope_note)


def get_reasoner() -> Reasoner:
    """Select the reasoner. `REASONER_MODE=heuristic` forces the offline path
    (used by the test suite); otherwise Azure is used when configured."""
    mode = os.getenv("REASONER_MODE", "auto").lower()
    if mode == "heuristic":
        return HeuristicReasoner()
    if get_settings().azure_configured:
        try:
            return FallbackReasoner(LLMReasoner(), HeuristicReasoner())
        except Exception as exc:  # noqa: BLE001
            logger.warning("Azure OpenAI unavailable (%s); using heuristic reasoner", exc)
    return HeuristicReasoner()
