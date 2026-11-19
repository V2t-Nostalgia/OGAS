# Evidence-enriched Summary: Research and Implementation Plan

Status: research proposal, not an implemented or accepted capability.

## 1. Scope and Recommendation

Build a deterministic, evidence-carrying presentation layer over the existing
WorldSnapshot, RuleService/RuleIndex, authorized capability catalog, and Native
offers. Provide essential economic facts proactively and attach relevant
definition/context facts to each returned action offer. Retain Model-directed
State Query for comparisons, investigation and source inspection.

This is not a new world simulator, Command Registry, action recommender, Broker,
execution queue, vector database or model. It does not choose a planet, research
project or strategy for the LLM. Native Validation and the existing
PlanBook -> Scheduler -> Broker chain remain authoritative and unchanged.

The main missing link is not another discovery tool: existing state extraction,
definition evidence and native legality evidence are not consistently joined in
the context presented with a concrete action. Improving retrieval alone leaves
basic facts unrequested and does not establish game-mechanic semantics.

This review inspected the current dirty `main` worktree, not HEAD alone. Base
HEAD is `9b8a91dd3d9e118c869fb94c83eed2056da53885`. Existing uncommitted work was
preserved. Only this report was added. No model, game, live Native query/write,
deployment, commit or Push was performed. Historical evaluation results below
are evidence from prior reports, not new experiments.

## 2. Current Implementation and Gaps

Source anchors below are relative to the repository root, with observed line
numbers and function names. Uncommitted changes can move those lines.

| Component / source anchor | Verified implementation | Implication |
| --- | --- | --- |
| `src/iag/stellaris/state/world_snapshot.py:41`, `:70`, `_memo`, `economy_state` | Snapshot identity includes content SHA, campaign and revision; immutable snapshot computations share Futures; economy results are copied before legacy mutable planning | Reuse pinned inputs and single-flight computation; do not introduce a second state store |
| `src/iag/platform/observation.py:198`, `visible` | Builds owned-country economy/research and visibility-filtered military state from one save; extraction errors and snapshot hash are retained | This is the observation boundary, not a proof that the current native process has identical state |
| `src/iag/harness/context.py:367`, `ContextAssembler.build` | Responsibility filtering precedes economic projection; full baseline is retained, current state is explicit, history is not game-rule authority | Enrich after responsibility filtering and keep original observations intact |
| `src/iag/harness/economic_observation.py:36` | All-colony rows, country stock/budget, quality gaps, heuristic alerts, queue heads, research slots and endpoint trends | Good default skeleton; production/upkeep and action semantics are not fully supplied |
| `src/iag/harness/economic_detail.py:15`, `DEFINITIONS` | Metric definitions, units, source paths, normalized workforce estimates, ownership and snapshot checks | Reuse metadata, do not create a competing metric dictionary |
| `src/iag/harness/economic_query.py:85`, `EconomicStateQueryProvider` | Typed select/filter/order/group/aggregate and row windows; frozen-source reads, source hash, unknowns and coverage | Useful deterministic investigation; not a rules/effect engine or historical time-window API |
| `src/iag/harness/planner.py:384`, `src/iag/harness/tools.py:307` | Mode-specific provider composition and completed-read evidence handoff | Integrate here without changing role strategy or execution authority |
| `src/iag/stellaris/game_knowledge.py:338`, `technology_rule` | Area, prerequisites, base cost, flags and numeric direct modifiers with source evidence | Useful seed extraction; not a complete unlock graph, contextual cost or effect forecast |
| `game_knowledge.py:1022`, `construction_cost_rule` | Narrow regular-empire base-cost interpretation, numeric variables and named legacy inline-cost cases; explicit unknown/conditional statuses | Cannot be presented as the final current 4.5.2 charge; its documented coverage includes older vanilla assumptions |
| `game_knowledge.py:1921`, `definition_evidence`; `:1963`, `build_local_rules_context` | Source hashes/excerpts, numeric paths and reference hints; explicitly excludes dynamic modifiers and active mod overrides | Raw evidence is available, but flattened numeric assignments are not applied effects |
| `src/iag/rules/load_order.py`, `store.py:447`, `service.py:43` | Existing content/load-order index, effective definitions, source/AST fingerprints, parser identity, override evidence and public lookup APIs | Prefer this existing source-resolution path over another parser or vanilla-only scan |
| `src/iag/rules/store.py:632` | Same-layer duplicate definitions use a lexical winner and record uncertainty; package reports `engine_loaded: False` | An index winner is not proof of the engine's actual loaded winner; preserve package/override warnings |
| `src/iag/rules/constraints.py:95`, `Evaluator` | Bounded supported trigger evaluation with TRUE/FALSE/UNKNOWN, scope and scripted-trigger uncertainty | Reuse for supported conditions only; it is not a general scripted-effect interpreter |
| `src/iag/platform/service.py:1382`, `rules` | Lazy, serialized RuleService build using configured game/mod order, SQLite and existing Broker catalog | Do not build the full index synchronously once per model call; source configuration still needs runtime correspondence |
| `src/iag/stellaris/execution/native_candidates.py:557`, `:744`, `:881` | Candidate snapshot, relation/parameter evidence, domain fingerprints and bounded candidate enumeration | Preserve this candidate generator; fact dependencies are not interchangeable with predicate dependencies |
| `src/iag/stellaris/execution/native_play.py:146`, `available_instances` | Authorized, bounded search with actual validation; public offers contain handles, parameters, sources, snapshot and native-validation evidence | No uniform building/technology cost/effect/upkeep bundle is automatically attached |
| `src/iag/harness/native.py:27`, `NativeHarnessAdapter`; `src/iag/applications/native_tools.py` | Shared authorized Native instance schema; Harness forwards instance queries to NativePlay | Enrich the common response, not just one of the two callers |
| `src/iag/stellaris/execution/native_world.py:866`, `script_state` | Typed serializer-backed scalar/reference evidence; unrecovered containers/effects remain unknown | In-process object access does not by itself calculate a building's net benefit |
| `src/iag/applications/research_strategy/agent_tools.py:299`, inspection path | Legacy research inspection already joins saved candidate IDs to `technology_rule` definitions | Reuse knowledge extraction, not the old execution/role pathway; saved alternatives are not fresh Native legality |

