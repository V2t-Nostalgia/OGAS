# Resource-directed construction search

Latest status (2026-11-09): the corrected model-only comparison completed as model05.
All temporary inference processes were independently confirmed exited. Total tokens
fell 35.57%, but 21 resource/objective queries and an explicit wait mean the broader
efficiency/action-quality objective is not fully satisfied. See the final comparison
below; earlier interrupted/invalid samples are retained and excluded.

## Scope

This change replaces model-driven building pagination, not Native enumeration or
execution. Research, military and diplomacy pagination retain their existing
contracts. No game was started and no Native write was performed for this work.
Existing unrelated worktree changes are retained. No commit or push was made.

## Implementation

- `construction_search.py`: definition-backed resource classification, bounded
  selection, Pareto ordering, compact result projection and internal batch grouping.
- `native_world.py`: read the existing signature-checked building database and
  Country colony array, retaining the Native Producer's exact position arithmetic
  (including empty definition slots). Check the domain again before offering results.
- `native_play.py`: one frozen, authorized search window; existing Native-domain
  Provider validation; durable original evidence and query-scoped short references.
- `native_tools.py` and `harness/native.py`: expose
  `search_construction_candidates(resource, objective, limit)` only for an
  Application with `build_building`. Remove that action from the generic instance
  query enum and reject guessed legacy calls in both invocation paths.
- `harness/tools.py`: preload/catalog the new authorized query through the existing
  mechanism and preserve its compact result for department handoff.
- `native_composition.py`: reuse the configured RuleService and source binding.
  Standalone NativePlay can use an explicitly configured rules package; missing
  rule sources produce an unavailable result, not a fallback to model pagination.
- `rules/service.py` and `rules/semantic_facts.py`: reuse effective definition ASTs
  and extend the existing resource fact extraction to `pop_jobs`.
- `tests/rules/test_construction_search.py` and `test_semantic_facts.py`: new
  regression coverage and update the old construction query expectation.

## Search and economic semantics

Resource identifiers come from the current `CStrategicResource` domain. A generic
name not in that domain returns the actual available keys; it is not silently
mapped to an invented resource group. The model chooses the resource and objective.

Building facts come from the existing effective RuleIndex, including its Mod/load
order resolution and recorded package/version checks. Direct `resources.produces`
declarations identify resource relationships. `job_*_add` facts join to the named
`pop_jobs` definition; job capacity and output operands remain potential, not actual
empire income or a proven per-worker conversion. Conditions retain their original scoped
expressions. Scripted/unsupported modifiers and missing definitions remain unknown.

The query prioritizes resource-related positions before unresolved positions.
Other declared-resource positions remain explicitly unvalidated in the coverage
counts; this is not proof of zero target-resource effect. At most 2,048 distinct
definitions are classified and 128 selector positions requested. Adjacent selected
positions are coalesced into existing batches of at most 16; unselected gaps are
not validated. The existing Runtime may evaluate fewer positions; missing evidence
is reported as missing, not as native rejection. These are requested-position
budgets, not claims about the exact number of executed native predicates.

Only returned native-positive offers enter the legal candidate set. At most 16
results can be returned (default 8), independently of the validation budget.

- `max_output`: compare unconditional, known, same-resource base output declarations.
- `balanced`: nondominated fronts over base output and complete construction/upkeep
  resource vectors. Never add minerals, energy or other currencies together.
- `min_input`: componentwise construction cost dominance, with upkeep as a tie-break
  only for equal construction vectors and positive comparable target output.

Equal Pareto fronts are unordered. Candidates without sufficient comparable facts
have `rank_group=null` in a separate incomparable lane; limited output reserves
space for this lane and reports omitted legal counts. `expected_output_delta`
remains null unless an actual increment is proven (none is newly proven here).
`ranking_output` is a base-definition quantity, not actual current income.
Literal cost/upkeep components can still be shown when a complete vector is unknown.
`source_correspondence` distinguishes configured definition evidence from a verified
current package. No result claims global optimality or complete actual-effect ranking.

## Model surface and execution

