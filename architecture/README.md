# Architecture — AI-Powered IT Incident Resolution Agent

## 1. What this system is

A stateful LangGraph workflow that takes a structured IT incident and drives it
through the full operational loop an on-call engineer would follow: classify,
investigate with tools, diagnose from the collected evidence, plan a
remediation with a risk level, get human approval when the action is risky,
execute it against simulated systems, verify whether it worked, replan when it
did not, and emit a structured report — with the whole path visible in Langfuse.

It is deliberately **not** a chatbot with tools bolted on. The control flow
lives in the graph, not in a model's discretion: routing, the risk gate, the
approval halt and the attempt budget are all explicit edges and policy code.

## 2. Graph

```mermaid
graph TD;
	__start__([__start__]):::first
	ingest(ingest)
	triage(triage)
	investigate_logs(investigate_logs)
	investigate_metrics(investigate_metrics)
	investigate_knowledge_base(investigate_knowledge_base)
	investigate_history(investigate_history)
	out_of_scope(out_of_scope)
	diagnose(diagnose)
	plan_remediation(plan_remediation)
	human_approval(human_approval)
	execute(execute)
	verify(verify)
	replan(replan)
	close(close)
	escalate(escalate)
	report(report)
	__end__([__end__]):::last
	__start__ --> ingest;
	ingest --> triage;
	triage -.-> investigate_logs;
	triage -.-> investigate_metrics;
	triage -.-> investigate_knowledge_base;
	triage -.-> investigate_history;
	triage -.-> out_of_scope;
	investigate_logs --> diagnose;
	investigate_metrics --> diagnose;
	investigate_knowledge_base --> diagnose;
	investigate_history --> diagnose;
	diagnose --> plan_remediation;
	plan_remediation -.-> execute;
	plan_remediation -.-> human_approval;
	human_approval -.-> execute;
	human_approval -.-> escalate;
	execute --> verify;
	verify -.-> close;
	verify -.-> replan;
	verify -.-> escalate;
	replan --> plan_remediation;
	out_of_scope --> report;
	close --> report;
	escalate --> report;
	report --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

Dotted edges are conditional. `architecture/graph.mmd` is generated from the
compiled graph itself (`python -m hackathon_agent.cli mermaid`), so it cannot
drift from the code.

## 3. The seven LangGraph patterns

The handout asks for at least five. All seven are present.

| Pattern | Where |
|---|---|
| Sequential workflow | `ingest → triage → … → report` |
| Scope guard | `triage → out_of_scope` for non-IT reports |
| Conditional routing | `route_investigation`, `route_risk`, `route_approval`, `route_verification` |
| Parallel / fan-out | `triage` fans out to up to four investigators that run concurrently and fan back into `diagnose` |
| Tool calling | investigators plus `execute` / `verify` call the tool layer |
| Human-in-the-loop | `human_approval` suspends the run with `interrupt()` |
| Loop / retry / replanning | `verify → replan → plan_remediation → execute → verify` |
| Specialised-node collaboration | one node per operational stage, each with a single responsibility |

## 4. State design

`IncidentState` (`src/hackathon_agent/state.py`) is the single object every node
reads and writes. Nodes return **partial** updates; LangGraph merges them.

The load-bearing detail is the reducers. Four investigator nodes write
`evidence` in the same superstep, so those fields are declared additive:

```python
evidence:     Annotated[list[Evidence], operator.add]
tool_errors:  Annotated[list[ToolError], operator.add]
attempts:     Annotated[list[AttemptRecord], operator.add]
tried_actions: Annotated[list[str], operator.add]
```

Without `operator.add` the parallel writes would clobber each other and the
diagnosis would silently see one source instead of four. `tests/test_state.py`
guards this directly.

Everything persisted is a Pydantic model or enum from `contracts.py`, and
`persistence.py` derives the checkpoint serialisation allowlist by introspecting
that module — so adding a model cannot silently break checkpoint round-tripping.

## 5. Why the design is shaped this way

### The workflow refuses work that is not an IT incident

`triage` decides first whether the report is an IT, software or infrastructure
problem at all. If it is not, a conditional edge routes straight to
`out_of_scope` -> `report`: no tools run, no diagnosis is produced, no
remediation is planned, and the reporter gets a plain answer instead.

**The guard is deterministic and runs before any model call.** It does not
ask the reasoner. `TriageResult.is_it_incident` carries a default, so it is
absent from the `required` list in the schema the model sees — a model can
simply omit it and Pydantic fills in `True`. That is exactly how `"blabla"`
was once investigated as a genuine incident on the Azure path. A guardrail
cannot depend on a model choosing to populate an optional field. Short-
circuiting here also avoids an LLM call for junk input entirely.

The guard is deliberately **conservative**. Any technical or fault-reporting
vocabulary counts as in scope, because wrongly refusing a real incident is far
worse than investigating something odd. `tests/test_scope_guard.py` pins both
directions, including vague-but-genuine reports like "Something feels off",
and a reasoner that insists junk is an incident cannot override the guard.

### Tools are standard LangChain `@tool` functions

Defined with `@tool` (class units 08/14/16), so each carries a name, docstring
and args schema, and Langfuse instruments every call automatically as a
`TOOL`-type span. They are invoked *deterministically from graph nodes* rather
than selected by a model, because the control flow belongs in the graph.

`@tool` raises on failure, but FR15 requires surviving a dead tool. That is what
`safe_invoke` is for: it returns `(Evidence, ToolError | None)`, so failure is
in the return type and a call site cannot silently forget it.

### Tools return evidence, never answers

The mock backends expose raw observability data — log lines, metric values, KB
articles, past incidents. They never return a conclusion. All inference happens
in `diagnose`. This is what makes "root cause supported by collected evidence"
(FR07) checkable: the diagnosis cites the evidence IDs it used.

### Nothing branches on a service name

No code path anywhere in the graph tests for `payment-service` or any other
literal. Faults are modelled as **archetypes** with observable signatures, and a
service that is not in the registry gets an archetype inferred from the reported
symptoms. An unseen service therefore produces coherent telemetry rather than a
`KeyError`. This is the hidden-scenario defence, and it is enforced by tests.

### The mock world has a ground truth the agent cannot see

`MockWorld` knows which action actually fixes each fault, exactly as reality
does. Applying the wrong remediation runs successfully but leaves the fault
active, so verification genuinely fails and the replan loop has real work to do.
Without this the verify/replan path would be theatre.

### Risk policy is enforced in code, not by the model

`assess_risk()` is the safety control: any action on a business-critical service
is high risk, and otherwise only inherently reversible actions are low risk.
When the LLM proposes a plan, the risk level it returns is **overwritten** by
this policy. A model cannot talk its way past the approval gate.

### Two failure modes, two different responses

An action that *did not take effect* is worth retrying; an action that *ran but
was the wrong remedy* is worth replanning to something else. The `execute` node
distinguishes them by only recording an action in `tried_actions` when it
actually applied. Both arms are exercised by tests.

## 6. Reasoning layer

`reasoning.py` provides one interface with two implementations:

- **`LLMReasoner`** — Azure OpenAI with Pydantic structured outputs. The primary
  path and what runs in the demo.
- **`HeuristicReasoner`** — deterministic rules over the *same evidence*, written
  against signal semantics rather than service identity.

`FallbackReasoner` tries the LLM and falls back on failure, so a rate limit or a
network blip during judging degrades the answer instead of killing the demo.
`REASONER_MODE=heuristic` forces the offline path, which is how the test suite
runs with no credentials, no network and no token spend.

## 7. Observability

Langfuse is attached via callbacks in the run config, so every graph node and
LLM call is traced with latency and token usage. Tool executions get explicit
spans (our tools are plain functions, not LangChain tools). The incident ID is
used as the Langfuse session ID, so the initial run and the post-approval resume
read as one story rather than two unrelated traces.

Tracing is strictly optional at runtime: if Langfuse is unconfigured or
unreachable, the workflow runs unchanged. Observability must never be able to
take the agent down.

## 8. Persistence and the approval halt

`human_approval` calls `interrupt()`, which suspends the run and persists it
through the checkpointer. A later `POST /incidents/{id}/approve` resumes it with
`Command(resume=...)`. Approval therefore survives across separate HTTP requests
— and across a container restart — rather than blocking a worker thread. The API
uses `SqliteSaver` on a mounted volume; tests and the CLI use `MemorySaver`.

## 9. Component map

| Concern | Module |
|---|---|
| Typed contracts | `contracts.py` |
| Graph state + reducers | `state.py` |
| Graph assembly | `graph.py` |
| Workflow stages | `nodes/stages.py` |
| Conditional edges | `nodes/routing.py` |
| `safe_invoke`, fault injection | `tools/base.py` |
| Investigation tools | `tools/investigation.py` |
| Remediation + health tools | `tools/remediation.py` |
| Simulated enterprise systems | `mocks/backend.py`, `mocks/data/*.json` |
| Triage / diagnosis / planning / risk policy | `reasoning.py` |
| Langfuse tracing | `observability.py` |
| Checkpointing | `persistence.py` |
| Orchestration shared by API and CLI | `service.py` |
| HTTP surface | `api/routes.py`, `api/schemas.py` |
| CLI runner | `cli.py` |

## 10. Known limitations

Stated plainly, since a judge will find them anyway:

- **The knowledge base is small** (7 articles). Retrieval is term overlap, not
  embeddings — adequate at this corpus size and much easier to explain.
- **Synthetic evidence for unknown services is archetype-based.** A hidden
  scenario whose symptoms match no archetype falls back to
  `generic_elevated_errors`, which correctly yields a low-confidence
  "unlocalised" diagnosis rather than a wrong confident one.
- **The heuristic reasoner is a safety net, not the product.** It exists for
  determinism in tests and resilience in the demo. The Azure path is the
  intended one.
- **No authentication on the API.** Out of scope for the hackathon; a real
  deployment would put the approval endpoint behind an identity check, since it
  is the control that gates production actions.