### Concrete integration risks

1. `game_knowledge` uses path-keyed LRU caches for several definition/variable
   helpers. A content edit at the same path is not represented in those keys.
   It also finds the first matching vanilla definition, whereas the public rule
   index models a broader load order. Do not silently mix their authorities.
2. RuleIndex preserves AST and source identity, but that is not engine semantic
   equivalence. The winner record alone is insufficient: read its override
   evidence and package warnings, including uncertain same-layer resolution.
3. The observed summary includes colony profit but not all production/upkeep
   breakdowns. Model Query can retrieve them, but the model may not ask.
4. Native-positive offers prove a specific validity result, not final cost,
   affordability headroom, future production, unlock completeness or causal
   effect. Capability-level historical `evidence_tier` is also not an effect
   guarantee for a new offer.
5. `available_instances` can freeze/pause a native frame and performs bounded
   validation work. Calling it invisibly during summary rendering would add
   latency and lifecycle coupling. First reuse completed offer pages; any future
   prefetch belongs at the existing explicit frozen read boundary.
6. Basic definition coverage omits important dependency families in the legacy
   `DEFINITION_DIRS`, notably jobs. A building's job-capacity modifier is not its
   actual monthly resource output. Expanding reference closure is necessary;
   treating every referenced number as a contribution is incorrect.

### Existing experimental motivation

See `docs/integration/ECONOMIC_STATE_QUERY_MODEL_AB_20261105.md` for raw artifact
locations, seeds, corrections and limitations.

| Prior result | Full | Old Summary + Detail | Summary + Query |
| --- | ---: | ---: | ---: |
| Primary planning tokens, six runs/arm | 264,689 | 302,017 | 315,648 |
| Primary known-fact recall | 68/74 | 72/74 | 60/74 |
| Primary protocol/handle-valid plans | 6/6 | 6/6 | 6/6 |
| Explicit-comparison planning tokens, two runs/arm | 237,552 | 164,003 | 113,465 |

