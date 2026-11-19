# Responsibility Capability Catalog: Stage One

## Scope

Implemented on 2026-11-04 in the existing dirty local worktree. No deployment,
game launch, model reconfiguration, native operation, or history rewrite is part
of this change. Existing unrelated modifications are retained.

This stage changes tool visibility and initial model-request assembly only.
Candidate pagination, search budgets, Native Validation, PlanBook, Scheduler,
Broker, persistent idempotency and unknown-outcome recovery are unchanged.

## Implementation

- LazyToolRegistry remains the sole catalog. A role-scoped projection supplies
  the static directory; NativeHarnessAdapter still obtains capabilities from
  the Application-authorized NativePlay service and Broker.
- ModelToolSession preloads authorized native capability and instance queries.
  RoleModelInvoker includes the directory in the initial request. Models can
  immediately query instances without search/load/catalog round trips.
- Actions remain proposal-only metadata. Their schemas never become callable
  write functions. Instance discovery remains dynamic and submission revalidates.
- Economy sees economy/research; Military sees military; Diplomacy sees diplomacy.
  Authorized experts inherit the requesting department's scope; the original
  department finalizes the plan itself. Coordinator was removed in the 2026-11-14
  cleanup (see [Frontend/Backend Handoff](FRONTEND_BACKEND_HANDOFF.md)). Supreme receives
  macro departmental responsibilities and no operational catalog or schemas.
- General/empty domains no longer grant visibility to every role. Unclassified
  Applications, broad observe_empire and general rule gateways are hidden until
  their responsibility is explicitly established. This is intentional fail-closed
  behavior, not a claim that the underlying capability has been removed.
  Existing trusted Application bindings already support explicit domain values;
  no per-Command duplicate allowlist or heuristic name classification was added.
- Both direct and Monty callbacks resolve role scope before invoking a Provider.
  Native action enums are checked before invoking instance discovery. Unknown
  and out-of-scope names produce the same generic error, without catalog hints.
- Current observations and deltas do not inject other departments' domain state
  into departmental context. Embedded native_availability/callable_capabilities
  metadata is removed from presented observations, including leader observations.
  Persistent source observations remain intact. This is not arbitrary natural-
  language censorship: existing Human instructions/model-authored prose are not
  rewritten or asserted to be free of previously supplied terminology.
- Non-native Platform write descriptors now require the existing explicit
  autonomous-domain grant before appearing in the model-facing catalog.

The catalog is stable within a turn. Existing catalog invalidation refreshes the
next turn after authority/capability changes. Callback resolution checks the
current registry; NativePlay and Broker retain execution-time authority checks.
No cached catalog is an execution permission or proof of present legality.

## Regression Coverage

New test_responsibility_catalog.py exercises three departments, general gateways,
guessed names, direct calls, Monty resolution, action-enum rejection, Supreme,
grant invalidation, final model wire, observation and delta
projection. Catalog/preload construction is asserted not to call native queries
or execute actions. Existing synthetic Platform tests exercise the real
PlanBook/Scheduler/Broker composition, fresh validation, cross-day execution,
restart reconciliation and offer deduplication with explicit department bindings.

Legacy tests that expected general to be visible to every department were updated
to the new requirement. Mock tool sessions now implement the directory interface.
The broader Platform run also encountered two Bridge tests outside this scope:
Galaxy Meeting unavailable (503 instead of 200), and real save discovery returning
263 rather than the fixture's expected 1. They are recorded, not fixed or counted
as passes. The focused run excludes test_bridge.py explicitly.

Focused result: 196 tests and 22 subtests passed. Scoped Ruff and git diff
whitespace checks passed. No native or model-based acceptance is implied.

## Initial Cost Assessment

Offline measurement used the retained manual-0002-catalog.json in
manual-review-evidence-20261104.tar.gz. That capture contains 32 search-capped
entries; it is NOT the complete current production catalog and must not be used
to report current capability coverage. No native or model call was made.

For the captured Economy subset (3 actions, 2 preloaded queries), compact JSON
directory size was 1,530 bytes and callable schemas 2,458 bytes; the previous
core-only schemas were 1,205 bytes. Across 200 local assemblies, mean was
0.0106 ms and P95 0.0122 ms. These are Python assembly timings, not inference
latency. Supreme had no callable schemas and a 394-byte macro directory.

The first prompt is larger for a department. Common native queries require zero
search/load prelude calls instead of the usual two, and assigned actions already
appear in the directory. Dynamic instance queries and their native costs remain.
Batching search/load in one model turn or already-known tool names changes the
old baseline; no fixed model-round reduction is claimed.

Actual Qwopus tokenizer totals, repeated-role input costs, cache reuse and model
wall-clock latency have NOT been measured. A subsequent authorized model-only
comparison should use the same full catalog, current observation, model profile
and native response fixtures, counting all input/output usage and valid plans.
Do not infer total-token savings from byte counts or from eliminated tool calls.

## Deferred Work

No automatic multi-page scan, candidate ranking, relation-cache redesign, native
batch optimization or result-summary backend was introduced. Mixed-domain
Applications remain hidden rather than silently exposing cross-department names.
Classifying such Applications requires evidence-backed binding refinement, not
reintroducing a general wildcard. Runtime gameplay validation is not claimed.
