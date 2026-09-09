# STATUS — AI-Powered IT Incident Resolution Agent

**Branch:** `trial` · **Last updated:** 2026-09-09

---

## Where things stand

**The full solution is built and verified end to end.** All 15 mandatory
functional requirements are implemented, all 7 LangGraph patterns are
demonstrated (5 required), 71 tests pass, and the container runs from a clean
build and serves the complete incident chain.

> **Scope note:** this was built as a single workstream on the `trial` branch,
> not split across the five roles in `team_plan.md`. The plan's task table
> remains the reference for who explains what during judging — every member
> still needs to be able to speak to their area, per the handout's ground rules.

---

## Done

| Area | State | Evidence |
|---|---|---|
| Contracts & state schema | Done | `contracts.py`, `state.py`; reducers guarded by `test_state.py` |
| Graph assembly | Done | 15 nodes, 4 conditional edges, `graph.py` |
| Triage & classification | Done | Correct category on all 3 visible scenarios |
| Parallel investigation | Done | Up to 4 investigators fan out and back in |
| Tools | Done | 6 LangChain `@tool` functions + `safe_invoke` (handout minimum: 3) |
| Simulated enterprise systems | Done | `mocks/`, 6 fault archetypes, 4 JSON fixtures |
| Evidence-based diagnosis | Done | Cites evidence IDs; refuses to guess without support |
| Remediation planning + risk policy | Done | Policy enforced in code, not left to the model |
| Human-in-the-loop approval | Done | `interrupt()` + resume over HTTP, survives restart |
| Execution & verification | Done | Wrong action genuinely fails verification |
| Replan / retry loop | Done | Both arms: retry a failed dispatch, replan a wrong remedy |
| Failure handling (FR15) | Done | `safe_invoke` wrapper + fault injection |
| Structured final report | Done | All 7 mandated output fields |
| Scope guard | Done | Non-IT reports answered, never diagnosed; deterministic, pre-model |
| Interactive approval | Done | CLI prompts y/N on high risk; `--yes` / `--reject` for scripts |
| API | Done | 4 endpoints; 404/409/422 handled |
| Containerisation | Done | Builds clean, healthcheck passes, non-root user |
| Langfuse tracing | **Done and observed** | Traces verified in the UI: graph nodes + 6 TOOL spans, session-grouped |
| Azure OpenAI path | **Done and verified live** | `scripts/smoke_azure.py` passes; all 3 scenarios resolve on attempt 1 |
| Tests | Done | 71 passing, no credentials needed; LLM path covered with MagicMock |
| Architecture docs | Done | `architecture/` with generated graph + FR→code→test map |

### Verified by actually running it

- **All three scenarios verified on the live Azure endpoint** (`gpt-4.1-mini`),
  each resolving on attempt 1 with the correct remediation, plus an unseen
  service, the tool-failure path and the rejection path.
- **Clean clone → `docker compose up --build` → full chain works.** Verified by
  cloning the branch into a temp directory, with no `.env` present. This caught
  a real bug: an unanchored `data/` rule in `.gitignore` was swallowing the mock
  data fixtures, so a fresh clone returned 500 on every incident. Fixed and
  re-verified.
- Full chain through the container: submit → suspend → approve → resolve
- Suspended approval survived a `docker compose restart`
- 71/71 tests pass on host **and** inside the container
- All 3 visible scenarios reach the handout's expected diagnostic direction
- Two unseen services (`shipping-service`, `warehouse-sync-service`) generalised
  correctly with no code changes

---

## Open items

1. **Grafana dashboard** (optional bonus) not started. Note the consequence of
   staying on Langfuse v3: the class guide
   (`22-grafana-langfuse/grafana-guide.md`) queries the Postgres `traces`
   table, which only exists in Langfuse v2. On v3 traces live in ClickHouse,
   so that bonus needs different SQL against a ClickHouse data source rather
   than the class's copy-paste.

There are no remaining gaps in the mandatory requirements.

## Resolved