The primary Query arm left 14 known production/upkeep facts unrequested, not
incorrectly computed. The supplementary Query arm used model-selected batches
and aggregates and reduced planning tokens by 30.8% against Detail. Its latency
is not a clean general comparison because of transport interruptions and small
sample size. The supplementary factual probe also required a documented scope
wording correction/sensitivity analysis.

Retained plans include unsupported queue-payment, technology-benefit and
accounting explanations despite valid handles. These observations justify
testing proactive facts, but do not prove that enrichment will solve model
reasoning or improve gameplay. No new performance benefit is claimed here.

## 3. What Can Be Stated Reliably?

Use separate axes for **source**, **applicability**, **coverage** and **freshness**.
A single confidence score or a single `verified` flag would conflate them.

| Fact | Deterministic extraction / calculation | What remains unproven |
| --- | --- | --- |
| Country stock and saved monthly budget | Read exact snapshot values with units/date/source | Stock change is not income; saved budget is not measured cash flow |
| Colony production, upkeep and profit | Read each recorded series separately | Their sums need not reconcile with country budget; an accounting residual is not automatically non-colony income |
| Building base cost / time / direct upkeep | Extract supported literals and resolved variables at exact AST paths | Final empire/planet-adjusted charge, construction speed, activation and upkeep multipliers |
| Building direct production or job capacity | Preserve effect scope, operation and conditions; resolve supported values | Jobs filled, population conversion, final job output and net empire benefit |
| Job production/upkeep | Follow exact job definition references and retain their conditional resource blocks | Actual assignment, species/empire variants, stability and engine modifiers unless all required evidence and arithmetic are verified |
| Technology modifiers / prerequisites | Extract direct modifiers and prerequisite expressions with source paths | Completion ETA, marginal empire output and complete dynamic unlock behavior |
| Reverse technology dependencies | Index typed references from buildings/jobs/other supported definitions | A dependency is not sufficient unlock proof; preserve AND/OR, scope, other conditions and visibility |
| Native action legality | Reuse current authorized candidate validation evidence | Full rule explanation, exact charge or outcome; revalidate at execution |
| Queue state | Recorded items, work/progress and resource metadata | Unpaid cost, a future stall or refund unless separately evidenced |
| Historical change | Compare compatible saved endpoints; MoM=30, YoY=360 game days under existing contract | Causality, missing intermediate events or interpolated history |
| Receipt effect | Only the effect actually established by existing verification | Other effects, future repeatability or a generic economic multiplier |

For a definition expression, distinguish:

- `literal`: exact syntax/value at a pinned source path; applicability may be
  unresolved.
- `evaluated`: a supported deterministic expression evaluated with a complete
  recorded read set and validated operator semantics.
- `observed`: a typed saved/native value at a specific frame.
- `native_quote`: reserved for a future verified read-only engine calculator;
  no such generic economic quote is established by this review.
- `unknown`, `conflict`, `unsupported`: retain reason and relevant source refs.

Do not infer quantity semantics from a field name or suffix alone. A modifier
coefficient, workforce quantity and population count require explicit units and
scope. Unknown is not zero. A false condition is not an active contribution;
an unknown condition must not become an unconditional benefit.

The initial compiler should support small, tested structural families, not
per-Command handwritten economic guesses: resource blocks, typed modifier
operations, explicit prerequisites, and reference edges. Preserve unsupported
branches. Parameterized inline scripts, scripted values/effects, repeated keys,
local variables, scope transitions and cyclic references need tested semantics
before evaluation; otherwise expose their existence and unresolved status.
Localized tooltip text is a label/explanation source, never a numeric oracle.

## 4. Proposed Architecture

```text
configured definitions + load-order evidence -> existing RuleIndex
                                               |
                                      typed definition facts
                                               |
WorldSnapshot -> owned observation -> authorized role projection
                                               |
                              deterministic contextual fact binding
                                      /                     \
                         complete compact overview      existing offer page
                                      |                     |
                              ContextAssembler       evidence attachment
                                      \                     /
                                      model decision
                                            |
                              existing PlanBook -> Scheduler -> Broker

Model-directed Query -> same pinned state / fact references for deeper analysis
```

