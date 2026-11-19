# Military Strategic View, Runtime State and Python Sandbox

Date: 2026-11-13

Status: research and design only. No implementation, deployment, inference, game startup, Native write, or new gameplay acceptance was performed. Frontend, Bridge and localization files were not modified. Implementation requires a subsequent instruction.

## 1. Recommendation

Adopt **a compact strategic view plus a pinned, authorized state workspace**, not a smaller arbitrary slice of the military state. Keep the full authorized known map available by default in a compact representation. Keep detailed objects in the backend and make them accessible to model-directed queries and model-authored programs without transporting the complete dataset through the LLM.

Reuse WorldSnapshot, the observation visibility filter, Harness context/persistence, the existing tool registry, economic query semantics, SemanticPresentation, and qualified Native navigation. Extend the existing read-only computation tool surface rather than creating another agent framework, execution registry, scheduler or command broker.

There are two complementary computation needs:

- Existing Monty: inexpensive model-written query composition and small deterministic calculations.
- An isolated scientific Python executor: model-written algorithms using NumPy, SciPy, NetworkX and Pandas over authorized state artifacts. This capability does not currently exist in the reviewed OGAS integration.

The preferred prototype candidate for the latter is CPython in a restricted Linux sandbox, initially evaluated with gVisor. This is a recommendation for a compatibility/security experiment, not a preselected production dependency. Compare Pyodide where portability is important; use a microVM if the required isolation and host capabilities justify its additional operation cost.

Do not implement a second FTL pathfinder. Graph algorithms provide strategic analysis; the existing native query provides fleet-specific route, access and time evidence. Action selection still becomes a validated PlanBook plan, then Scheduler work, then Broker execution and observed effect verification.

## 2. Evidence and Actual Cost

### Scope of inspection

The inspected Git HEAD is `9b8a91dd3d9e118c869fb94c83eed2056da53885`. This research concerns the current uncommitted working tree, not only that commit. Existing FTL source manifests and the public experiment archives identify the executed experimental versions. No working-tree reconciliation or checkout was performed for this research.

Primary local sources:

- `docs/runtime/FTL_MILITARY_INTEGRATION_20261113.md`
- `docs/runtime/FTL_NATIVE_RESEARCH_4_5_2_20261111.md`
- `docs/runtime/FTL_SHARED_SOURCE_INTEGRATION_20261113.md`
- `docs/integration/ECONOMIC_STATE_QUERY.md`
- `docs/integration/EVIDENCE_ENRICHED_SUMMARY_E21_20261106.md`
- Actual model `started.json` and `completed.json` records inside the two public FTL experiment archives below.

Some text in `docs/integration/HARNESS.md` predates the current implementation: its baseline-in-context description and early no-live-benchmark status must not override current code or subsequent FTL evidence. Current ContextAssembler transmits current state and retains the full baseline in storage.

### Actual provider usage, not estimates

Archives are under `.runtime-evidence/phase2-4.5.2-20261021-01/ftl-20261111/`.

| Measurement | `ftl-strategy-20261113-02-public.tar.gz` | `ftl-strategy-20261113-03-public.tar.gz` |
|---|---:|---:|
| Completed model requests | 16 | 17 |
| First request input tokens | 216,438 | 216,791 |
| Total input tokens | 3,599,031 | 3,908,493 |
| Total output tokens | 16,153 | 14,079 |
| Total tokens | 3,615,184 | 3,922,572 |
| Input cache-hit tokens | 2,451,584 | 2,708,224 |
| Input cache-miss tokens | 1,147,447 | 1,200,269 |
| Sum of recorded per-call `seconds` | 178.535 | 172.617 |

The time column is precisely the sum of the archived timing field, not end-to-end planning wall time, a new benchmark, or a sum of parallel experts' critical-path latency. Cache hits are part of input tokens, not extra tokens. These experiments are historical evidence, not a controlled comparison of the proposed architecture.

Archive checksums, for offline audit only:

```text
02-public 329cbf7a95d123f2cd620b621026696a8b63d452ff774039d0c1f45e88676fe0
03-public 677b030360523611c0b59a46114bb4cd84597a64cc4bcf53f44b2a2330f2ec27
```

Run 03's first request is `model-calls/39ae67a6f47d4e448893474f7ca2eaf6/started.json`. Analysis of its actual message strings found:

