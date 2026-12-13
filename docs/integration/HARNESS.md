# Agent Harness Integration

## Selective Mainline Import (OGAS-015)

The Harness implementation and its regression tests were imported from
`codex/unified-platform-integration` at `e1989a2`. The branch's desktop,
PlatformService, military/diplomacy modules and native C++ changes were not
overlaid onto the newer Phase II mainline. The PlatformService composition
described below remains a description of that branch, not a claim that the
service has been imported here.

`iag.harness.native.NativeHarnessAdapter` connects its existing ToolProvider,
submission and verification callbacks to `NativePlayService` and the same
ExecutionBroker/Store. It accepts server-issued instance handles, preserves
trusted session/Country/Application scope, and treats dispatch without effects
as accepted but unverified. It does not introduce another native writer or
Registry. This adapter has regression coverage; a live multi-empire Harness
deployment has not yet been demonstrated. The ordinary specialist Application
remains the production Agent path used for the current Headless acceptance run.

Status: implementation and local composition tested; no live-game or model benchmark yet.

## Ownership And Scope

`PlatformService` owns one `AgentHarness` for the backend process. Every operation
uses a `(session_id, country_id)` pair. Baselines, plans, schedules, intents,
corrections, cadences, EventChains, and audit rows are partitioned by that pair.
The harness has no two-empire limit; selected normal AI empires and the optional
player-governed empire use the same service and separate state.

Do not construct a new `AgentHarness` per country. Crash recovery runs once when
the shared runtime is created. Per-empire work may run concurrently, while ticks
for the same empire are serialized by the harness. The platform currently runs each
empire's full planning/dispatch flow as a job with a fixed eight-worker pool. A slow
model call delays additional same-empire work, while other empires remain independent.

Observations must already be scoped to the managed empire. `ObservationSource.visible()`
provides that shape. `snapshot_id` is provenance and baseline revision only. Stable
session identity and `timeline`/reload generation determine whether old context and
plans are invalidated.

## Configuration

Each empire has optional model roles for Supreme Leader, economy, diplomacy,
and military. Each department queries and finalizes its own plans. Default expert
count is zero, with no additional finalization model. Only a Supreme Leader
grant tied to the current event, department, snapshot and discussion can authorize
one or two independent expert advisers. The original department synthesizes their
opinions and produces its own structured plan; the grant is consumed once.
There is no Coordinator role, configuration, model route or substitute agent.
Missing department models produce setup diagnostics in `inspect_empire()`.
Every role and expert accepts an editable `system_prompt`; reasoning defaults to
`low`.

Frontend-facing role changes, explicit offline migration and outstanding UI work
are tracked only in [Frontend/Backend Handoff](FRONTEND_BACKEND_HANDOFF.md).

Political commitments and relations are opaque persistent metadata supplied through
`configure_empire(metadata_patch=...)`. They appear in every leader, department,
authorized expert, and diplomacy-trigger context. Model credentials are owned by
the platform secret store; the harness SQLite database does not persist API keys.

## Scheduler And Execution

The harness persists structured tasks with absolute GameDates, dependencies,
actions, and task state. A tick processes due work even when model calls are disabled.
Callers should tick on unchanged observations as well as changed saves so native
tasks can resume when the session gate permits writes.

`dispatch_allowed(session_id, country_id, task)` runs before a task is claimed. A
denial leaves the task untouched for that tick; later allowed tasks are still
examined. The approved task is claimed by its exact schedule key in one SQLite
transaction. A `SessionWriteDenied` race releases the claim back to `planned` rather
than marking it uncertain.

`application_resolver(session_id, country_id, action_type, role, arguments)` should
return the compiled owner from the current broker capability catalog. The role map
is only a fallback for reviewed built-in actions. Tool schemas may also carry
`application_id`.

A callback receipt distinguishes:

- `accepted=True, verified=False`: durable acceptance, asynchronous proof pending.
- `accepted=True, verified=True`: verified completion.
- explicit rejection or failure: correction feedback, no automatic replay.

An ambiguous transport exception leaves the intent `uncertain`; it is never blindly
resent. A new tick can continue unrelated work and will send pending corrections to
the owning department's next plan.

## Context And Tools

The seven logical context layers are assembled in this order: system prompt, basic
information and strategy, role responsibility, scoped tools, main directive,
compressed prior context, and current context. The current layer contains the full
retained baseline plus cumulative and recent deltas, never a second complete copy
of the current observation. Zero, null, additions, and deletions remain distinct.

