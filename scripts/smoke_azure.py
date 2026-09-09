"""Verify the Azure OpenAI wiring end to end.

    uv run python scripts/smoke_azure.py

Checks, in order, stopping at the first failure:
  1. the four AZURE_OPENAI_* variables are present
  2. a plain chat completion reaches the deployment
  3. structured output works (this is what triage/diagnosis/planning rely on)
  4. the agent's own reasoner selects the Azure path
"""

from __future__ import annotations

import sys

from dotenv import load_dotenv

load_dotenv()

from hackathon_agent.config import get_settings  # noqa: E402
from hackathon_agent.contracts import Category, Incident, Severity, TriageResult  # noqa: E402

OK, BAD = "  [OK]  ", "  [FAIL]"


def main() -> int:
    settings = get_settings()

    print("1. Credentials present?")
    missing = [
        name
        for name, value in [
            ("AZURE_OPENAI_API_KEY", settings.azure_api_key),
            ("AZURE_OPENAI_ENDPOINT", settings.azure_endpoint),
            ("AZURE_OPENAI_API_VERSION", settings.azure_api_version),
            ("AZURE_OPENAI_DEPLOYMENT_NAME", settings.azure_deployment),
        ]
        if not value
    ]
    if missing:
        print(f"{BAD} missing: {', '.join(missing)}")
        print("        Copy .env.example to .env and fill these in.")
        return 1
    print(f"{OK} endpoint={settings.azure_endpoint}")
    print(f"{OK} deployment={settings.azure_deployment} api_version={settings.azure_api_version}")

    print("\n2. Plain completion reaches the deployment?")
    try:
        from langchain_openai import AzureChatOpenAI

        llm = AzureChatOpenAI(
            azure_endpoint=settings.azure_endpoint,
            api_version=settings.azure_api_version,
            azure_deployment=settings.azure_deployment,
            api_key=settings.azure_api_key,
            temperature=0,
            timeout=30,
        )
        reply = llm.invoke("Reply with exactly: pong")
        print(f"{OK} model replied: {reply.content.strip()[:60]!r}")
    except Exception as exc:  # noqa: BLE001
        print(f"{BAD} {type(exc).__name__}: {exc}")
        print("        Check the endpoint URL, deployment name, key and quota.")
        return 1

    print("\n3. Structured output works? (triage/diagnosis/planning depend on it)")
    try:
        result: TriageResult = llm.with_structured_output(TriageResult).invoke(
            "Classify this incident and set a severity.\n"
            "Service: payment-service\n"
            "Description: Customers report payment failures.\n"
            "Error: Database connection timeout."
        )
        assert isinstance(result.category, Category)
        assert isinstance(result.severity, Severity)
        print(f"{OK} category={result.category.value} severity={result.severity.value}")
    except Exception as exc:  # noqa: BLE001
        print(f"{BAD} {type(exc).__name__}: {exc}")
        print("        The deployment may not support function calling / structured output.")
        return 1

    print("\n4. Agent selects the Azure reasoner?")
    from hackathon_agent.reasoning import get_reasoner

    reasoner = get_reasoner()
    print(f"{OK} reasoner = {reasoner.name}")
    if "azure" not in reasoner.name:
        print("        Expected the Azure path. Is REASONER_MODE=heuristic set in .env?")
        return 1

    print("\n5. Full triage through the agent's own reasoning layer")
    triage = reasoner.triage(
        Incident(
            incident_id="SMOKE-1",
            service="payment-service",
            description="Customers report payment failures for approximately 15 minutes.",
            error="Database connection timeout.",
        )
    )
    print(f"{OK} {triage.category.value} / {triage.severity.value} "
          f"(confidence {triage.confidence})")
    print(f"       rationale: {triage.rationale[:100]}")

    print("\nAzure OpenAI is wired correctly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