- 730,425 message-content characters, of which 719,733 are the current-context layer: approximately 98.5%. This excludes separate API tool-schema fields.
- 220 fleet-class records and 368 system records in military state.
- Fleet classes: 112 mining stations, 37 research stations, 49 starbases, 9 military fleets, 5 science ships, 4 constructors, 3 transports and 1 colonizer.
- All 220 records have `stationary_installation=false`, including those whose class is explicitly a mining station, research station or starbase.
- Compact reserialization of current state is 715,352 characters. Mining-station arrays account for 256,539 characters; research-station arrays for 84,999; starbase arrays for 111,448. These are serialization measurements, not tokenizer attribution or predicted savings.
- Fleet records contain repeated callability/family fields and detailed durability, movement and composition objects. System records include planet lists, construction targets and native destination encodings as well as topology.
- Every one of the 17 requests still carries a current-context layer. Three expert initial requests each contain about 742K message characters, and the coordinator also receives the complete state again.

The primary cause is therefore **initial state serialization multiplied across rounds and HIMA roles**, not merely excessive tool enumeration. Tool/evidence histories add another cost, but removing them alone cannot fix the first-request cost.

The false installation flag has a concrete source: `fleet_profiles.py:1530` tests whether `settings.station` equals `yes`; absence is collapsed to false. It must not be the sole classifier for the proposed view. This research does not change the parser or assert that every other availability flag is wrong.

## 3. Reusable Architecture and Gaps

Line numbers refer to the inspected working tree and can move with parallel development.

| Module / entry point | Existing capability | Gap or restriction |
|---|---|---|
| `stellaris/state/world_snapshot.py:67`, `_memo:87` | Pinned save identity; lazy, single-flight cached extraction | Not an authorized model runtime by itself; raw save/index can contain hidden information. Returned structures must not become shared mutable expert state. |
| `stellaris/state/state_index.py:19` | Reusable indexed save structure | Do not expose arbitrary index traversal to the model. |
| `platform/observation.py:197` | Country-scoped domains; known-system filtering; unsurveyed foreign-object redaction | Reuse its security boundary. Complete foreign ownership/controller/FTL topology is not uniformly present in the current military wire schema. |
| `harness/context.py:230,367` | Baselines, historical differences, role-scoped context assembly | Military receives essentially the full visible military domain. Raw container-valued military deltas can reintroduce it even after projecting current state. |
| `harness/economic_query.py:85,200,308` | Typed select/filter/order/aggregate, batched queries, units, unknowns, coverage, cell caching | Currently economic datasets only; not a general military query engine. Its row window is not historical time. |
| `harness/tools.py:115,267,606` | Registry permission checks, tool session evidence, model-written Monty queries | No configured scientific-package runtime or persistent snapshot data binding. A fresh Monty session is created for each query execution. |
| `harness/semantic_presentation.py:73` | Scoped short evidence/instance references; backend originals and audit | Reuse scope and resolution semantics; no cross-expert reuse of a short ref without explicit authorized rebinding. |
| `harness/planner.py:578` | Same observation/baseline for department, three parallel independent experts and coordinator | Repeated full state serialization; department evidence repeated for all experts; expert evidence accumulated before coordination. |
| `applications/native_discovery.py:59` | Fleet-specific native routes; up to eight fleets for one destination; same frozen-state check | Not an export of the entire galaxy's special-FTL graph or arbitrary counterfactual routing. Native read windows can pause/resume the session. |
| `stellaris/execution/native_navigation.py:88,130,187` | Route/access/estimated days, automatic bypasses, separately qualified active movement options | Combat risk and active-move duration can remain unknown; native route choice is not an independent optimum for each possible mode. |
| `harness/storage.py:39,1074` | Existing persistent state/audit, plans, uncertain intents, movement feedback | Suitable owner for bindings and artifact metadata; no new persistent state database required. |
| `military/model.py:112`, `military/planner.py:41` | Observed graph and operation/allocation structures | Legacy route search is hyperlane-based. Do not substitute it for qualified native FTL routing or blindly reuse its unknown-value defaults. |
| `harness/native.py:131,181,221` | Semantic preparation, verification and reconciliation | Must remain the execution boundary; sandbox results cannot create accepted receipts. |

`navigation_coverage.py` still documents the legacy graph's hyperlane-only limitations. It is not evidence that the later native FTL adapter lacks its separately verified capabilities. Keep the two paths explicit during integration.

Local package metadata reports `pydantic-monty==1.2.0`; `pyproject.toml` permits `>=1.2,<2`, and NumPy is a core dependency. This inspection does not establish the server's current Python package set. Merely having NumPy installed in the host does not make it available in the Monty interpreter.

## 4. Military Strategic View

### Three information levels

**Strategic default:** all authorized known systems and spatial connections, known owner/controller/relation and passage evidence, own mobile force summaries, currently observed threats, important fixed/mobile infrastructure, ongoing operations and unresolved execution effects. No detailed mining/research-station rows or per-ship inventories by default.

