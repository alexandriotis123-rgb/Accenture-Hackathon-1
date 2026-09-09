# AI-Powered IT Incident Resolution Agent

A stateful, observable LangGraph agent that triages, investigates, diagnoses,
remediates and verifies realistic IT incidents against simulated enterprise
systems — with human approval gating every risky action.

Built for the Accenture / Code.learn hackathon.

```
Incident → Triage → Conditional routing → Parallel investigation (logs · metrics · KB · history)
        → Evidence-based diagnosis → Remediation plan + risk assessment
        → Human approval (high risk) → Simulated execution → Verification
        → Replan / retry on failure → Structured resolution report → Langfuse trace
```

---

## Running it

**Prerequisites:** [uv](https://docs.astral.sh/uv/) for local runs, or Docker.
Nothing else — the simulated enterprise systems are JSON fixtures in the repo.

### 1. Fastest — one incident from the command line

```bash
uv sync
uv run python -m hackathon_agent.cli run A
```

That runs the whole workflow and **stops to ask you** before it touches
anything:

```
--- HUMAN APPROVAL REQUIRED (attempt 1) ---
  service : payment-service
  action  : scale_connection_pool  [risk: high]
  cause   : Database connection pool exhaustion: pool utilisation is at 100% ...
  Approve this action? [y/N]:
```

Answer `y` to execute, `n` (or Enter) to reject. `--yes` / `--reject` skip the
prompt when scripting.

**No credentials are needed.** Without Azure keys the agent runs on a built-in
deterministic reasoner, so everything below works out of the box.

### 2. As a service — Docker

```bash
docker compose up --build
curl localhost:8000/health
```

Comes up on <http://localhost:8000> in about 7 seconds with **no `.env`
required**. Add `--profile langfuse` to get tracing too (see
[Observability](#observability)).

### 3. As a service — locally

```bash
uv sync
uv run uvicorn hackathon_agent.main:app --reload
```

### Using a real LLM

```bash
cp .env.example .env      # fill in AZURE_OPENAI_*
uv run python scripts/smoke_azure.py
```

The smoke test checks credentials, connectivity, structured output and the
agent's own reasoning path, and names the failing step if something is wrong.
Once it passes, every command above uses Azure automatically.

> All four `AZURE_OPENAI_*` variables must be set (`OPENAI_API_VERSION` is
> accepted in place of `AZURE_OPENAI_API_VERSION`). If **any** is missing the
> agent quietly falls back to the offline reasoner. Check with:
> `uv run python -c "from hackathon_agent.reasoning import get_reasoner; print(get_reasoner().name)"`

### Everything else you can run

```bash
uv run pytest -q                                    # 71 tests, no credentials needed
uv run python -m hackathon_agent.cli run B          # the other scenarios
uv run python -m hackathon_agent.cli run C
uv run python -m hackathon_agent.cli run A --json   # machine-readable report
uv run python -m hackathon_agent.cli mermaid        # regenerate the graph diagram
uv run python scripts/api_client.py                 # drive the live API end to end
```

---

## Drive a full incident over the API

```bash
# 1. Submit an incident — the workflow runs and suspends for approval
curl -s -X POST localhost:8000/incidents \
  -H 'Content-Type: application/json' \
  -d '{
        "incident_id": "INC-1042",
        "service": "payment-service",
        "description": "Customers report payment failures for approximately 15 minutes.",
        "error": "Database connection timeout."
      }'

# 2. Inspect the suspended run (state is durable — survives a restart)
curl -s localhost:8000/incidents/INC-1042

# 3. Approve the high-risk remediation; the run resumes and completes
curl -s -X POST localhost:8000/incidents/INC-1042/approve \
  -H 'Content-Type: application/json' \
  -d '{"approved": true, "approver": "judge"}'
```

Step 1 returns `"status": "awaiting_approval"` with the proposed action, its
risk level and the evidence-backed reasoning. Step 3 returns the full structured
report.

## The two risk paths

The risk gate is the point of the whole exercise, so it is worth seeing both
sides of it.

**High risk — stops and asks.** All three handout scenarios land here:

```bash
uv run python -m hackathon_agent.cli run A
```

```
action  : scale_connection_pool  [risk: high]
Approve this action? [y/N]: y

Approval    : approved by cli-operator
Execution   : applied=True
Verification: resolved=True
Status      : resolved
```

**Low risk — executes without asking.** A reversible action on a service that
is not business critical:

```bash
uv run python -m hackathon_agent.cli custom --incident-id INC-LOW \
  --service notification-service \
  --description "Upstream provider returning 503 errors for most requests." \
  --error "upstream connect error"
```

```
Classification: infrastructure / P2
Remediation   : enable_circuit_breaker (risk: low)
Approval      : not_required          <-- no prompt at all
Execution     : applied=True
Verification  : resolved=True
Status        : resolved
```

Worth running both in a demo: the handout's own diagram shows both branches,
but all three of its scenarios are high risk, so the low-risk path is invisible
unless you go looking for it.

**An incident the agent has never seen:**

```bash
uv run python -m hackathon_agent.cli custom \
  --service warehouse-sync-service \
  --description "Warehouse sync API unavailable, memory climbing, pods restarting" \
  --error "OOMKilled"
```

---

## How risk is decided

The handout requires a risk level (FR08) and that high risk needs human
approval (FR10), but it never says what makes an action risky. That policy is
ours:

```python
def assess_risk(action, service_tier):
    if service_tier == "critical":
        return HIGH                       # anything on a critical service
    return LOW if action in LOW_RISK_ACTIONS else HIGH
```

An action is low risk only when it is **inherently reversible** *and* the
service is **not business critical**:

| Action | standard tier | critical tier |
|---|---|---|
| `restart_service` | high | high |
| `scale_connection_pool` | high | high |
| `rotate_signing_key` | high | high |
| `rebuild_query_index` | high | high |
| `clear_query_cache` | **low** | high |
| `enable_circuit_breaker` | **low** | high |

Service tiers come from the mock service registry (`mocks/data/services.json`):
`payment-service` and `identity-service` are critical, the rest are standard.

That is why every handout scenario is high risk — A and B touch critical-tier
services, and C's remediation (`rebuild_query_index`) rebuilds an index on a
live database, which is disruptive whatever the tier.

**The policy is enforced in code, not by the model.** Whatever risk level the
LLM proposes is overwritten by `assess_risk()`, so a model cannot talk its way
past the approval gate.

---

## Not every message is an incident

Triage first decides whether the report is an IT problem at all. If it isn't,
the workflow stops there and answers the person — no tools, no diagnosis, no
remediation:

```bash
uv run python -m hackathon_agent.cli custom --service unknown \
  --description "bla bla bla, what is the weather in Athens?"
```

```
NOT AN IT INCIDENT  INC-CUSTOM
This system is for reporting IT incidents related to the company's services,
and your message doesn't seem to describe an IT issue. If you have a problem,
please include the affected service, what you observed, and any error messages.
```

The guard is conservative on purpose: anything technical, and anything phrased
as a fault report ("something feels off"), is investigated. Refusing a real
incident is worse than investigating an odd one.

---

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/incidents` | Submit an incident and run the workflow |
| `POST` | `/incidents/{id}/approve` | Approve or reject a high-risk remediation |
| `GET` | `/incidents/{id}` | Current status and report |
| `GET` | `/health` | Liveness, active reasoner, tracing state, tool inventory |

Interactive docs at <http://localhost:8000/docs>.

---

## Observability

```bash
docker compose --profile langfuse up --build
```

Brings up Langfuse v3 alongside the agent and **self-provisions the org,
project, login and API keys** — no clicking required. Every run is traced from
the first request.

| | |
|---|---|
| Langfuse UI | <http://localhost:3002> |
| Login | `agent@hackathon.local` / `hackathon123` |

Port 3002 rather than 3000 because 3000 and 3001 are commonly already taken;
override with `LANGFUSE_PORT` in `.env`.

A trace shows the whole run — every graph node, every routing decision, and
every tool call as a `TOOL`-type span:

```
LangGraph  (session = INC-1042)
├── ingest
├── triage
├── route_investigation
├── investigate_logs            └── tool:search_logs
├── investigate_metrics         └── tool:get_service_metrics
├── investigate_knowledge_base  └── tool:search_knowledge_base
├── investigate_history         └── tool:get_incident_history
├── diagnose
├── plan_remediation
├── route_risk
├── human_approval          ← run suspends here
├── route_approval
├── execute
├── verify                      └── tool:check_service_health
├── route_verification
├── close
└── report
```

The incident ID is the Langfuse **session ID**, so the initial run and the
post-approval resume group together as one story rather than two unrelated
traces.

Langfuse Cloud works too — set `LANGFUSE_BASE_URL=https://cloud.langfuse.com`
plus your keys.

> **Version note:** this project's SDK is langfuse 4.x, which requires a
> **Langfuse v3+ server**. It cannot send traces to a Langfuse v2 server — the
> ingestion API changed in v3.

Tracing is optional at runtime. If Langfuse is unreachable the agent runs
unchanged.

## Tests

```bash
uv run pytest -q
```

**71 tests**, none of which need credentials or network — the suite pins the
deterministic reasoner, so it is free and instant regardless of your `.env`.

| Category | Count | File |
|---|---|---|
| Unit | 31 | `test_tools.py` (8), `test_routing.py` (9), `test_reasoning.py` (10), `test_state.py` (4) |
| LLM path (mocked) | 10 | `test_llm_reasoner.py` |
| Scope guard | 16 | `test_scope_guard.py` |
| Integration | 5 | `test_workflow.py` |
| End-to-end | 4 | `test_e2e_api.py` |
| Failure / replanning | 5 | `test_failure_paths.py` |

The handout's minimum is 3 unit, 2 integration, 1 end-to-end and 1 failure path.

`test_llm_reasoner.py` covers the Azure OpenAI path with the model replaced by
a `MagicMock`, so the LLM code is exercised without credentials or token spend.
Note this cuts both ways: because the suite never calls Azure, green tests do
**not** prove the live path works — run `scripts/smoke_azure.py` and one real
scenario after changing prompts, contracts or the reasoning layer.

To run them inside a container:

```bash
docker build --build-arg INSTALL_DEV=true -t incident-agent:test .
docker run --rm incident-agent:test python -m pytest tests -q
```

---

## Demonstrating the failure paths

The interesting behaviour is what happens when things go wrong.

```bash
# A tool dies mid-investigation (FR15). The run completes on degraded evidence
# and reports the failure — it does not invent a root cause, and it does not
# crash. It also never prints 0% for a number it could not measure.
FAULT_INJECT_TOOLS=get_service_metrics uv run python -m hackathon_agent.cli run A --yes

# A remediation fails to take effect (FR13). The agent retries, then succeeds.
SIMULATE_TRANSIENT_FAILURE=true uv run python -m hackathon_agent.cli run A --yes

# A human rejects the plan. Nothing is executed.
uv run python -m hackathon_agent.cli run A --reject
```

`--yes` skips the approval prompt so the failure behaviour is what you see.
Drop it to answer `y`/`n` yourself.

---

## Scenarios

The three visible scenarios from the handout are built in as `A`, `B` and `C`.

| | Service | Evidence | Diagnosis reached | Risk |
|---|---|---|---|---|
| A | `payment-service` | pool utilisation 100%, 4.8s connection waits, CPU normal | connection pool exhaustion | high |
| B | `identity-service` | 62% token validation failures, IdP latency normal | signing key / config mismatch | high |
| C | `order-service` | query p95 4.2s of a 4.8s total, CPU normal | database query degradation | high |

All three are high risk, so none of them shows the auto-execute branch — see
[The two risk paths](#the-two-risk-paths) for a low-risk run.

**Nothing is hard-coded to these.** No code path in the graph branches on a
service name. Services the agent has never seen get a fault archetype inferred
from their reported symptoms, so an unknown service yields coherent evidence
instead of an error — and when the symptoms match nothing, the agent reports low
confidence rather than guessing.

---

## Project layout

```
architecture/      design rationale, generated graph diagram, FR→code→test map
scripts/           smoke_azure.py (verify Azure), api_client.py (drive the API)
src/hackathon_agent/
  contracts.py     typed models shared by every layer
  state.py         the LangGraph state object and its reducers
  graph.py         workflow assembly
  nodes/           stages.py (the workflow) + routing.py (conditional edges)
  tools/           @tool definitions + safe_invoke (FR15 failure absorption)
  mocks/           simulated enterprise systems + JSON fixtures
  reasoning.py     triage / diagnosis / planning / risk policy,
                   Azure OpenAI with a deterministic fallback
  observability.py Langfuse tracing
  persistence.py   checkpointing (SqliteSaver)
  service.py       orchestration shared by the API and the CLI
  api/             FastAPI routes and schemas
  main.py          FastAPI app entry point
  cli.py           command-line runner
  config.py        settings read from the environment
  scenarios.py     the three handout scenarios, as dev fixtures
tests/             unit, integration, end-to-end, failure and scope-guard tests
```

Design decisions and their rationale: [`architecture/README.md`](architecture/README.md).
Requirement coverage: [`architecture/requirements_map.md`](architecture/requirements_map.md).

---

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `AZURE_OPENAI_*` | unset | Azure OpenAI credentials. Unset → deterministic reasoner. |
| `REASONER_MODE` | `auto` | `heuristic` forces the offline reasoner. |
| `LANGFUSE_*` | unset | Tracing. Unset → tracing disabled. |
| `MAX_REMEDIATION_ATTEMPTS` | `2` | Attempts before escalating. |
| `CHECKPOINT_DB` | `/app/data/checkpoints.sqlite` | Durable state for the approval halt. |
| `FAULT_INJECT_TOOLS` | empty | Comma-separated tools to force into failure. |
| `SIMULATE_TRANSIENT_FAILURE` | `false` | Make the first remediation dispatch fail. |

