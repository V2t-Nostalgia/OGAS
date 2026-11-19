# Application-Layer Native Action Discovery

Date: 2026-11-11

## Scope and Outcome

Implemented a cursor-free model action query and exact semantic plan compilation over existing Native infrastructure. No game was started, no Native call or write was made in model replay, no production configuration was deployed, and no commit or push was made. Existing unrelated work was retained.

The protected source comparison covers 338 files under `src/iag/stellaris/execution` and `services/stellaris_native_runtime`: zero changes during this work. Native Runtime, Provider, Recipe, parameter recovery, validation, Broker, Scheduler and their internal enumeration interfaces remain unchanged. The first-16 Provider fallback still exists as infrastructure; the new application exact-target path does not invoke that fallback.

This is not a claim that all 351 Command types can be constructed from arbitrary semantic targets. Unsupported parameter evidence is an explicit capability gap.

## Interface and Implementation

The existing authorized `inspect_native_instances` name now supports two application modes:

```json
{"action_type":"move_fleet","target":{"fleet_id":2,"destination_system_id":222}}
```

```json
{"action_type":"move_fleet","filters":{"fleet_id":{"eq":2}},"order_by":[{"field":"destination_system_id","direction":"asc"}],"limit":8}
```

The actual field names/types come from current authorized capability contracts. These examples illustrate the contract, not authorized game actions. Construction and market retain their existing specialized query interfaces.

- Exact mode normalizes the target through the existing Broker target contract, retaining reviewed optional defaults and preconditions. A resolved Recipe uses existing binding and tuple-witness APIs, then existing Provider validation. It does not enumerate a fixed prefix. Native rejection and missing construction evidence remain distinct.
- Index-only exact mode may use previously evidenced indices as lookup hints, but must freshly validate and match the complete target before issuing an offer. An old index is not reused as proof of current legality. Unknown or changed selectors do not substitute another action.
- Discovery mode consumes internal batches within one model tool invocation. Recipe tuples are deduplicated and filtered before Native validation. Indexed Native-only enumeration must validate before filtering because its existing ABI has no semantic predicate pushdown.
- Application budgets are 256 enumerated Recipe tuples and 64 validation attempts, independent of output `limit` (default 8, maximum 16). Validation batches are at most 16 and respect the existing advertised semantic batch limit. Uncertain Native errors and suspension stop processing; no game-operation retry is introduced.
- Filters support typed `eq`, `in`, `gte`, and `lte`; ordering supports up to four authorized semantic fields. Ordering is deterministic parameter ordering, not an invented utility or cross-resource economic score. Existing construction economic ranking is unchanged.
- Responses report attempts separately from completed Native validations, returned/omitted legal candidates, gaps, domain completeness and ranking completeness. A missing proof is not a Native rejection. Incomplete discovery is not global optimality.

Model action schemas no longer expose `offset` or `continuation`. Candidate presentation removes old cursor fields even from historical candidate pages, while retaining original backend evidence. Ordinary state/data query pagination remains supported. Existing scoped short instance/evidence references remain reversible; replay wire inspection found no 32-64-character hexadecimal identifiers in final B model requests.

Semantic plan compilation now resolves the complete target once through this application query instead of searching four pages. Existing handle-based compilation, PlanBook validation, dispatch, receipt handling, idempotency and execution-time authorization/Native validation remain intact.

## Files

Implementation:

- `src/iag/applications/native_discovery.py`: new bounded application orchestration using existing services.
- `src/iag/applications/native_tools.py`: authorized cursor-free schema, compact parameter signatures and query routing.
- `src/iag/harness/native.py`: Harness query routing and exact semantic compilation replacing four-page search.
- `src/iag/harness/tools.py`: complete bounded query evidence handoff without candidate-page instructions.
- `src/iag/harness/semantic_presentation.py`: candidate cursor suppression, existing reference mapping and ordinary-data pagination separation.

Verification:

- `src/iag/harness/tests/test_native_discovery.py`
- `src/iag/harness/tests/test_responsibility_catalog.py`
- `src/iag/harness/tests/test_semantic_presentation.py`
- `src/iag/platform/tests/test_native_ports.py`
- `tests/experiments/native_action_query_replay.py`

These paths already include other uncommitted work where applicable; this report describes this task's delta, not ownership of their entire Git diff.

## Deterministic Verification

- Broad regression: **363 passed, 26 subtests passed**, 33.04 seconds. Three existing pytest `record_property`/xunit2 compatibility warnings remain.
- Final batch-limit regression: **29 passed**, 12.028 seconds, after respecting the advertised semantic validation batch limit.
- Ruff passed for the new application orchestrator, focused tests and replay runner. Scoped whitespace checks passed.

Coverage includes a 400-object domain with exact target at index 399, one-target validation rather than prefix search, filtering late tuples before validation, separate output/work limits, bounded batching, Native rejection reasons, missing proof, partial coverage, complete no-match, authority rejection before reads, stale/index-shift protection, optional target defaults, state-boundary change, Native suspension, cursor-free schema, compiler replacement and existing reference/role isolation.