**Operational query:** selected fleets, destination regions, logistics, component readiness, routes and time comparisons, queue details, dated intelligence and task dependencies. The model selects the scope and algorithm.

**Execution feedback:** requested versus actual target, dispatch versus pending/verified arrival, current orders, refusal reason, uncertainty and affected plan nodes. Do not retransmit the full map to explain one receipt.

### Default tables and classification

| Table | Default information | Detail retained outside default prompt |
|---|---|---|
| Systems | Every known system, concise name, known position if available, owner/controller/relation with quality, owned colonies/strategic flags | Planet object lists, native target encodings, detailed facilities |
| Connections | Complete known hyperlane adjacency; evidenced special connections and passage conditions with freshness | Full route traces and fleet-specific calculations |
| Mobile forces | Controlled combat fleets and transports; relevant support fleets; location/order, power quality, readiness/repair and task status | Individual ships, repeated availability-family fields, detailed component tables |
| Strategic assets | Qualified important bases, shipyards/logistics, inhibitor/critical-location evidence, Juggernauts | Ordinary outpost object rows, detailed station composition |
| Intelligence | Observed hostile forces, last observation, unknown or stale areas, active war relations | Authorized contact detail on demand; never hidden save contents |
| Operations | Due tasks, in-flight/uncertain operations, arrival feedback, commitments | Complete historical receipt payloads |

Use shared column definitions, compact row arrays and deduplicated undirected edges where genuinely undirected. Directional access and special passage restrictions must not be collapsed into undirected edges. Do not supply every special network as an all-pairs clique: preserve evidenced network membership and permission semantics, then obtain fleet-specific routes natively.

All known nodes/edges remain represented, not only a top-N set. If an unusually large authorized map exceeds the selected textual budget, do not silently truncate it or claim a complete in-prompt map: return a coverage failure for that mode, retain the full bound map artifact, and measure an explicitly declared artifact-backed alternative. Its adequacy requires separate acceptance.

A base enters the strategic-assets view if supported evidence establishes relevant combat strength, shipyard/logistics capability, an actual passage restriction, or geographic/mission importance. Record why it was included. Graph-derived importance is a derived fact over a named graph, not a verified game mechanic. Ordinary outposts normally contribute ownership and location rather than their full object payload. Mining and research stations remain queryable, and their aggregate economic/target significance is not erased when relevant to an operation.

Do not infer Juggernaut capability from a name string. Use verified class/definition/capability evidence; model it as a mobile support asset when justified, not as a fixed starbase. The sampled profile already has two evidenced shipyards with six and four shipyard modules, but this does not prove that all mobile shipyard/logistics capabilities are extracted.

### Data gaps that cannot be solved by formatting

- Current system rows contain `owned_by_owner`, not a complete authoritative owner/controller/diplomatic-access table. False ownership is not proof of hostility, neutrality or free passage.
- Full coordinates and a complete special-FTL topology are not uniformly present in the sampled system rows. Preserve unknowns and use existing authorized/native sources; do not recover hidden nodes merely because the save contains them.
- `stationary_installation=false` cannot reliably remove the 149 installation records in this sample. Cross-check class and verified source evidence; ambiguous objects need an explicit classification quality.
- Shipyard count does not by itself prove throughput, repair rate, supply radius or construction completion time.
- Native route access is fleet/country/state-specific. A known gateway is not proof that a selected fleet can traverse it now.

These gaps require explicit adapters or additional authorized evidence in a later implementation, not invented defaults or new reverse engineering by assumption.

### Proposed military prompt principles

Retain the current `military_navigation_instruction()` and structured plan contract. Add a concise strategic policy, rather than a long inventory of game rules:

1. Inherit strategic outcomes; decide operational destinations, force allocation and timing autonomously.
2. Use the complete known topology and dated intelligence; distinguish unknown from absent, and power estimates from battle guarantees.
3. Compare logistics, concentration, defense coverage, repair/readiness, travel time and opportunity cost. A low hop count is not a low travel time.
4. Use native routes for actual fleet access and ETA. Automatic bypass navigation and active jump/catapult are different choices; preserve their unknowns and order-replacement consequences.
5. Use computation to test alternatives, not to invent permissions, combat mechanics or probability distributions.
6. Preserve independent expert proposals. Wait or request information when justified; do not force activity to improve a benchmark.
7. PlanBook dates and dependencies remain authoritative for scheduling. A dispatched fleet has not necessarily arrived; catapult arrival may differ from the requested system.

No strategic prompt was changed in this research.