The model tool loop exposes discovery and query tools. `search_tools` returns scoped
candidates, `load_tools` loads exact read-only schemas, and `run_readonly_query`
executes inside Monty with limits on time, memory, recursion, suspensions, program
size, tool calls, and output. Writable tools are rejected. Final actions enter the
PlanBook before broker submission.

Tool catalogs are invalidated only for the active empire at tick and diplomacy-trigger
start, so newly registered Native Commands are visible on the next turn without
discarding another empire's cache.

The optional query dependency is `pydantic-monty>=1.2,<2`. The remaining harness
implementation uses the Python standard library, Pydantic, and the existing
provider-neutral `ModelEndpoint`/`model_client` stack.

## Diplomacy Triggers

`run_diplomacy_trigger()` reuses the configured diplomacy model, persisted context,
and the supplied trigger contract. Successful responses and their event IDs commit
together. A transient model failure is retryable with the same event ID and returns
the caller's pending actions unchanged; read-only model tools cannot submit writes.
The platform caller remains responsible for applying the returned actions through
the diplomacy domain and for persisting its own finish-trigger outcome.

Before any trigger model call, the platform checks the explicit autonomous
`diplomacy_action` grant. Denial leaves pending triggers untouched; multiplayer does
not disable granted diplomacy. Diplomacy sessions preserve `claimable_countries` and
`policies`. An explicit policy wins; otherwise the configured diplomacy system prompt
for that empire is used.

## Known Composition Caveats

Native writes require both the live single-player gate and a matching execution
grant. Autonomous domain actions require `execution_authorized` and the action in
`allowed_actions`; diplomacy does not require the native write gate, and military
operation creation is local planning only. Human domain operations remain available
for enabled empires, while their controller/native effects remain gated.

`PlatformService.tick()` always schedules a harness tick. Model planning is enabled
only when the save changed, autonomy is enabled, and the caller permits models. An
unchanged observation therefore still resumes due no-model scheduler work.

An explicit reload increments the persistent `observation_epoch`, invalidates the
session write gate, forces the next save read, and queues an asynchronous no-model
tick. `POST /api/platform/reload` exposes that operation. Same-day autosave updates
do not increment the explicit reload epoch.

Rule indexing forwards `enabled_mods`, `read_launcher_order`, `dlc_load_path`, and
`order_source` from platform settings. If the `enabled_mods` key is present, the
launcher is not consulted unless `read_launcher_order` is explicitly enabled; an
explicit empty list therefore means a frozen vanilla-only fixture. With no
`enabled_mods` key, launcher order discovery remains the default. Rules queries with
neither `key` nor `query` now fail with a clear validation error.

Rule candidate resolution takes `world_id` and packed `game_date` from the passive
`NativeSessionStatus`, never from a save-date guess. Its freshness callback repeats
that native identity/date read before validation. Every currently compiled native
broker capability gets the generic read-only `validate_native_action` adapter. A
candidate is dispatch-eligible only when native IsValid is true and both actor and
target authority proofs are true; unavailable or unsupported native validation fails
closed. Candidate IDs and cached objects are exposed through a per-country rule
toolbox, preventing reuse across imperial scopes.

Invalid diplomacy-model output is terminally finished as a no-action trigger with a
structured failure event. Transient model and domain exceptions are recorded without
discarding the completed harness tick. Manual chat processes only its selected role
and does not drain unrelated diplomacy triggers. Assistant conversation messages use
the department response text rather than raw harness JSON.

Process jobs are cleared when the game session changes and are filtered by the
active session in status and job routes. Optional-module import failures are contained
in module diagnostics instead of aborting platform startup.

Remaining operational limits: the harness has no logical empire-count cap, but the
platform uses a fixed eight-worker pool, so additional empires queue. Model
credentials remain in the platform secret store rather than harness SQLite.
The 2026-10-28 readiness qualification adds real LM Studio protocol checks but
does not start a real gameplay session or establish a gameplay-performance claim.
See [Supervised Gameplay Readiness](SUPERVISED_GAMEPLAY_READINESS.md) for the
original-design comparison, the shared-checkpoint deployment, lazy native
composition, recovery changes, tests, and the explicit user-authorization boundary.

Desktop, scheduler and acceptance deployments compose endpoint data and policy
overrides in `iag.harness.platform_config.compose_platform_config`. The shared
observation default is `evidence_summary`. OGAS adds the role's built-in duties
before any text saved in the role's instructions field.

Composition regressions live in
`src/iag/platform/tests/test_harness_composition.py`.