The construction schema and result contain no offset, continuation or next-offset.
The model cannot call `inspect_native_instances(build_building)` even by bypassing
discovery or using the general read-only callback. Other actions keep their schemas.
No automatic follow-up page is requested from the model on budget exhaustion.

Each query gets a randomly allocated reference namespace, not a truncated hash or a
counter reused across sessions. `B<query>.<ordinal>` resolves to the original stored
offer. The durable record retains full facts, sources, Native pages, original handle,
authority, campaign and snapshot. No hashes or raw evidence paths are projected in
the construction result. Before persisting a Harness intent, the adapter resolves
the short reference into the original immutable instance ID. Fresh actions reject
changed authority/world/date. Durable receipt lookup remains read-only. Repeating
an already recorded Application execution returns the existing Broker result and
does not submit again, including after a date change.

PlanBook, Scheduler, Broker authority checks, current native validation and request
idempotency remain the execution path. No alternate Registry/Provider/writer exists.

## Verification

The final regression run in `construction-search-20261109-regression-final02.xml`
passed 1,046 tests and 272 subtests in 53.93 seconds, with two skips and one existing
environment-dependent real-save metadata test deselected. Ruff passed for the new
implementation/test module; `git diff --check` passed. Tests include the Native
selector guard, final compact semantics and short-reference durable idempotency.

Deterministic coverage includes alloys/minerals/energy classification, three
objectives, cross-resource incomparable vectors, job/conditional/unknown effects,
source-version conflict, late-position relevance before validation, missing versus
rejected validation, budget exhaustion, result limits, exact batch gaps, role
isolation, legacy-call rejection, Native array holes, snapshot/reference scope,
canonical intent compilation and Broker idempotency using the existing fake runtime.
These tests are not live Native experiments.

## Historical replay protocol

Baseline: `e2-model-run03/building_cost-17-A` (2026-11-06), using its exact initial
messages, state, task, role permissions and frozen Native observations. Historical
planning usage is 141,469 input + 1,186 output = 142,655 tokens over eight requests;
planning latency is 504.266552 seconds. The independent factual probe is excluded.

The new model-only run uses Qwen3.8-27B-NVFP4, TP=2, 65,536 context, temperature 0.2,
top-p 0.95, seed 17, 2,048 output tokens, thinking disabled, eight ordinary rounds
and the existing two correction budget. The original deployed argv is reused on a
temporary loopback service, without changing production profiles.

The historical fixture contains 96 queried positions in a declared domain of 498,
four native-positive offers, and definition keys only for those positive offers.
Unrecorded positions and missing keys are never reconstructed by guessing, querying
a new game, or transferring later-world evidence. The replay uses the production
classifier/ranker/projector over that partial oracle, with explicit replay coverage.
This tests the model interface and preservation of known offers, not full-domain
Native performance or search recall.

Offline replay returns all four historical positive handles, with no known-positive
loss. All four are incomparable for the target resource under the captured source
subset: inline-script job/cost mechanisms remain unresolved. There are 22 explicit
native rule rejections, 102 missing-validation positions among 128 requested positions,
and 370 unrequested positions. Seventy old `native_building_slot_unavailable` records
did not assert `native_rule_false`; they are not relabelled as predicate rejections.

The baseline produced a handle-valid plan but asserted without evidence that foundries
produce minerals and are cheapest. Plan validity and economic reasoning quality are
therefore assessed separately.

The first new-model diagnostic (`construction-replay-20261109-model01`) is not the
acceptance comparison. Its inherited experiment validator rejected an explained
empty plan that production HIMA permits, causing an artificial correction. All
four raw calls and the failure/correction note are retained. The corrected runner
accepts an explicit wait before constructing a nonempty StructuredPlan, as the
production path does. API cache-token fields were absent; the diagnostic collector's
zero must be read as unreported, not measured zero. The second run records null.

That diagnostic also exposed a presentation ambiguity: the model treated a Native
positive as only a building-definition unlock. The final shared result semantics
now explicitly identify current country/colony/zone Native legality, distinguish
base cost operands from final charges, and explain that an unresolved resource
relation does not establish an output benefit. No targets or actions were supplied
by the supervisor. The original diagnostic and original frozen fixture are unchanged.