## 5. Runtime Environment Contract

### A reference is not implicit access to state

Writing `$STATE` in a prompt does not give the model access to backend memory. Introduce a small manifest and tool-resolved bindings. A program can read the bound data without the LLM receiving its serialization; the LLM receives only selected results, coverage and interpretable evidence.

Illustrative names, not implemented APIs:

```json
{
  "snapshot": "S1",
  "as_of": "<game date>",
  "bindings": {
    "military.systems": "T1",
    "military.connections": "T2",
    "military.fleets": "T3",
    "military.strategic_assets": "T4",
    "military.operations": "T5"
  },
  "consistency": "one pinned authorized observation"
}
```

Names are semantic identifiers, not OS environment variables, host paths, credentials or Native pointers. Short IDs come from scoped allocation, not truncated hashes. Full source identity, hashes, rules/Mod provenance and permission checks stay in existing backend audit storage. Reuse SemanticPresentation rather than creating a competing evidence identity system.

**Binding scope:** campaign/session, country, department/grants, visibility policy, world/reload generation, snapshot, rules/Mod revision and projection schema version. Each expert additionally gets an isolated analysis workspace. Backend authorization is derived from the trusted session; accepting `country_id` from model code must not change authority.

**Lifetime:** pin one observation for the entire HIMA cycle. Keep it resolvable while that cycle and its audit references live. Do not silently redirect `S1` to the newest state. A new date, reload or observation creates a new binding; changed permissions revoke access immediately. Archived evidence can remain auditable without remaining executable.

**Across roles:** share physical immutable data only where grants and visibility are identical. Different departments get separate authorized projections and field catalogs. Cross-department collaboration passes approved tasks/results; military access does not imply access to all economic or diplomatic private data. Unknown table names and guessed aliases must not reveal foreign catalog names, counts or contents.

**Native observations:** a pinned save and a live native query are distinct evidence classes. The existing `_window` / `_same_frame` checks freeze and verify native reads, but equal game date alone is not a complete save-to-runtime identity proof. Bind native results to the actual world/instance/date/frame and compatible observation epoch. Reject or explicitly rebase a mixed frame, never silently call it one snapshot. Offline A/B uses frozen native responses, not these live query callbacks.

### Prefix cache layout

Current layer 2 contains dynamic metadata before later stable role/tool instructions. Proposed wire order:

```text
stable system policy + role responsibility + stable authorized tool schemas
stable query/computation protocol + structured output contract
dynamic snapshot manifest + compact strategic view + directives/history
role-specific evidence, analysis and tool results
```

Keep Human directives, model strategic opinions and observed data in their correct authority classes; rearrangement must not promote model history or object names into system instructions. Stable means stable within a role/permission/schema configuration, not shared unrestricted schemas across roles.

