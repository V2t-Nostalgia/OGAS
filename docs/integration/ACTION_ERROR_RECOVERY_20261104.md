# Action Error Recovery

## Implementation

This change extends the existing RoleModelInvoker, role-scoped Registry projection and plan-validation feedback. It does not add a registry, writer, execution queue or automatic intent translator.

- Discovery retains its existing bounded rounds and reserved final answer. Invalid unsubmitted responses have an independent correction allowance, default two (configurable down to zero through `max_corrections`). A failure on the eighth ordinary round can now receive two corrections instead of falling out of the loop.
- Ordinary corrections expose only the finalizer. An instance/offer/handle validation failure permits one bounded read-only tool round in that correction, followed by finalization. Two such corrections add at most four model calls. This does not retry a game operation, and no write tool becomes callable.
- Unknown action diagnostics query the existing current role-scoped Registry projection. Name similarity and conservative description-token overlap yield at most three recommendations. No reliable match yields an empty list, not a forced replacement. Revoked and foreign-role capabilities are not recommendation sources.
- Unknown analysis-style actions such as `assess_economy` receive a separate diagnostic: move analysis to `objective`/`strategy_summary`, remove the operational node, and explicitly repair dependencies. The model, not the executor, edits the plan. Existing shape and task-graph validation remains in place and its errors are preserved alongside suggestions.
- Invalid handles are never fuzzy-matched. Feedback requires actual authorized query evidence or an honest empty wait plan. Native preparation and execution-time validation remain authoritative; the recovery layer does not declare a handle legal.
- `finalize_plan` gets an action-name enum from the same authorized directory. Empty authority sets `tasks.maxItems=0`. This is assigned capability, not dynamic legality. Local validation remains mandatory even if a provider ignores the schema. Provider-less legacy Harness invocations retain their existing validator contract rather than inventing a registry.

No changes to Native Runtime, Broker, idempotency, uncertain-result reconciliation, role grants, model configuration or production deployment were made. Only fully validated output returns to the existing PlanBook path; intermediate responses are not persisted as executable plans.

## Before / After Offline Replays

| Failure | Before | After |
|---|---|---|
| Final ordinary round emits `assess_economy` | Tool loop ends without an available repair turn | Typed analysis diagnostic; model supplies a replacement plan without the analysis node and with repaired dependencies |
| Final ordinary round has misspelled action | Generic unknown-action failure, possibly no remaining round | Up to three scoped suggestions; model must explicitly choose, no automatic alias |
| `instance_id="n/a"` | Invalid handle can exhaust the final round | Model may obtain real read-only offers once, then return a validated exact handle, or wait |
| Repeated invalid output | Coupled to discovery budget | Exactly two correction attempts by default, then failure |
| Recovery requests further discovery after its read round | No separate recovery phase | Rejected before additional callback execution |

These are deterministic offline reproductions of the A/B failure structures, not a new real-model A/B run. They establish recovery opportunity and safety boundaries, not that Qwen will always produce a correct repaired plan. The original raw A/B evidence remains unchanged under `ab-model-run03`.

## Verification

- Harness, Native Ports and Native Play regression: 128 tests and 22 subtests passed (15.12 s before final wording/import cleanup; final rerun recorded separately).
- New tests cover two corrections after seven discovery calls plus the eighth invalid response, `assess_economy` dependency repair, `n/a` evidence reacquisition and waiting, exhaustion, no extra recovery discovery, description/name suggestions, no-match behavior, role isolation, revoked grants, empty authority and schema immutability.
- Existing integrated pre-submission handle preparation and combined shape/unknown-action feedback regressions remain passing.
- No model service or game was started. No Native write was performed.

Files: `src/iag/harness/planner.py`, `src/iag/harness/tools.py`, `src/iag/harness/tests/test_action_recovery.py`, and the final-round truncation assertion in `test_planning_protocol.py`.

JUnit evidence: `.runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/action-recovery-regression01.xml` and `action-recovery-regression02.xml`.
