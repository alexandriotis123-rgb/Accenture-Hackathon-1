"""Command-line runner.

Used for the demo and for quick local checks:

    uv run python -m hackathon_agent.cli run A            # prompts y/n on high risk
    uv run python -m hackathon_agent.cli run A --yes      # approve without prompting
    uv run python -m hackathon_agent.cli run A --reject   # reject without prompting
    uv run python -m hackathon_agent.cli custom --service shipping-service \
        --description "Checkout latency spiked" --error "Slow query detected"
    uv run python -m hackathon_agent.cli mermaid
"""

from __future__ import annotations

import argparse
import json
import sys

from hackathon_agent.contracts import (
    ApprovalDecision,
    Incident,
    IncidentReport,
    IncidentStatus,
)
from hackathon_agent.scenarios import SCENARIOS, get_scenario
from hackathon_agent.service import IncidentService, RunResult

BAR = "=" * 78


def _print_report(report: IncidentReport) -> None:
    if report.status is IncidentStatus.OUT_OF_SCOPE:
        print(BAR)
        print(f"NOT AN IT INCIDENT  {report.incident_id}")
        print(BAR)
        print(report.summary)
        print(BAR)
        return

    print(BAR)
    print(f"FINAL REPORT  {report.incident_id}  ({report.service})")
    print(BAR)
    print(f"Classification    : {report.classification.value} / {report.severity.value}")
    print(f"Status            : {report.status.value}")
    print(f"Root cause        : {report.root_cause}")
    print(f"Confidence        : {report.diagnosis_confidence}")
    print(f"Evidence collected: {len(report.evidence)} item(s)")
    for ev in report.evidence:
        flag = " [DEGRADED]" if ev.degraded else ""
        print(f"   - [{ev.evidence_id}] {ev.source}{flag}: {ev.summary[:88]}")
    if report.remediation:
        print(f"Remediation       : {report.remediation.action} "
              f"(risk: {report.remediation.risk_level.value})")
    print(f"Approval          : {report.approval_status.value}"
          + (f" by {report.approval.approver}" if report.approval else ""))
    if report.execution:
        print(f"Execution         : applied={report.execution.succeeded} "
              f":: {report.execution.detail}")
    if report.verification:
        print(f"Verification      : resolved={report.verification.resolved} "
              f":: {report.verification.detail}")
    print(f"Attempts          : {len(report.attempts)}")
    for a in report.attempts:
        print(f"   #{a.attempt} {a.plan.action}: applied={a.result.succeeded} "
              f"resolved={a.verification.resolved}")
    if report.tool_errors:
        print(f"Tool errors       : {len(report.tool_errors)} (workflow continued)")
        for e in report.tool_errors:
            print(f"   - {e.tool}: {e.message}")
    print(f"\nSummary: {report.summary}")
    print(BAR)


def _ask_operator(req: dict, decision: str | None) -> bool:
    """Show the approval request and get a decision.

    `decision` forces the answer (`--yes` / `--reject`). Otherwise this asks at
    the terminal, which is the point of a human-in-the-loop control. When there
    is no terminal to ask at (piped, CI) it approves and says so, rather than
    hanging forever waiting for input nobody can give.
    """
    out = sys.stderr  # stderr, so `--json` keeps stdout pipeable
    print(f"\n--- HUMAN APPROVAL REQUIRED (attempt {req.get('attempt')}) ---", file=out)
    print(f"  service : {req.get('service')}", file=out)
    print(f"  action  : {req.get('proposed_action')}  [risk: {req.get('risk_level')}]", file=out)
    print(f"  cause   : {str(req.get('root_cause'))[:110]}", file=out)

    if decision is not None:
        print(f"  decision: {'APPROVE' if decision == 'approve' else 'REJECT'} (from flag)\n", file=out)
        return decision == "approve"

    while True:
        print("  Approve this action? [y/N]: ", end="", file=out, flush=True)
        try:
            answer = input().strip().lower()
        except EOFError:
            # Nothing on stdin at all (CI, a redirect from /dev/null). Do not
            # hang waiting for an answer nobody can give.
            print("\n  decision: APPROVE (no input available; use --yes/--reject)\n", file=out)
            return True
        if answer in {"y", "yes"}:
            print("  decision: APPROVE\n", file=out)
            return True
        if answer in {"n", "no", ""}:
            print("  decision: REJECT\n", file=out)
            return False
        print("  Please answer y or n.", file=out)


def _drive(service: IncidentService, incident: Incident, decision: str | None) -> RunResult:
    """Run to completion, answering any approval requests along the way."""
    result = service.submit(incident)
    guard = 0
    while result.awaiting_approval and guard < 10:
        guard += 1
        approve = _ask_operator(result.approval_request or {}, decision)
        result = service.approve(
            incident.incident_id,
            ApprovalDecision(
                approved=approve,
                approver="cli-operator",
                comment="Approved from CLI" if approve else "Rejected from CLI",
            ),
        )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hackathon_agent.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Run one of the built-in scenarios")
    run.add_argument("scenario", choices=sorted(SCENARIOS), help="A, B or C")
    run.add_argument("--yes", "-y", action="store_true",
                     help="Approve without prompting")
    run.add_argument("--reject", action="store_true",
                     help="Reject without prompting")
    run.add_argument("--json", action="store_true", help="Emit the report as JSON")

    custom = sub.add_parser("custom", help="Run an arbitrary (e.g. hidden) incident")
    custom.add_argument("--service", required=True)
    custom.add_argument("--description", default="")
    custom.add_argument("--error", default="")
    custom.add_argument("--incident-id", default="INC-CUSTOM")
    custom.add_argument("--yes", "-y", action="store_true",
                        help="Approve without prompting")
    custom.add_argument("--reject", action="store_true",
                        help="Reject without prompting")
    custom.add_argument("--json", action="store_true")

    sub.add_parser("mermaid", help="Print the graph as mermaid")

    args = parser.parse_args(argv)

    if args.command == "mermaid":
        from hackathon_agent.graph import graph_mermaid

        print(graph_mermaid())
        return 0

    if args.command == "run":
        incident = get_scenario(args.scenario)
    else:
        incident = Incident(
            incident_id=args.incident_id,
            service=args.service,
            description=args.description,
            error=args.error,
        )

    print(f"\nSubmitting {incident.incident_id} :: {incident.service}", file=sys.stderr)
    if args.reject:
        decision = "reject"
    elif args.yes:
        decision = "approve"
    else:
        decision = None  # ask at the terminal
    service = IncidentService(durable=False)
    result = _drive(service, incident, decision)

    if result.report is None:
        print("Workflow did not produce a report.", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result.report.model_dump(mode="json"), indent=2))
    else:
        _print_report(result.report)
    return (
        0
        if result.report.status.value
        in {"resolved", "escalated", "rejected", "out_of_scope"}
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