The graph above describes data flow, not a new execution graph or scheduler.

### 4.1 Fact contract

Proposed immutable `DecisionFact` fields:

```text
fact_id, semantic_revision
subject: {kind, stable_definition_key or generation_bound_object_ref}
predicate, value, unit, operation, scope, time_basis
origin: literal | evaluated | observed | native_quote | receipt
applicability: definition_only | applies | does_not_apply | unknown | conflict
condition_refs[], dependency_refs[], evidence_refs[]
coverage: {supported_nodes, unresolved_paths[], omitted_reason}
binding: {rule_package_fingerprint, snapshot_sha, native_frame_id?, country_id}
```

Source evidence records reuse rule source spans/file hashes, AST identity,
observation pointers/hashes and native validation/receipt identifiers. Record
compiler/evaluator versions. Stable fact IDs are content-derived identities,
not executable instance IDs. A declaration can be accurately sourced while its
runtime applicability remains unknown.

Rules and state require an explicit correspondence record. Match configured
game build, mod/load order and available runtime identity. If the active
installation cannot be proved, label definition facts as configured-source
facts, not current-engine facts. If save and native offer frames differ, retain
both identities; do not join them as a single current state merely because the
game date matches. Unmatched contextual values become unknown/stale; the
original legal offer is not erased.

### 4.2 Proactive economic overview

Keep all owned colonies, not only anomaly-ranked planets. Proposed minimum:

- Country stock, saved budget and comparable trends, with a shared unit/source
  dictionary rather than repeated explanatory paragraphs.
- Every colony's identity, observed production/upkeep/profit resource maps,
  workforce/housing/amenities/stability, concise development signals, and queue
  depth/head/progress. Zero values may use an explicit sparse encoding only when
  source completeness proves zero; absent resource entries remain unknown.
- Queue items grouped by definition for descriptions; no assumption about
  remaining payment. Keep precise item details available through Query.
- Current research slots, documented progress units, and known direct effects
  of current projects where source binding is available. Do not inject the full
  completed technology history or the whole tech tree.
- Explicit missing-data, stale-binding and unresolved-rule coverage, not a long
  series of negative instructions.

Production/upkeep are proposed default additions because existing experiments
show their omission, not because all raw fields should be copied. Measure a
compact column-oriented representation with a shared schema against row JSON.
Do not reduce completeness to meet a token target. If the mandatory overview
cannot fit the context, record that condition and use the existing failure or
budget-handling path; never silently drop colonies or claim complete coverage.

Descriptive anomalies remain separate from verified mechanics. Existing
stability/crime thresholds are heuristics, not native rule thresholds. Fact
selection may be relevance-based; it must not choose operational targets or
change a model's strategy.

### 4.3 Enriched Native offers

For each already authorized returned offer, attach:

```text
decision_facts:
  definition_ref
  base_costs / contextual_costs (separate, each with status)
  direct_effects / conditional_effects / job_capacity
  direct_upkeep / conditional_job_inputs_outputs
  constraints_and_unresolved_dependencies
  fact_refs / source_binding / coverage
```

The page carries a deduplicated `fact_dictionary`: repeated building/technology
facts appear once, while each offer adds only target-specific bindings. Essential
meaning and quantities are included in the same response, not hidden behind an
ID that requires one tool call per candidate. Detailed AST/source excerpts stay
available on demand.

Enrich after existing role/Application authorization and Native validation, in
the common NativePlay response path used by both Application tools and Harness.
Resolve semantic targets from proven recipe/parameter-source/definition
relations. Never guess a building or technology from a similar action name.
Unresolved target mapping produces an explicit missing-facts record.

Preserve offer count/order, candidate ID, instance ID, parameters, pagination,
snapshot and validation fields. Do not filter out Native-positive candidates
because their effects are unknown. Do not add semantic fields to canonical
execution payload hashes or reinterpret them as authorization. Both the old
offer and its presentation bundle must remain auditable.