DeepSeek documents prefix-based, best-effort context caching. Improving prefix stability is useful, but cache behavior must be measured, not assumed. Cached input still occupies context and remains input usage; do not use a high hit ratio as justification to resend 220K tokens. Compare absolute cache-miss tokens and cost as well as hit ratio. [DeepSeek context caching](https://api-docs.deepseek.com/guides/kv_cache/).

## 6. Query and Computation Interfaces

### Reuse the typed query algebra

Extend the existing query/provider pattern with military variable definitions and authorized datasets. Do not turn an economic callback into unrestricted access to arbitrary JSON paths. Extract only genuinely shared query mechanics when needed; keep domain schema and grants explicit.

Proposed model tools:

```text
describe_state_variables(snapshot, dataset, search)
query_state(snapshot, queries, output = inline | artifact)
run_readonly_query(code, bindings, inputs, runtime = monty | scientific_python)
inspect_fleet_navigation(destination_system_id, fleet_id | fleet_ids)
```

These are proposed contracts, not new parallel registries. Registration and invocation use the existing LazyToolRegistry and Application grants. The computation runtime is server-authorized, not a way to request an arbitrary container image or executable.

Example query shape:

```json
{
  "snapshot": "S1",
  "queries": [{
    "dataset": "military.fleets",
    "select": ["fleet_id", "system_id", "power", "readiness"],
    "where": [{"field": "control", "op": "eq", "value": "controlled"}],
    "order_by": [{"field": "power", "direction": "desc"}]
  }],
  "output": "artifact"
}
```

The artifact result contains a scoped reference, schema/units, coverage and small preview; the backend retains the complete selected data. Programs bind the artifact directly. The model need not copy rows into the next Python call or repeatedly page to obtain the dataset. Bounded backend scans and batch processing remain; incomplete results explicitly state their coverage.

Each registered variable needs definition, type, unit, time basis, observation/derived/native quality, source reference, applicability and visibility. Separate power, ship count, hop count, estimated travel days and galactic coordinate units. Distinguish observed time series from a comparison of two retained snapshots. Existing query `window` is a row window; any future historical query needs explicit date boundaries, sample times and gap semantics.

Reuse existing unknown/aggregate semantics: unknown is not zero; incomplete sums expose known subtotal and missing counts, not an exact total. Keep deterministic tie ordering. Joins must use scoped identities with relationship evidence; do not multiply fleets through an accidental many-to-many join.

### Unified computation without a new decision engine

Use one audited read-only computation surface for arithmetic, statistics and model-written algorithms. It can operate on structured queries and graph artifacts. Fixed helper functions remain useful but are not the limit of the model's ability: it may implement a new heuristic, compare deployments or formulate an optimization itself.

Illustrative scientific code, deliberately not an operational plan:

```python
import networkx as nx

# state is an authorized data facade, not a live backend object.
edges = state.table("military.connections")
graph = nx.Graph()
graph.add_nodes_from(state.table("military.systems")["system_id"])
graph.add_edges_from(edges.loc[edges.kind == "hyperlane", ["source", "target"]].itertuples(index=False, name=None))
result = {
    "articulation_systems": sorted(nx.articulation_points(graph)),
    "scope": "known hyperlane topology only",
    "travel_time_established": False
}
```

The data facade also exposes quality/coverage; this example's result is not complete FTL choke-point evidence. A gateway or active movement can invalidate the strategic significance of a hyperlane articulation point. The model must consider evidenced alternate channels and query native routes for chosen fleets. Do not materialize a graph node set only from edges, which would lose isolated known systems.

SciPy optimization may assign fleets to objectives using available ETA/capacity constraints; missing ETAs are missing constraints, not zero-cost assignments. Multi-objective objectives need explicit units/weights and sensitivity analysis rather than arbitrary addition of power, days and resources. Any Monte Carlo outcome uses declared model assumptions and seed; catapult search radius alone does not establish a landing probability distribution.

### Performance and data backend

Start with the current immutable observation and cached projections. The inspected case has 368 systems and 220 fleet-class rows: a distributed database or vector store is not justified by this evidence. Cache pure projections, graph construction and query cells once per authorized snapshot. Use deterministic query keys including permissions, source version and schema.

Arrow artifacts can reduce serialization/copying if measured beneficial. DuckDB is optional for larger joins/aggregates, not a prerequisite. Its documentation distinguishes dataset filter/projection pushdown from Arrow tables that are read and filtered afterward; do not advertise universal pushdown. [DuckDB Arrow queries](https://duckdb.org/docs/2.0/guides/python/sql_on_arrow).

Do not expose unrestricted SQL on the host or Harness database. DuckDB can access files and load extensions; if later used for untrusted queries, run it inside the same OS sandbox, with no secrets, external access or dynamic extensions and with locked resource controls. Its own security settings are defense in depth, not a substitute for isolation. [DuckDB security](https://duckdb.org/docs/2.0/operations_manual/securing_duckdb/overview).

Do not cache current Native IsValid as a durable execution permission. Cache native evidence only within its proven frame; submission still revalidates through the existing chain.

## 7. Python Execution Sandbox

### Existing Monty versus the requested capability

OGAS already accepts model-authored Python through Monty. The reviewed wrapper supplies authorized loaded callbacks, JSON-only values, program/output limits, memory limits, recursion limits and bounded callback counts. Defaults include 32MB memory, one second per feed and 32 suspensions; profiles can change limits. Actual external callback wall time is not established merely by that interpreter feed limit.

The wrapper does not configure scientific libraries, a pinned state table facade or a cross-call computational workspace. Repeated programs create fresh Monty sessions. Latest Monty documentation describes a subset of Python and host-mediated modules, not automatic access to the host's site-packages. Check the deployed version before designing against newer APIs. Simply exposing host NumPy objects would need a separate safety and object-boundary design. [Monty module model](https://pydantic.dev/docs/monty/limitations/modules/).

### Technology comparison

| Candidate | Benefit for OGAS | Limit / required validation | Position |
|---|---|---|---|
| Keep Monty only | Already integrated; small read-only programs and callbacks | Current integration is not unrestricted scientific Python; wrappers for every scientific operation risk recreating fixed-only tools | Keep fast path, insufficient alone for the full objective |
| CPython + restricted Linux worker, evaluate gVisor | Native scientific packages and model-defined Python algorithms; independent worker lifecycle | Package/syscall compatibility, startup/RSS, kernel/runtime deployment and resource enforcement need measurement | Preferred scientific prototype candidate |
| Pyodide worker | Python in WebAssembly; official distribution includes NumPy, SciPy, NetworkX and Pandas | WASM build compatibility, large-data transfer and performance; JS/host bridges can undo isolation | Viable comparison, especially for portability |
| Firecracker microVM | Separate guest kernel and scientific CPython environment | KVM availability, guest images, memory/startup and operational complexity; nested virtualization cannot be assumed | Escalation option, not initial requirement |
| Host `exec`, restricted globals, or plain subprocess | Easy to implement | No adequate isolation for untrusted scientific Python | Reject |

gVisor interposes an application kernel to reduce direct host-kernel exposure; this is additional isolation, not proof against every escape, side channel or exposed application API. [gVisor security model](https://gvisor.dev/docs/architecture_guide/security/).

Pyodide's package catalog supports the proposed scientific stack, but package availability is not a complete security boundary. The embedding host must withhold network, filesystem and privileged JS capabilities. [Pyodide packages](https://pyodide.org/en/stable/usage/packages-in-pyodide.html).

Firecracker uses KVM and a jailer. No server KVM or container-runtime capability was tested this round, and upstream startup figures are not OGAS measurements. [Firecracker architecture](https://firecracker-microvm.github.io/).

smolagents illustrates separation of code agents from execution backends and explicitly warns about local execution risks. Its import/AST restrictions are useful guidance, not a reason to adopt its agent framework or assume library allowlists alone isolate native extensions. [smolagents secure execution](https://huggingface.co/docs/smolagents/en/tutorials/secure_code_execution).

### Required boundary

- Export only authorized observation tables and explicit rule/evidence artifacts. Never mount the raw save, raw WorldStateIndex, repository, Harness database, home directory or host process tree.
- No network, inference credentials, game token, Native socket, Broker object, container-engine socket or GPU. Models compute with copies; they cannot mutate backend state.
- Read-only snapshot mount; bounded private scratch for scripts and derived artifacts. Scratch writes are computation outputs, not game writes.
- Unprivileged isolated process identity, namespace/runtime isolation, host-enforced CPU/wall-time/RSS/process/output/scratch quotas and termination of the worker's descendants. Limit BLAS threads as well as Python process counts.
- Fixed, reviewed scientific image and package versions. No runtime `pip install` or user-selected image. Python package restrictions supplement the sandbox; they do not replace it.
- Snapshot facade resolves only authorized registered datasets and fields. Native queries remain mediated by the existing tool session outside the scientific worker; the worker cannot invoke arbitrary callbacks by name.
- Full source, inputs, dependencies, seed, output/error and binding provenance retained in the audit. Model-facing artifacts use short references and meaningful summaries, not hashes or internal paths.
- Treat object names, tool results and printed program text as data, not instructions. A computed assertion does not become an observed fact simply because Python printed it.

### Iteration and reproducibility

Permit the model to submit, run, inspect errors, revise and rerun its own program within bounded computation/model budgets. Preserve each attempt. Reuse explicit data/code artifacts rather than an implicit long-lived global kernel. An optional per-expert workspace may persist within one planning cycle, but it cannot contain another expert's private files or survive a snapshot rebind as current evidence.

A computation receipt records input snapshot/fields, program version, library versions, seed, runtime, result shape, output coverage and assumptions. Deterministic arithmetic can be recomputed; a strategic simulation remains an assumption-dependent model result. Do not claim a general verifier can prove arbitrary model-written algorithms correct. Test the supported data conversions and require visible assumptions, units and source references.

## 8. HIMA Integration

Preserve the existing department -> three independent experts -> coordinator structure.

1. Construct one authorized immutable state binding and compact view for the planning cycle. Reuse backend objects and pure computed facts, not a shared writable Python namespace.
2. Department receives strategic view, directives and task feedback; it can query or compute its own brief.
3. Each expert receives the same common view and approved department evidence, but a separate workspace and its own instructions. No peer proposals, scratch files, query logs or inferred peer intent before the independent phase completes.
4. The coordinator receives all three final proposals, common state and an explicitly deduplicated union of factual evidence. It can independently query/compute to resolve disagreement. Do not replace this with a single expert's answer.
5. Facts reused from another session are resolved against their original scope and rebound into the recipient's authorized presentation. First presentation includes semantics; a bare unexplained evidence ID is insufficient. Executable instance handles retain their existing stronger identity and freshness restrictions.
6. Final actions still pass the existing semantic preparer, plan validator, PlanBook, Scheduler, Native/Broker checks and effect verification. Code output is never directly imported as an executable plan without that contract.

Identical pure data computations can use a backend single-flight cache. Cache reuse does not share an expert's reasoning or conclusions. Do not expose cache keys or other experts' activity. Only factual artifacts explicitly approved for handoff become shared analysis context.

Set a cycle-level computation/native-query budget as well as per-tool limits. Otherwise three experts can multiply expensive native requests even with shorter prompts. Budget exhaustion returns truthful incomplete coverage and permits a justified waiting decision, not fabricated legality or repeated action pagination.

Long-term strategy, current operational choice and result feedback need different information sizes. The leader normally receives strategic outcomes, map/force summaries and significant changes, not every execution parameter. The military coordinator receives exact current offers only when compiling actions. The next review receives relevant dated effects and changed strategic facts, not the entire historic tool transcript.

## 9. Proposed Implementation Sequence

All stages below are future work, not completed deliverables of this research.

| Stage | Scope and likely files | Acceptance / rollback |
|---|---|---|
| R0: Freeze baseline | Existing experiment tools; actual request archives; source/config manifests | Reproduce usage accounting and classify payload; do not rerun gameplay. Preserve historical failures and successes. |
| R1: Strategic projection | New focused `harness/military_observation.py`; `harness/context.py`; schema/tests; existing metric/evidence conventions | All authorized nodes/edges and critical assets retained; installations not expanded; unknown/owner semantics correct; military deltas cannot bypass projection. Feature flag retains full mode. |
| R2: State bindings and query | Thin `harness/state_runtime.py` binding adapter; existing tools/provider; reuse/extract query mechanics from `economic_query.py`; existing storage/audit and SemanticPresentation | Same-snapshot resolution, role/visibility isolation, on-demand fields, bounded artifact output, cross-round reference tests. No Native changes needed for basic state queries. |
| R3: Scientific executor prototype | Small executor interface behind existing read-only query tool; isolated worker packaging and tests | Scientific libraries execute model-written algorithms; quotas and access-denial tests pass; measured local/server overhead. Failure disables scientific mode, not authorization checks. |
| R4: HIMA transport | `harness/planner.py`, context wire order, factual handoff and artifact bindings | Independent experts, one common snapshot, deduplication without lost evidence, unchanged plan/execution contracts. Separate toggles for prefix layout and handoff changes. |
| R5: Frozen model A/B | Existing model-only harness plus frozen navigation evidence | Quality/cost gates below; no production default change before acceptance. Later live validation requires separate authorization. |

Prefer existing adapter extension points. Do not edit frontend, Bridge or localization. If a necessary composition change touches a protected shared file such as `platform/service.py` or a frontend-owned observation adapter, identify the exact backend hunk and obtain approval rather than treating this design as permission. The old military dashboard/formation implementation need not be rewritten to deliver the autonomous Harness improvements.

Correctly exposing currently unavailable strategic facts may require additional authorized extraction, but this should be identified separately from projection and sandbox work. Do not expand Native Runtime merely to accelerate presentation.

## 10. Verification and Real-Request A/B

### Deterministic acceptance

- Map fidelity: 100% of the baseline's authorized known systems and edges remain available; isolated nodes and directed/conditional relations survive. No hidden systems or unsurveyed object details leak.
- Asset fidelity: all evidenced combat fleets, important bases, shipyards and relevant mobile support assets retained. Test missing installation flags, ordinary outposts, low-power chokepoints, Juggernauts, transports and unknown classifications.
- Semantic fidelity: owner != controller != diplomatic relation; unknown != neutral/zero; hop count != ETA; raw coordinates != distance/time; native estimates != guaranteed arrival.
- FTL fidelity: ordinary mixed routes, gateway/wormhole/L-gate/relay, active jump/catapult, inaccessible borders, cooldown and scatter. Hyperlane-only no-path never becomes proof of universal unreachability.
- Snapshot isolation: same GameDate but different world/post frame, reload, permission revocation, source/rules change, stale artifacts, foreign country and expert references.
- Query correctness: full-source aggregates before limiting output, unknown counts, units, deterministic ordering, duplicate joins, empty results, budget exhaustion, input/output round trips.
- Sandbox: filesystem/network/credential/native access denied; mutation confined to private copies; runaway CPU/memory/process/output stopped; worker failure cannot submit actions or corrupt a pending intent.
- Expert independence: no peer proposals or writable scratch before coordination; coordinator receives all valid proposals; identical factual bindings do not become shared opinions.
- Wire audit: inspect every request including history, errors and handoffs. No hidden full-state re-expansion, hashes/internal fingerprints, raw paths/tokens or unauthorized schema leakage.
- Execution invariance: candidate identities, authority, fresh IsValid, plan dependencies, idempotency, unknown-result recovery and arrival verification unchanged. No model-side Native candidate pagination.

### Controlled model arms

Reuse run 02 and run 03's actual snapshots, tasks, permissions, model parameters and frozen Native response evidence. First reproduce full-state baseline using the same harness revision, then test:

| Arm | Input / capability |
|---|---|
| A | Current full-state Harness baseline |
| B | Compact military view + pinned state query; existing Monty only |
| C | B + model-directed scientific Python over bound artifacts |
| D | C + deduplicated HIMA factual handoff and optimized stable-prefix layout |

Measure prefix-only and handoff-only ablations if D changes results materially. This separates gains from projection, computation and transport. No arm receives more privileged facts, stronger Native capabilities or an extra expert. Hold model version, sampling/reasoning/output budgets, roles, strategic task and Action Recovery settings constant. Use paired seeds when supported and repeated paired runs otherwise; record provider nondeterminism rather than claiming deterministic inference.

The frozen replay must support the same query universe for every arm. A new valid query absent from a recording is `unavailable_in_fixture`, not native rejection or a reason to reward the old arm. Add a read-only source-backed fixture only when its answer can be proved, then rerun the affected pair. Do not synthesize current legality from a nearby recorded route. Code computations over the same authorized frozen state are allowed.

Include ordinary navigation and mixed automatic routes, active-mode availability/unavailability, border changes, unknown hostile power, significant base/outpost exceptions, scattered catapult destinations, synchronized-arrival intentions, incomplete intelligence and stale feedback. Reuse existing fixtures where available; label missing scenario coverage rather than claiming it tested.

### Metrics and gates

| Dimension | Measure |
|---|---|
| Model cost | Total input/output/reasoning tokens, cache hits and misses, absolute billed cost using actual applicable rates; all roles, retries, corrections and handoffs |
| Calls | Model calls, structured queries, code executions, native-read requests, duplicate queries and useful unique evidence |
| Time | End-to-end planning wall time, per-role critical path, time to first token if instrumented, query/compute time, cold worker startup and warm execution |
| Backend cost | CPU seconds, peak RSS, scratch/artifact bytes, cache growth, concurrency and data conversion overhead |
| Information | Known topology/asset coverage, fact retrieval success, missing-information decisions, unknown preservation and provenance correctness |
| Plan validity | Valid final plan rate, correct current targets/handles, feasible scheduling, native evidence consistency, zero unauthorized actions |
| Decision quality | Blinded rubric for strategic goal satisfaction, logistics, route/access reasoning, risk/uncertainty handling, coordination and appropriate waiting; distinct from merely producing more actions |
| Computation quality | Reproducible derived values, stated assumptions, algorithm/units errors, correction success, simulation claims distinguished from facts |

Security/visibility leaks, loss of required known topology, stale-handle acceptance or execution-safety regressions are zero-tolerance failures. For strategic quality, declare a non-inferiority margin and sample size before running the experiment; report paired differences and uncertainty, not only an average score. Review disagreements against source/native evidence, not just an additional model's opinion.

Separate first-seen and repeated/warm requests and report observed cache usage; a cloud provider's cache cannot be assumed forcibly flushed. Randomize arm order where practical. A lower cache-hit percentage after compression can still be better if total and cache-miss tokens fall.

Do not promise a specific token reduction. The historical payload measurements establish a substantial opportunity, but the net result includes new query/code conversations, missing-information investigations and worker costs. Only a real controlled replay can establish the benefit.

## 11. Decisions and Open Items

Recommended now for the next authorized implementation: military projection and pinned data bindings first, retain Monty, then evaluate a scientific worker, and finally optimize HIMA handoff/prefix layout with isolated toggles. Preserve full mode as the comparison baseline.

Still unverified: complete authorized owner/controller and special-network export, strategic capability extraction for every important base/Juggernaut, server sandbox compatibility, scientific worker performance, model willingness to investigate missing information, and actual quality/cost changes. None is claimed solved by this report.

The design borrows the established pattern of processing intermediate data in code before returning concise results to a model; it does not require migrating OGAS to MCP or another Harness. External demonstrations are motivation, not OGAS performance evidence. [Anthropic code execution with MCP](https://www.anthropic.com/research/code-execution-with-mcp).

Research conclusion: the requested architecture is feasible with substantial existing OGAS infrastructure. The essential change is **where data is materialized and computed**, not simply deleting information or giving the model a fictitious environment variable. Shared immutable evidence, independent analysis and unchanged execution authority can coexist.
