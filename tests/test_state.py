"""Unit tests: state reducers (FR02).

The parallel fan-out writes `evidence` from up to four nodes in the same
superstep. Without additive reducers those writes clobber each other, so this
is the guard on the single most load-bearing detail of the state design.
"""

from __future__ import annotations

from typing import get_args, get_type_hints

from hackathon_agent.contracts import Evidence, Incident
from hackathon_agent.state import IncidentState, initial_state, keep_last


def _reducer_for(field: str):
    hints = get_type_hints(IncidentState, include_extras=True)
    metadata = getattr(hints[field], "__metadata__", ())
    return metadata[0] if metadata else None


def test_concurrently_written_fields_have_additive_reducers():
    for field in ("evidence", "tool_errors", "attempts", "tried_actions"):
        reducer = _reducer_for(field)
        assert reducer is not None, f"{field} is written in parallel and needs a reducer"
        a, b = [1], [2]
        assert reducer(a, b) == [1, 2], f"{field} reducer must concatenate, not replace"


def test_evidence_reducer_preserves_every_parallel_write():
    reducer = _reducer_for("evidence")
    from_logs = [Evidence(evidence_id="LOG-1", source="logs", summary="l")]
    from_metrics = [Evidence(evidence_id="MET-1", source="metrics", summary="m")]
    from_kb = [Evidence(evidence_id="KNO-1", source="knowledge_base", summary="k")]

    merged = reducer(reducer(from_logs, from_metrics), from_kb)
    assert [e.evidence_id for e in merged] == ["LOG-1", "MET-1", "KNO-1"]


def test_keep_last_never_overwrites_a_value_with_none():
    assert keep_last("kept", None) == "kept"
    assert keep_last("old", "new") == "new"


def test_initial_state_populates_every_declared_field():
    """No node should ever have to guess a default."""
    state = initial_state(Incident(incident_id="INC-1", service="svc"))
    declared = set(get_type_hints(IncidentState, include_extras=True))
    assert declared == set(state), "initial_state must cover the full schema"