- **Langfuse is working end to end.** `docker compose --profile langfuse up`
  self-provisions the org, project, login and API keys, and traces land with no
  manual setup. Verified: every graph node, every routing decision, and all five
  tools appear as `TOOL`-type spans, grouped by incident ID as the session ID.
  Getting there required four real fixes:
  - hardcoded `container_name` collided with a teammate's Langfuse on the same
    machine (container names are global to the daemon, not per-project)
  - single-node ClickHouse cannot create `ReplicatedMergeTree ... ON CLUSTER`
    without Zookeeper — needs `CLICKHOUSE_CLUSTER_ENABLED=false`
  - Langfuse expects the MinIO bucket to already exist; ingestion failed with
    `NoSuchBucket` and dropped every trace while the agent kept working
  - our tool spans used `start_span`, which the v4 SDK renamed to
    `start_as_current_observation`; the failure was hidden by a blanket
    `except`, so tool spans vanished silently. Tracing failures now log once.

## Next actions, in priority order

1. Stand up Langfuse, confirm a trace renders the full path including the replan
   loop, screenshot it for the demo.
2. Add Azure credentials, run all three scenarios on the LLM path, compare the
   diagnoses against the heuristic baseline.
3. Rehearse the demo: the chain the handout asks for is
   incident → workflow → tools → diagnosis → approval → execution →
   verification → structured resolution → Langfuse trace → running container.
4. Decide whether `trial` merges to `master` or stays as the submission branch.

---

## Commands worth remembering

```bash
docker compose up --build                    # the whole thing
uv run pytest -q                             # 71 tests
uv run python -m hackathon_agent.cli run A   # scenario A end to end
uv run python scripts/api_client.py          # drive the live API
uv run python -m hackathon_agent.cli mermaid # regenerate the graph diagram

FAULT_INJECT_TOOLS=get_service_metrics uv run python -m hackathon_agent.cli run A
SIMULATE_TRANSIENT_FAILURE=true uv run python -m hackathon_agent.cli run A
uv run python -m hackathon_agent.cli run A --reject
```

---

## Alignment with class material

Reviewed all 38 in-class examples and aligned where it mattered:

| Class unit | Applied |
|---|---|
| 08/14/16 — `@tool` | All 6 tools are LangChain `@tool` functions; the custom decorator is gone |
| 17 — mock the LLM with `MagicMock` | `tests/test_llm_reasoner.py` covers the Azure path without credentials |
| 25 — `Annotated[list, operator.add]` fan-out | already matched |
| 13 — conditional edges | already matched |
| 18 — `interrupt()` + `Command(resume=)` | already matched |
| 09 — `with_structured_output` | already matched |
| 21 — `from langfuse.langchain import CallbackHandler` | already matched |
| 13/14 — `draw_mermaid()` | already matched |

**Deliberate departures**, with reasons:

- **Azure OpenAI, not `ChatAnthropic`.** Class uses Anthropic throughout; the
  repo and the team decision are Azure.
- **Langfuse v3 + SDK 4.x, not the class v2 stack.** Team decision. Note the
  consequence: the class Grafana guide queries the Postgres `traces` table,
  which only exists in v2 — in v3 traces live in ClickHouse, so that bonus
  would need different SQL.
- **`SqliteSaver`, not `PostgresSaver`** (class unit 19). Sqlite needs no extra
  service and the durability requirement here is only "survive a restart",
  which it meets.
- **Mock enterprise systems and fault archetypes.** No class unit covers
  simulated infrastructure, but the handout requires it.
- **Deterministic reasoner kept** as a runtime fallback. Not class-taught, but
  without Azure keys it is the only thing that makes the CLI, API and Docker
  demo run at all.

---

## Late fixes found by running the live Azure path

The test suite pins the deterministic reasoner by design, so none of these
could have been caught by `pytest`. All three were invisible until a real
endpoint was used:

1. `with_structured_output(RemediationPlan)` returned **HTTP 400 on every
   call** — OpenAI's structured-output mode rejects an open `dict[str, Any]`,
   which `RemediationPlan.parameters` is. Fixed with
   `method="function_calling"` (class unit 09).
2. `FallbackReasoner` caught that 400 and quietly demoted planning to the
   heuristic. Correct behaviour, but it meant **the LLM planner never ran once**
   while the system still looked healthy.
3. The heuristic planner keyed off a `finding=<key>` marker only its own
   `diagnose()` writes, so an LLM-written diagnosis degraded to "unlocalised"
   and produced a generic remediation.

Net effect before the fix: all three scenarios escalated after two wrong
remediations. After: all three resolve on attempt 1.

**Lesson for the team:** green tests did not mean the demo path worked. Run
`scripts/smoke_azure.py` and one live scenario after any change to prompts,
contracts, or the reasoning layer.