## Preserved interrupted attempt (model02)

This section records the earlier interruption, not the current cleanup/test status.

| Metric | Historical A | Corrected B (model02) |
| --- | ---: | --- |
| Input tokens | 141,469 | Unavailable |
| Output tokens | 1,186 | Unavailable |
| Total tokens | 142,655 | Unavailable |
| Planning model responses | 8 | 0 received before transport loss |
| Planning latency | 504.266552 s | Incomplete |
| Cached tokens | Not established here | Not reported |
| Known positive offers retained in deterministic replay | 4 recorded | 4/4 |

The corrected B service loaded with the recorded comparable parameters. The first
request was sent, then SSH reset with Windows error 10054 and the HTTP stream closed
without a response. `result.json` records `protocol_valid=false` and
`RemoteDisconnected`; its zero totals count received responses only and are not
measured zero inference usage. No final B plan or token reduction is established.
Subsequent SSH connections timed out while Tailscale still responded via DERP.

The invalid model01 diagnostic did receive four responses (62,725 input, 3,040
output tokens; 666.313267 seconds). It used two read-only tool rounds containing
eight resource-directed construction queries and two capability queries, rather
than offsets. Its final response was influenced by the incorrect wait-plan
rejection, so neither that plan nor its token difference is an acceptance result.
This also demonstrates why one bounded search per selected resource must not be
reported as one total search for an entire multi-resource planning conversation.

Model01 cleanup was independently verified: all owned identities exited and GPU
allocation returned to unrelated-service usage. Model02 cleanup could not run over
the lost transport. Its recorded parent is PID 3158204/start 19882563, temporary
loopback port 12501, deployment directory
`/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/evidence/construction-ab-vllm-20261109-02`.
At interruption, exit/resource reclamation was **unconfirmed**, not successful. The prepared
`construction_stop02_20261109.py` verifies PID/start/process group and uses pidfds;
it must only be used after reconnecting and auditing actual identities. Unrelated
Comfy/UI services must not be stopped. No game or Native write was involved.

Local raw evidence is under `.runtime-evidence/construction-replay-20261109-model01`
and `construction-replay-20261109-model02`, including requests, responses, frozen
input, protocol, offline audit, loading samples and launch identities. Immutable
source archives are `construction-search-20261109-source01.zip` and `source02.zip`.
The failed sample is retained rather than overwritten or silently retried.

## Completed comparison: model05

Reconnection verified model02's exact remaining process identities. Its parent,
engine, workers and resource tracker were stopped and independently confirmed gone
before starting the continuation. Production source initially matched frozen source02.
The successful model05 uses the same frozen input bytes, task, permission catalog,
Native observations and Qwen3.8-27B-NVFP4/TP2/64K/seed17/temperature0.2/top-p0.95/
2048-output/thinking-off parameters as the historical A comparison. The historical
A was not rerun. Neither this test nor its repairs use game transport or Native writes.

Two additional issues were discovered and preserved rather than hidden:

1. The construction replay runner omitted A's EconomicStateQueryProvider. Model03
   was aborted while loading, before inference, and its model processes were removed.
   The runner now binds that same provider to the exact frozen observation. It also
   reuses A's existing durable HTTP helper, preserving responses across SSH loss
   without repeating inference. These are experiment-only changes.
2. Model04's actual direct construction calls exposed `KeyError: 'scope'` in
   ModelToolSession.handle. The new result had correctly bypassed legacy pagination
   in the evidence recorder, but the direct return branch still required page_scope.
   The minimal production repair excludes construction_search.v1 from that wrapper
   and adds the schema to NativePlay's unavailable-rule response. Three new focused
   tests passed (observed, unavailable rules, unavailable selector), including unchanged
   legacy research page behavior. The already completed full regression was NOT rerun.
   Model04 was stopped and all its processes independently confirmed gone.

Source03 freezes the two production-file corrections, focused tests and fair runner.
Model05 traffic is in `.runtime-evidence/construction-replay-20261109-model05/`;
`comparison.json` recomputes the following from raw request/response files.

