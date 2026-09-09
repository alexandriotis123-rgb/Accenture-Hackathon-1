# Requirement coverage map

Every mandatory functional requirement from the handout, mapped to the code that
implements it and the test that proves it.

| FR | Requirement | Implementation | Test |
|---|---|---|---|
| FR01 | Accept a structured IT incident | `contracts.Incident`, `api/schemas.IncidentRequest`, `nodes/stages.ingest` | `test_e2e_api.py::test_end_to_end_incident_resolution_over_http` |
| FR02 | Maintain workflow state using LangGraph | `state.IncidentState` + reducers, `persistence.py` | `test_state.py` (all) |
| FR03 | Classify the incident and determine severity | `nodes/stages.triage`, `reasoning.*.triage` | `test_reasoning.py::test_triage_classifies_the_three_visible_scenarios` |
| FR04 | Route processing according to incident type or evidence | `nodes/routing.route_investigation` | `test_routing.py::test_investigation_fans_out_in_parallel`, `::test_infrastructure_incident_skips_knowledge_base` |
| FR05 | Invoke at least three meaningful tools | 6 LangChain `@tool` functions in `tools/` | `test_tools.py::test_investigation_tools_return_typed_evidence`, `test_e2e_api.py::test_health_reports_a_ready_agent` |
| FR06 | Collect diagnostic evidence from simulated systems | `tools/investigation.py`, `mocks/backend.py` | `test_workflow.py::test_parallel_investigation_collects_from_every_source` |
| FR07 | Root cause supported by collected evidence | `nodes/stages.diagnose`, `Diagnosis.cited_evidence_ids` | `test_reasoning.py::test_diagnosis_cites_the_evidence_it_used`, `::test_diagnosis_refuses_to_guess_without_evidence` |
| FR08 | Remediation plan with a risk level | `nodes/stages.plan_remediation`, `reasoning.assess_risk` | `test_reasoning.py::test_risk_policy_protects_critical_services` |
| FR09 | Conditional routing for decisions | 4 conditional edges in `graph.py` | `test_routing.py` (all 9) |
| FR10 | Human approval for high-risk remediation | `nodes/stages.human_approval` (`interrupt()`), `POST /incidents/{id}/approve` | `test_workflow.py::test_high_risk_path_suspends_for_approval_then_resolves`, `::test_rejected_plan_is_not_executed` |
| FR11 | Execute a simulated remediation action | `nodes/stages.execute`, `tools/remediation.execute_action` | `test_tools.py::test_only_the_correct_action_clears_the_fault` |
| FR12 | Verify whether remediation resolved the incident | `nodes/stages.verify`, `tools/remediation.check_service_health` | `test_workflow.py::test_high_risk_path_suspends_for_approval_then_resolves` |
| FR13 | Replan or retry when verification fails | `nodes/stages.replan`, `routing.route_verification` | `test_failure_paths.py::test_transient_execution_failure_triggers_a_retry`, `::test_replanning_selects_a_different_action_then_escalates` |
| FR14 | Structured final incident report | `nodes/stages.report`, `contracts.IncidentReport` | `test_e2e_api.py::test_end_to_end_incident_resolution_over_http` |
| FR15 | Handle a tool/workflow failure without crashing | `tools/base.safe_invoke` | `test_tools.py::test_tool_failure_is_absorbed_not_raised`, `test_failure_paths.py::test_workflow_survives_a_failing_tool` |

## Handout output fields (section 2)

Every field the handout mandates in the final output, and where it lives on
`IncidentReport`:

| Required output | Field |
|---|---|
| Incident classification and severity | `classification`, `severity` |
| Evidence collected during investigation | `evidence[]` |
| Probable root cause | `root_cause`, `diagnosis_confidence` |
| Recommended remediation and risk level | `remediation`, `risk_level` |
| Approval status where required | `approval_status`, `approval` |
| Execution and post-action verification result | `execution`, `verification` |
| Final incident status and resolution report | `status`, `summary`, `attempts[]` |

## Testing minimums (section 9)

| Required | Provided |
|---|---|
| 3 unit tests | 57 (`test_tools.py` 8, `test_routing.py` 9, `test_reasoning.py` 10, `test_state.py` 4, `test_llm_reasoner.py` 10, `test_scope_guard.py` 16) |
| 2 workflow/integration tests | 5 (`test_workflow.py`) |
| 1 end-to-end incident scenario | 4 (`test_e2e_api.py`) |
| 1 failure/replanning path | 5 (`test_failure_paths.py`) |

## Beyond the mandatory requirements

| Behaviour | Implementation | Test |
|---|---|---|
| Refuse reports that are not IT incidents | `nodes/stages.triage` guard + `out_of_scope` node | `test_scope_guard.py` (16) |
| Interactive human approval at the terminal | `cli._ask_operator` | exercised manually; the graph-level gate is covered by `test_workflow.py` |