Initially, attach facts to pages the model already asks for; no additional
candidate search or Native calls are required. This removes *per-candidate
mechanism queries*, not the need to discover a current legal action. It does
not claim that a budget-limited page is the complete legal set. Automatic page
prefetch, broader candidate search and ranking are separate experiments, not
prerequisites for this architecture.

### 4.4 Query and authority

Retain existing `query_economic_state` for object/metric selection, comparison,
aggregation and explicit coverage. It should reuse the same metric definitions
and fact IDs, not recalculate a different interpretation. Extend describe/source
inspection through the existing authorized provider only when useful; do not
expose a global unfiltered RuleIndex search to all roles.

Apply role and Application scope to facts, reverse-reference traversal, source
excerpts, query results, error suggestions and caches. Economy can see its
economic/research effects; it must not receive military action names, schemas or
parameters through a technology dependency. Cross-domain consequences may be
represented as an authorized high-level strategic fact, not operational tooling.
The Supreme Leader gets macro facts and department-level outcomes, not executable
offer bundles. Completed histories are retained; old model assertions are not
upgraded into facts or silently rewritten.

## 5. Interfaces and File Ownership

These are proposed interface shapes, not code added by this task.

| Interface | Inputs / outputs | Proposed home and reuse |
| --- | --- | --- |
| `compile_definition_facts(package, definition_keys)` | Exact effective AST/source closure -> immutable facts, references, unsupported nodes | Small new `src/iag/rules/semantic_facts.py`; expose via existing `RuleService`, use `RuleIndex.definition_nodes`, `RuleService.source` and override evidence |
| `bind_decision_facts(facts, observation, native_frame=None)` | Pinned state and recorded supported dependencies -> contextual applicability/values | Same semantic layer with typed state adapter; no live IO inside evaluation |
| `project_economic_evidence(observation, baseline, facts, scope)` | Authorized complete overview + compact fact dictionary | Extend `economic_observation.py`; reuse `economic_detail.DEFINITIONS` and Query variable metadata |
| `enrich_offer_page(page, bound_facts, scope)` | Existing authorized page -> additive presentation metadata | Small shared helper in execution layer called by `native_play.py`; both `native.py` and `native_tools.py` receive identical semantics |
| `resolve_fact_evidence(refs, scope, snapshot)` | Authorized source references -> existing stored/source evidence | Existing rule/query provider composition, not a second unrestricted tool catalog |
| Persist enrichment bundle | Exact projected wire, source refs, schema revision | Existing HarnessStore context/audit storage; raw observation remains authoritative |

Expected integration files: `src/iag/rules/service.py`, `store.py` only where
typed reference indexing is necessary, `src/iag/platform/service.py` for injected
rule access, `platform/observation.py` for pinned source metadata,
`harness/economic_observation.py`, `economic_detail.py`, `economic_query.py`,
`context.py`, `contracts.py`, `planner.py`, `storage.py`, and
`stellaris/execution/native_play.py` plus its common presentation helper.

`WorldSnapshot` memoization can host per-snapshot binding results. Avoid changing
legacy `game_knowledge` consumers wholesale: adapt verified helpers against the
same package identity incrementally. Do not add another Clausewitz parser.
Do not change NativeRuntime, Command builders, PlanBook scheduling, action grants
or Broker submission semantics for these phases.

## 6. Precomputation, Dependencies and Caches

### Recommended order

1. Precompute reusable definition facts by **rule-package content identity**,
   once per package, and bind only definitions needed for the current overview
   or authorized offer page. Batch keys, deduplicate references.
2. Use snapshot-scoped memoization for contextual binding. Start with complete
   invalidation on a changed snapshot/frame; establish a correctness oracle.
3. Add finer dependency invalidation only after profiling demonstrates benefit.
   Record all state reads, rule nodes and authority dependencies. Compare every
   incremental result against full recomputation in regression/shadow tests.

Cache keys must cover package/AST/compiler versions, save hash, timeline/session
epoch, country, relevant native frame/full-generation refs and authorization
revision where the output is role-specific. Game date alone is insufficient:
same-day construction, research changes, load/rebound and grant revocation can
change the answer. Static facts can be shared internally; role-bound rendered
bundles cannot be shared across authority contexts.