| Planning metric | Historical A | Model05 B |
| --- | ---: | ---: |
| Input tokens | 141,469 | 90,213 |
| Output tokens | 1,186 | 1,694 |
| Total tokens | 142,655 | 91,907 |
| Cache tokens | Not reported | Not reported |
| Model requests | 8 | 4 |
| Read-tool calls (excluding finalize_plan) | 9 | 21 |
| Construction queries | 7 offset pages | 21 resource/objective queries |
| finalize_plan calls | 1 | 1 |
| Sum of request latency, excluding model loading | 504.27 s | 502.23 s |
| Cumulative tool text sent across requests | 160,660 characters | 189,676 characters |
| Known positive offers retained | 4 recorded | 4/4 |
| Valid executable tasks | 1 handle-valid task | 0; accepted explicit wait |

Input tokens decreased 36.23%, total tokens decreased **35.57%**, and model requests
halved. Latency decreased only 0.40%, which is not evidence of a meaningful speedup
from this one historical/current comparison. Tool text transmission increased
**18.06%**. API usage did not expose cache tokens, so cache savings are unknown.

B requested seven resources in its first response, repeated them with balanced,
then repeated them with min_input: 7 resources x 3 objectives, not one total query.
No construction query contained an offset or continuation. Each query returned all
four known positives, an incomplete coverage statement and no invented output score.
Because inline-script costs/effects are unresolved in this captured definition subset,
all four candidates remain incomparable; changing objective did not add information.
The fixture records only 96/498 positions, so full-domain recall and live Native
validation latency are not established.

### Decision-quality audit

- A's plan used a valid foundry handle but asserted foundries produce minerals and
  were cheapest without evidence, and treated colony minerals loss as empire deficit.
- B correctly reported positive empire balances, current country/colony/zone Native
  legality, the known 2-energy definition upkeep operand, and unknown actual charges
  and effects. It did not repeat A's foundry/minerals or cheapest-building claims.
- B chose `tasks=[]`, accepted under the existing explicit-wait contract. This is
  not a successful construction plan, dispatch, effect or autonomous-gameplay result.
- B's narrative said "7 construction searches" although the trace proves 21.
  Audit counts come from raw calls, not model self-report. No population-wide quality
  improvement or multi-seed validity rate is claimed from one case.

### Outcome and next work

The non-paginated interface works and actual planning tokens decreased, but repeated
resource/objective exploration still duplicates evidence and the captured rule
resolution remains insufficient for a supported construction choice. The broader
"one relevant query then decision" efficiency objective is therefore **not fully met**.
Next work should first resolve the already captured parameterized inline-script
cost/job/effect definitions with provenance. Then reuse one snapshot-bound validated
domain for different objective projections, explicitly explain when changing limit
or objective cannot extend coverage, and avoid retransmitting unchanged facts while
keeping them available. No such cache or parser expansion was silently added here.

### Final resource verification

At 2026-11-09T11:00:11Z, the independent final audit found all five recorded temporary
deployment parents absent, no VLLM/llama-server/model-request worker processes and
no listener on 12501. All five cleanup records exist. GPU allocations were 14 MiB
(2080 Ti) and 857 MiB (3080), matching the unrelated-service baseline; those services
were not stopped. Evidence: `construction-final-cleanup-audit-20261109.json` in the
supervised evidence directory. Model05 server.log and the failed model02 server.log
were retained. No production model configuration was changed.

## Remaining limitations

- No new live Native run is permitted or claimed. Exact index/identity and existing
  validation guards are implemented and tested with frozen/fake evidence.
- Parameterized inline scripts, current job staffing and contextual modifiers are not
  evaluated by this change. Complete current cost vectors and actual increments may
  remain unknown; this must not be presented as zero or as a precise economic score.
- The frozen baseline cannot establish recall over all 498 positions or prove that
  important candidates outside the observed domain were retained.
- Finite search can miss relevant legal candidates. Coverage and omitted/incomparable
  counts remain explicit, with no model-facing continuation mechanism.
- Lower transport cost does not by itself establish better strategic choices; inspect
  the actual returned plan and its unsupported claims separately.