Evidence under `.runtime-evidence/`:

- `action-discovery-20261111-final-regression.xml`
- `action-discovery-20261111-final-batch-regression.xml`
- `action-discovery-20261111-infrastructure-before.json`
- `action-discovery-20261111-infrastructure-after.json`

Earlier failed fixtures and the obsolete cursor assertion were corrected and retained in the preceding regression XML files. They were not overwritten or counted as passing runs.

## Real Model-Only Comparison

Model: **DeepSeek Flash, reasoning effort low**, identical model parameters and fixed role/goal/state/permissions/evidence within each A/B case. No temporary R730 model service was started. The tests used HTTPS model calls only and did not execute plans.

Frozen source: `manual-review-evidence-20261104.tar.gz` in the existing supervised evidence directory. Research uses `manual-0004-query.json`; fleet uses `manual-0026-query.json`; state uses `manual-0018-observation.json`. These are historical Native results, not new Native validations. Unrecorded pages return an evidence gap rather than fabricated results.

A reconstructs the old paginated action-tool contract using the current planner. B uses the new application query. Both use the existing Harness, scoped presentation and PlanBook. The retained final controls are research A from `action-discovery-20261111-model03` and fleet A from `action-discovery-20261111-model04`; final B results are in `action-discovery-20261111-model05`. Completed controls were not rerun merely to obtain different numbers.

| Case / arm | Input tokens | Output tokens | Total tokens | Cached input | Model calls | Tool calls | Candidate queries | Seconds | Valid plan |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Research A | 29,038 | 946 | 29,984 | 27,904 | 2 | 1 | 1 | 12.432 | Yes |
| Research B | 29,709 | 930 | 30,639 | 28,288 | 2 | 2 | 1 | 11.876 | Yes |
| Fleet A | 44,325 | 1,104 | 45,429 | 43,008 | 3 | 3 | 2 | 13.490 | Yes |
| Fleet B | 29,327 | 699 | 30,026 | 28,416 | 2 | 2 | 1 | 9.223 | Yes |
| Total A | 73,363 | 2,050 | 75,413 | 70,912 | 5 | 4 | 3 | 25.922 | 2/2 |
| Total B | 59,036 | 1,629 | 60,665 | 56,704 | 4 | 4 | 2 | 21.100 | 2/2 |

Aggregate total tokens decreased **19.56%**. Fleet decreased **33.91%**; research increased **2.18%**, with an additional capability lookup and richer query/coverage contract. Total tool calls did **not** decrease: 4 to 4. Model calls decreased 5 to 4; candidate queries decreased 3 to 2. Cached input is a subset of input, not an additional token total. These are usage and elapsed-time observations, not billing or statistical significance claims.

The B research query returned all three recorded society offers. The B fleet query returned the recorded fleet-2 offer and excluded fleet-1 alternatives by the model's own filter. No relevant candidate was lost within the recorded evidence subset. The historical domains are incomplete; neither replay establishes complete current-game coverage. Both final B plans used real recorded handles and the authorized action, with unknown effects left unknown. Validity was checked through PlanBook and offer identity, not through live Broker execution or game effects.

Raw requests, responses, tool events, plans, fixture references, source manifests and protocol settings are retained per run. Early `model01` did not show a consistent cost reduction; compact authorized parameter signatures were then added. `model03` fleet exposed a replay fixture missing `provider.output`, corrected without a live-game change; that affected pair was not used as the final fleet comparison. `model04` remains preserved, including a lower-cost earlier B result that was not selected instead of final B05. Subsequent optional Broker-default normalization and batch-width fixes affect exact/Recipe paths, not the indexed discovery calls used by final B05; their coverage is deterministic regression rather than another model run.

No fixed random seed was supplied, caches were warm, and this is a two-case small sample. It establishes successful model use and reduced fleet-query round trips, not universal improvement across all commands.

## Remaining Infrastructure Boundaries

1. An unseen exact target for an index-only Native interface cannot be guaranteed reachable without a semantic selector or construction witness. The application returns `native_index_only_exact_target_unavailable`; it does not call the first-16 fallback or guess parameters. A future authorized infrastructure change could expose exact semantic selectors. None was made here.
2. Recipe discovery filters before Native work but does not add new predicate pushdown inside the unchanged tuple enumerator. A partially specified target beyond its 256-tuple application budget may remain unexamined. A fully specified, evidenced target uses the exact witness path instead.
3. Index-only discovery cannot push filters before Native validation with the existing ABI. It consumes at most 64 requested validation slots and reports partial coverage rather than instructing the model to fetch another page.
4. Semantic ordering does not prove strategic utility. Models still decide goals and may make additional distinct queries; the system does not force a particular action or promise a one-call optimal plan.

The requested application refactor is implemented and tested within these explicit boundaries. No live execution, newly recovered Command count, global candidate completeness or autonomous-game success is claimed.
