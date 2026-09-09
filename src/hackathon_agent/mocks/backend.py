"""Simulated enterprise systems: logs, metrics, knowledge base, history, health.

Two rules govern this module, both driven by the handout's ground rules:

1. **No real systems.** Everything is JSON fixtures plus in-memory state.
2. **No hard-coded answers.** The mock world holds a *ground truth fault*, the
   same way a real production estate does, but it only ever exposes
   *observable evidence* -- log lines, metric values, KB articles, past
   incidents. Nothing here tells the agent what the root cause is, and no code
   path in the graph branches on a literal service name. A service that is not
   in `services.json` (i.e. the hidden scenario) gets a fault synthesised from
   the incident text, so it yields coherent evidence instead of a KeyError.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).parent / "data"

# Actions that a service exposes for remediation. Kept here (the "world") so
# the planner can be told what is possible without inventing tool names.
KNOWN_ACTIONS = (
    "restart_service",
    "scale_connection_pool",
    "rotate_signing_key",
    "rebuild_query_index",
    "clear_query_cache",
    "enable_circuit_breaker",
)


@lru_cache(maxsize=1)
def load_archetypes() -> dict[str, Any]:
    return json.loads((DATA_DIR / "fault_archetypes.json").read_text())


@lru_cache(maxsize=1)
def load_services() -> dict[str, Any]:
    return json.loads((DATA_DIR / "services.json").read_text())


@lru_cache(maxsize=1)
def load_knowledge_base() -> list[dict[str, Any]]:
    return json.loads((DATA_DIR / "knowledge_base.json").read_text())


@lru_cache(maxsize=1)
def load_history() -> list[dict[str, Any]]:
    return json.loads((DATA_DIR / "incident_history.json").read_text())


def select_archetype(text: str) -> str:
    """Pick the fault archetype whose detection terms best match free text.

    This is how an unseen service still produces coherent telemetry: we are
    simulating what monitoring *would* have observed for the reported symptoms.
    """
    haystack = (text or "").lower()
    best, best_score = "generic_elevated_errors", 0
    for name, spec in load_archetypes().items():
        score = sum(1 for term in spec.get("detect_terms", []) if term in haystack)
        if score > best_score:
            best, best_score = name, score
    return best


@dataclass
class ServiceProfile:
    name: str
    tier: str
    owner: str
    dependencies: list[str]
    fault: str
    synthetic: bool = False


@dataclass
class MockWorld:
    """Runtime state for one incident. Created per incident_id so that graph
    runs (and tests) never leak state into each other."""

    incident_id: str
    profile: ServiceProfile
    fault_active: bool = True
    applied_actions: list[str] = field(default_factory=list)
    # Actions armed to fail transiently, e.g. a restart that does not take
    # effect. Real remediations do this, and it is what the retry arm of FR13
    # exercises (as distinct from replanning to a *different* action).
    transient_failures: dict[str, int] = field(default_factory=dict)

    # -- introspection ----------------------------------------------------
    @property
    def archetype(self) -> dict[str, Any]:
        return load_archetypes()[self.profile.fault]

    def available_actions(self) -> list[str]:
        return list(KNOWN_ACTIONS)

    # -- observable surfaces ---------------------------------------------
    def metrics(self) -> dict[str, float]:
        key = "healthy_metrics" if not self.fault_active else "faulty_metrics"
        return dict(self.archetype[key])

    def logs(self, limit: int = 8) -> list[str]:
        base = datetime.now(timezone.utc) - timedelta(minutes=15)
        if not self.fault_active:
            return [
                f"{(base + timedelta(minutes=i)).isoformat()} INFO  Service healthy, "
                f"no errors in window"
                for i in range(2)
            ]
        lines = self.archetype["log_lines"]
        out = []
        for i, line in enumerate(lines[:limit]):
            ts = (base + timedelta(minutes=i * 2)).isoformat()
            out.append(f"{ts} {line}")
        return out

    def healthy(self) -> bool:
        return not self.fault_active

    # -- mutation ---------------------------------------------------------
    def arm_transient_failure(self, action: str = "*", count: int = 1) -> None:
        """Make the next `count` applications of `action` fail to take effect.
        `"*"` arms the next action, whatever it turns out to be."""
        self.transient_failures[action] = count

    def apply_action(self, action: str) -> tuple[bool, str]:
        """Apply a simulated remediation.

        Returns `(applied, detail)`. `applied=False` means the action did not
        take effect at all (transient failure, worth retrying); `applied=True`
        with the fault still active means the action ran but was the wrong
        remedy (worth replanning to something else). Only an action listed in
        the archetype's `resolved_by` clears the fault, which is what makes the
        verify/replan loop real rather than staged.
        """
        self.applied_actions.append(action)
        if action not in KNOWN_ACTIONS:
            return False, f"Unknown action '{action}'; no change applied."

        for key in (action, "*"):
            if self.transient_failures.get(key, 0) > 0:
                self.transient_failures[key] -= 1
                return False, (
                    f"Action '{action}' was dispatched to {self.profile.name} but did "
                    f"not take effect (orchestrator reported a transient failure). "
                    f"No change applied; the action can be retried."
                )

        if action in self.archetype["resolved_by"]:
            self.fault_active = False
            return True, (
                f"Applied '{action}' to {self.profile.name}. "
                f"Fault condition cleared."
            )
        return True, (
            f"Applied '{action}' to {self.profile.name}. "
            f"Action completed but the underlying fault condition persists."
        )


_WORLDS: dict[str, MockWorld] = {}


def build_profile(service: str, incident_text: str = "") -> ServiceProfile:
    registry = load_services()
    if service in registry:
        spec = registry[service]
        return ServiceProfile(
            name=service,
            tier=spec["tier"],
            owner=spec["owner"],
            dependencies=list(spec["dependencies"]),
            fault=spec["active_fault"],
        )
    # Unknown service (e.g. the hidden scenario): synthesise a plausible
    # profile from the reported symptoms rather than failing.
    rng = random.Random(service)
    return ServiceProfile(
        name=service,
        tier=rng.choice(["standard", "critical"]),
        owner="unregistered",
        dependencies=[],
        fault=select_archetype(incident_text),
        synthetic=True,
    )


def get_world(incident_id: str, service: str, incident_text: str = "") -> MockWorld:
    world = _WORLDS.get(incident_id)
    if world is None:
        world = MockWorld(
            incident_id=incident_id, profile=build_profile(service, incident_text)
        )
        _WORLDS[incident_id] = world
    return world


def reset_world(incident_id: str | None = None) -> None:
    """Drop simulated state. Called by tests and by a fresh incident run."""
    if incident_id is None:
        _WORLDS.clear()
    else:
        _WORLDS.pop(incident_id, None)


# --------------------------------------------------------------------------
# Query surfaces used by the tools
# --------------------------------------------------------------------------


def search_kb(query: str, limit: int = 3) -> list[dict[str, Any]]:
    """Rank KB articles by symptom/tag overlap with the query text."""
    words = {w.strip(".,:;()[]") for w in (query or "").lower().split() if len(w) > 3}
    scored: list[tuple[int, dict[str, Any]]] = []
    for article in load_knowledge_base():
        blob = " ".join(
            [article["title"], " ".join(article["symptoms"]), " ".join(article["tags"])]
        ).lower()
        score = sum(1 for w in words if w in blob)
        if score:
            scored.append((score, article))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [article for _, article in scored[:limit]]


def history_for(service: str, archetype: str | None = None, limit: int = 3) -> list[dict[str, Any]]:
    """Past incidents for the service; falls back to incidents sharing the
    same fault signature so an unseen service still gets useful precedent."""
    rows = load_history()
    own = [r for r in rows if r["service"] == service]
    if own:
        return own[:limit]
    if archetype:
        similar = [r for r in rows if r.get("fault_archetype") == archetype]
        return similar[:limit]
    return []
