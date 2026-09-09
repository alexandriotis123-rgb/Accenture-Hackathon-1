"""End-to-end incident scenario over the HTTP API.

This is the chain the handout's final demonstration asks for:
incident -> workflow -> tools -> diagnosis -> approval -> execution ->
verification -> structured resolution, driven entirely through the API.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hackathon_agent.config import get_settings


@pytest.fixture
def client(monkeypatch):
    """A client backed by a throwaway SQLite checkpoint file, so the test
    exercises the same durable path the container uses."""
    db = Path(tempfile.mkdtemp()) / "e2e.sqlite"
    monkeypatch.setenv("CHECKPOINT_DB", str(db))
    get_settings.cache_clear()

    from hackathon_agent import main
    from hackathon_agent.api import routes

    routes._service = None  # force a fresh service against the temp database
    with TestClient(main.app) as c:
        yield c
    routes._service = None


def test_health_reports_a_ready_agent(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert len(body["tools"]) >= 3, "FR05 requires at least three tools"
    assert "search_logs" in body["tools"]


def test_end_to_end_incident_resolution_over_http(client):
    """Scenario A, start to finish, exactly as a judge would drive it."""
    submit = client.post(
        "/incidents",
        json={
            "incident_id": "INC-1042",
            "service": "payment-service",
            "description": "Customers report payment failures for approximately 15 minutes.",
            "error": "Database connection timeout.",
        },
    )
    assert submit.status_code == 201
    body = submit.json()
    assert body["status"] == "awaiting_approval"
    assert body["awaiting_approval"] is True
    assert body["approval_request"]["risk_level"] == "high"

    # The run is durably suspended and readable between requests.
    mid = client.get("/incidents/INC-1042").json()
    assert mid["awaiting_approval"] is True

    approve = client.post(
        "/incidents/INC-1042/approve",
        json={"approved": True, "approver": "judge", "comment": "approved"},
    )
    assert approve.status_code == 200
    report = approve.json()["report"]

    # Every output the handout mandates in section 2.
    assert report["classification"]
    assert report["severity"]
    assert len(report["evidence"]) >= 4
    assert "pool exhaustion" in report["root_cause"].lower()
    assert report["remediation"]["action"] == "scale_connection_pool"
    assert report["risk_level"] == "high"
    assert report["approval_status"] == "approved"
    assert report["execution"]["succeeded"] is True
    assert report["verification"]["resolved"] is True
    assert report["status"] == "resolved"
    assert report["summary"]

    final = client.get("/incidents/INC-1042").json()
    assert final["status"] == "resolved"


def test_hidden_scenario_generalises_to_an_unseen_service(client):
    """The service is not in the registry and the symptoms are new wording.
    The agent must still reason from evidence rather than fall over."""
    submit = client.post(
        "/incidents",
        json={
            "service": "warehouse-sync-service",
            "description": (
                "Operations report the warehouse sync API is unavailable. "
                "Memory utilisation climbing steadily and containers restarting."
            ),
            "error": "OOMKilled",
        },
    )
    assert submit.status_code == 201
    body = submit.json()
    incident_id = body["incident_id"]
    assert incident_id.startswith("INC-"), "an ID should be generated when absent"

    if body["awaiting_approval"]:
        body = client.post(
            f"/incidents/{incident_id}/approve",
            json={"approved": True, "approver": "judge"},
        ).json()

    report = body["report"]
    assert report["evidence"], "an unseen service must still yield evidence"
    assert report["root_cause"]
    assert report["status"] in {"resolved", "escalated"}


def test_api_rejects_nonsense_gracefully(client):
    assert client.get("/incidents/INC-DOES-NOT-EXIST").status_code == 404
    assert client.post("/incidents", json={}).status_code == 422
    assert (
        client.post("/incidents/INC-DOES-NOT-EXIST/approve", json={"approved": True}).status_code
        == 404
    )