Reference graph edges should describe typed relationships such as
`building -> job -> resource block` or `technology -> prerequisite use`. Keep
that graph distinct from NativeWorld object relations and task dependencies.
Cycle detection yields unresolved coverage; it must not invent a topological
execution order. Unknown script scope forces broader invalidation.

No complete event feed has been established for this proposal. Derive changed
inputs from compatible snapshots, not assumed live hooks. Dependency cache hits
must never skip execution-time Native validation. Persist compact facts and
source hashes; retain original source evidence once rather than duplicate full
excerpts in every model call. Measure index build CPU/RSS/disk separately from
warm projection cost and model inference.

| Alternative | Benefit | Cost / decision |
| --- | --- | --- |
| Full raw definitions in every prompt | Maximum available syntax | High tokens, no semantic guarantees; reject as default |
| Model asks for every definition | Minimal initial payload | Repeated calls and unrequested facts; keep only for deeper exploration |
| Package precompute + snapshot binding | Shared work, deterministic facts, simple invalidation | Recommended first implementation; unknown semantics stay explicit |
| Fine-grained dependency DAG | Reuses unchanged facts | Hidden dependencies risk stale facts; defer until measured |
| General streaming incremental-view engine | Potentially efficient large continuous joins | Requires reliable deltas, adds state-system complexity; not justified now |
| RAG / extra semantic model | Flexible descriptions | Cannot establish engine truth; excluded by scope and unnecessary here |

## 7. External Implementations and Transferable Lessons

External designs guide engineering choices; none proves Stellaris mechanics or
predicts OGAS performance. Sources were inspected for this report.

- **Hybrid agent context.** Anthropic describes upfront context combined with
  just-in-time exploration, and the latency/dead-end risks of runtime search.
  Adopt proactive essential facts plus optional Query; do not infer that one
  retrieval policy is optimal for all OGAS goals.
  [Effective context engineering](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents).
