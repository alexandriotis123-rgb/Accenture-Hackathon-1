"""Drive a full incident through the running API.

    uv run python scripts/api_client.py
    uv run python scripts/api_client.py --url http://localhost:8000 --reject

Requires the service to be running (`docker compose up` or uvicorn).
"""

from __future__ import annotations

import argparse
import json
import sys

import httpx

SCENARIO = {
    "incident_id": "INC-1042",
    "service": "payment-service",
    "description": "Customers report payment failures for approximately 15 minutes.",
    "error": "Database connection timeout.",
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--reject", action="store_true", help="Reject the remediation")
    args = parser.parse_args()

    with httpx.Client(base_url=args.url, timeout=120) as client:
        health = client.get("/health")
        health.raise_for_status()
        print(f"health          : {json.dumps(health.json())}\n")

        created = client.post("/incidents", json=SCENARIO)
        created.raise_for_status()
        body = created.json()
        incident_id = body["incident_id"]
        print(f"POST /incidents : {body['status']}")

        while body.get("awaiting_approval"):
            request = body["approval_request"]
            print(f"  approval needed: {request['proposed_action']} "
                  f"[risk {request['risk_level']}]")
            print(f"  root cause     : {request['root_cause'][:100]}")
            decision = not args.reject
            print(f"  -> {'APPROVING' if decision else 'REJECTING'}\n")
            resumed = client.post(
                f"/incidents/{incident_id}/approve",
                json={
                    "approved": decision,
                    "approver": "api-client",
                    "comment": "driven by scripts/api_client.py",
                },
            )
            resumed.raise_for_status()
            body = resumed.json()

        report = body.get("report")
        if report is None:
            print("No report returned.", file=sys.stderr)
            return 1

        print(f"status          : {report['status']}")
        print(f"classification  : {report['classification']} / {report['severity']}")
        print(f"root cause      : {report['root_cause']}")
        print(f"evidence        : {len(report['evidence'])} item(s)")
        if report.get("remediation"):
            print(f"remediation     : {report['remediation']['action']} "
                  f"[risk {report['risk_level']}]")
        print(f"approval        : {report['approval_status']}")
        if report.get("verification"):
            print(f"verification    : resolved={report['verification']['resolved']}")
        print(f"\nsummary         : {report['summary']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