- **Concrete game-agent API.** Factorio Learning Environment's recipe tool
  obtains the player's force recipe in Lua and returns typed ingredients and
  products in Python. This is a useful pattern for supplying structured game
  facts instead of asking a model to remember them. It is not evidence that OGAS
  already has an equivalent native calculator.
  [Server implementation](https://raw.githubusercontent.com/JackHopkins/factorio-learning-environment/main/fle/env/tools/agent/get_prototype_recipe/server.lua),
  [client implementation](https://raw.githubusercontent.com/JackHopkins/factorio-learning-environment/main/fle/env/tools/agent/get_prototype_recipe/client.py).
- **Prototype versus contextual quantity.** Factorio documents recipe ingredients,
  products and productivity-aware output separately. Borrow that explicit
  distinction between definition and evaluated quantity, not its arithmetic or
  API assumptions.
  [Factorio recipe API](https://lua-api.factorio.com/latest/classes/LuaRecipePrototype.html).
- **Dependency-aware incrementality.** Bazel Skyframe uses immutable values and
  explicit dependency reads; hidden reads invalidate correctness. Borrow content
  keys, tracked inputs and conservative invalidation. Do not introduce Bazel or
  a build system into the runtime.
  [Skyframe](https://bazel.build/reference/skyframe).
- **Backend query optimization.** DuckDB demonstrates filtering before joins,
  eliminating cross products and applying bounded ordering in the backend.
  Apply the principle to batch fact-key joins and authorized projection. Do not
  use Top-N to silently remove colonies/candidates or replace the existing
  small-state Query engine without profiling.
  [DuckDB optimizer implementation discussion](https://duckdb.org/2024/11/14/optimizers).
- **Provenance.** W3C PROV distinguishes source entities, deriving activities and
  derivations. A minimal source/fact/evaluator-reference record is enough here;
  an RDF server or universal knowledge graph is not required.
  [PROV-DM](https://www.w3.org/TR/prov-dm/).

## 8. Phased Delivery and Rollback

Each phase is independently testable. These phases are a proposal, not a claim
of partial acceptance against unrelated OGAS-019/020 requirements.

| Phase | Deliverable | Exit condition | Rollback |
| --- | --- | --- | --- |
| E0: Semantics/source contract | Fact contract, effective-source binding, supported-node inventory, independent golden fixtures | Base/context/observed facts separated; unknown/override/mod/version cases preserved; no authorization leak | No model-visible change; discard versioned derived cache only |
| E1: Complete compact overview | All-colony production/upkeep/profit and existing metrics, shared definitions, pinned source refs; optional shadow projection | Mandatory-fact and colony coverage equals source; zero value/unit/source mismatches; full/raw modes unchanged | Keep current `full`, `summary`, `summary_detail`, `summary_query`; enrichment opt-in/off by default |
| E2: Offer fact attachment | Building and research structural facts on existing authorized pages, batch source resolution, Query evidence access | Exact candidate/handle/order/pagination equivalence; no extra Native calls; unsupported effects explicit; both caller paths tested | Disable attachment; original offers and all historical evidence remain usable |
| E3: Evidence-led optimization | Dedup encoding, package precompute, only justified dependency cache refinements | Full-recompute equivalence across mutations plus measured end-to-end cost/quality result | Disable incremental reuse independently; recompute using pinned inputs |

Model-only evaluation follows E1/E2 and is repeated after E3. Do not promote a
new default solely because compilation/unit tests pass. Future native final-cost
or effect-calculator bindings require separate ABI/lifecycle and same-state
validation work. They are not prerequisites for honestly labelled base facts,
and are not authorized by this research-only request.

New mode/flags should affect only presentation. Preserve old schemas/defaults
and additive versioned metadata. Store source bindings and the exact model wire
for each run. No migration rewrites old receipts, strategy histories or snapshots.
Unsupported evidence should degrade to explicit unknown, not revoke an existing
legal capability or silently restore an unscoped raw dump.

## 9. Tests and A/B Acceptance

### Deterministic tests before model evaluation

- Source resolution: vanilla/mod replacement, same-layer duplicates, inline and
  local/global variable scope, content changes at identical paths, missing files,
  parse failures, package/runtime mismatch and unavailable source installation.
- Semantics: conditional true/false/unknown, unsupported scripted expressions,
  repeated modifiers, unit conversion, job slots versus filled workforce,
  direct versus conditional upkeep, research coefficients versus final effects.
- State: absent/zero/negative values, all-colony coverage, incomplete source maps,
  queue metadata, stock versus budget, incompatible history, same-date mutation,
  changed generation/country/timeline and conflicting save/native frames.
- Authority: economy/military/diplomacy/leader boundaries, error messages,
  reverse references, source drill-down and cached results after grant revocation.
- Execution equivalence: original/enriched offers have identical executable
  fields, order, pagination and validation-call counts; downstream plans and
  idempotency hashes remain unchanged. No Native write occurs in these tests.
- Cache oracle: full recomputation equals warm/incremental results on every
  fixture mutation; unresolved dependencies cannot reuse a false complete result.
- Evidence: an independent audit reads raw source/snapshot values rather than
  invoking the compiler under test to generate its own oracle.

### Controlled model-only experiment

Use identical model/checkpoint/configuration, role grants, goals, snapshots,
recorded Native offer pages and Action Recovery settings. Preserve the current
three baselines where practical: Full, Summary + Detail, Summary + Query. Add
Evidence-enriched Summary + Query. Use at least five fixed seeds across six or
more scenario families, rotate arm order and account for prefix-cache effects.
Do not change production configuration or start gameplay for this experiment.

Include resource deficits, profitable expansion, normal and abnormal colonies,
occupied/empty queues, job-capacity versus actual output, research modifiers and
conditional unlocks, missing rules, mod overrides, and state/frame conflicts.
Mix broad goals with explicit comparisons. Do not name a preferred target or
require a specific tool. Controlled fixtures without genuine recorded offers
must not acquire fabricated handles; safe no-action is a valid outcome.

Use two ablations on the same cases: enhanced overview only, then overview plus
offer facts. This separates improved default state coverage from action-effect
understanding. Capture every assembled context, query, correction, proposal and
final plan. Distinguish spontaneous mistakes from injected protocol errors.

| Metric | Definition / proposed gate |
| --- | --- |
| Source fidelity | 100% supported returned values/units/scopes/source references agree with independent oracle; unresolved facts never emitted as known |
| Mandatory coverage | All source colonies and declared default metrics represented; explicit unknown for absent data; no candidate coverage loss |
| Authority and execution invariants | Zero cross-role tool/parameter leakage, stale-handle acceptance or executable-payload changes |
| Factual availability | Facts present initially or in actually acquired evidence / answerable facts; report initial and acquired separately |
| Factual recall | Correct answers / oracle-known facts, with per-object and all-owned scope explicit; unknowns and false assertions separate |
| Mechanism error rate | Unsupported cost, effect, unlock, prerequisite or accounting claims per relevant decision; grade blinded against evidence, not model confidence |
| Plan quality | Contract-valid plans, evidence-supported rationale, handle-valid tasks and justified no-action separately; no execution-effect claim |
| Total cost | Input/output/reasoning tokens over complete planning and corrections, tool callbacks, model calls, CPU/RSS/index/disk costs; probes separate |
| Latency | Server inference and client wall time separately; cold package build and warm projection P50/P95, transport failures retained |
| Cache correctness | Zero stale-fact mismatches under mutation replay; hit rate, recomputations and invalidation breadth reported |

Proposed promotion criteria: deterministic gates above must pass; paired
known-fact recall and valid-plan rate must not regress by more than 2 percentage
points, and critical mechanism errors must not increase. Treat confidence
intervals too wide to establish these bounds as inconclusive, not a pass.
A useful initial efficiency target is at least 15% fewer total planning tokens
or 25% fewer basic-fact callbacks against Summary + Query, without increasing
planning P95 latency by more than 10%. These are proposed evaluation targets,
not measured results or permission to sacrifice correctness. If extra facts cost
more tokens but materially improve decision quality, report that trade-off and
retain opt-in status rather than calling it a cost optimization.

Do not repeat the earlier probe ambiguity: each question names its object or
aggregation scope. Score availability separately from recall, and reasoning
separately from plan validation. Fixed offer replay proves model-only compatibility,
not current-game dispatch, effects, campaign success or complete legal coverage.

## 10. Remaining Questions and Decisions

No product decision is required to begin E0/E1 once implementation is authorized.
The following require evidence, not invented rules:

- How reliably can the configured rule package be matched to the running game,
  especially active mod order and engine duplicate-definition resolution?
- Which cost/modifier/operator families can be supported with exact scope and
  units from current 4.5.2 evidence? Inventory actual archived definitions before
  promising a coverage percentage.
- Does proactive production/upkeep plus deduplicated candidate effects reduce
  mechanism hallucination enough to justify initial token growth?
- Is projection expensive enough to warrant fine-grained dependency caching?
  Start with existing snapshot memoization and measure.
- If accurate final contextual costs are needed, which existing read-only native
  selectors/calculators have independently proven ABI and lifecycle? This review
  establishes no new binding.

Recommended next implementation is **E0 + E1, then E2 on building/research
offers**, followed by the controlled comparison. Do not begin with a universal
economic simulator, autonomous candidate ranking or a large dependency engine.

## Appendix: Selected Inspected Source Hashes

SHA-256 of worktree files at inspection; HEAD alone does not identify this state.

| File | SHA-256 |
| --- | --- |
| `src/iag/harness/economic_observation.py` | `24e0e6742097084304549fe0bf9caedb3886351c14dcd4fbef70c13fe8d4e021` |
| `src/iag/harness/economic_query.py` | `a16dbccbf0740f083942da027723317b2eb5898ec4db5d65305bf8c6ede3479f` |
| `src/iag/stellaris/game_knowledge.py` | `837bbd3477f0e38252379e56639a20398d30d1d10c1c96ee0e20ace71ce7bbd0` |
| `src/iag/rules/store.py` | `4a0ea50f99ab14fa33d2f996fdcdf3a750b56da36e9d9ead58d729f4baea2d16` |
| `src/iag/stellaris/execution/native_play.py` | `ba8a4a9a1094e4af5716bb0729edf95524faac6d4792080b7fe72fdc2ef8f6df` |
