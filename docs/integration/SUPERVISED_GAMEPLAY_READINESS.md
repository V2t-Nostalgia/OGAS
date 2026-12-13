# Harness Supervised Gameplay Readiness

> Historical experiment record. The model deployment described here was the one used for this
> qualification run. It is not a product configuration or a recommendation: OGAS uses whatever
> models a player configures.

Date: 2026-10-28. Base: main, `9b8a91dd3d9e118c869fb94c83eed2056da53885` plus the
uncommitted integration changes described below. Existing desktop/Bridge work was
retained. No commit, push, real game launch, Native Post, or game-date step is part
of this qualification. Status: **READY FOR SUPERVISED GAMEPLAY**, at the integration
checkpoint only. Execution remains disabled until the next explicit user approval
and the session-specific launch conditions below are satisfied.

## Scope And Design Source

The source of truth reviewed was the [original Google document](https://docs.google.com/document/d/1x0dch4oquGYJ0MGsT58p_EmwEFSVhRKV1uvEzlP_Pn0/edit?tab=t.0),
modified 2026-10-20T08:01:32.282Z, including amendments A-J. Its historic statements
that implementation was not yet authorized are design-history context; the current
user request authorizes integration and expressly forbids live gameplay this turn.
The fetched text is preserved as `harness-design-google-doc-20261028.txt`.

Future Supervised Gameplay means an autonomous local-model game with the executor
acting as Supervisor, not choosing the model's strategy. That experiment, its save,
empire, runtime ownership, grant scope, and stopping policy still require the user's
next explicit authorization. This preparation does not authorize it implicitly.

## Design Comparison

| Design requirement | Existing implementation and this integration |
| --- | --- |
| Three differently trained imitation-learning experts in original HIMA | **Not reproduced.** All four deployed Qwopus identifiers share one checkpoint. `expert_mode=shared_checkpoint` records this explicitly; distinct-checkpoint mode rejects identical provenance. Independent inference requests are not training diversity. |
| Three proposals followed by a coordinator | Existing planner retained; the three proposer requests now overlap with independent tool sessions. The coordinator runs after all three finish. Incomplete ensembles fail visibly. |
| Separate strategic leader and departments | Existing role routing and GameDate cadence retained: leader defaults to four years, one wake per EventChain, departmental planning and deterministic research remain distinct. Model replacement is an engineering adaptation. |
| Seven logical context layers and empire privacy | Existing `context.py`, per-session/Country baselines, role scopes, source references, zero/null/deletion-aware deltas and invalidation retained. Native binding keys include session, Country and Application. |
| Persistent structured plan, not a DSL | Existing PlanBook, GameDateScheduler and SQLite retained. Semantic actions can compile to exact current native offers before plan persistence; due execution revalidates the same target rather than silently selecting a new one. |
| Lazy tools and bounded programmatic reads | Existing search/load/Monty tools retained. Models cannot call writes from the query loop. Native instance pagination now forwards its continuation token. |
| Existing Broker and native execution path | Default backend can load trusted `native-play.json` or `--native-play-config` lazily. It assembles the existing NativeHarnessAdapter/NativePlayService, not a parallel Registry, Writer or queue. |
| Native-domain research/building integration | The existing ResearchNativeDomainProvider was moved, not rewritten, to `execution/native_domain.py`; the research entry point re-exports the same class. Production binds it to each existing invocation window. |
| Optimistic acceptance with honest evidence | Accepted/dispatched receipts permit normal scheduling without claiming effects. Unknown outcomes remain non-replayable. Recovery now reads existing durable receipts after a crash and never retries Post. |
| Plan ownership and revocation | Compiled Application/department ownership is checked even when the model supplies an Application name. Current empire grants are checked again at dispatch. |
| Legitimate waiting | An explicit no-action coordinator result is valid, advances planning cadence and preserves previously scheduled tasks. Missing observations are unknown, not proof of native illegality. |
| One native operation window at a time | NativePorts serializes query/submit windows while model inference remains parallel. It adds no execution queue. |

## Deployment Configuration

`iag.harness.experiment_deployments.local_multi_instance_platform_config()`
produces an unprivileged configuration with execution authorization set to false
and an empty allowed-action list. It uses the existing ModelEndpoint and Platform
configuration schemas.

| Recorded API identifier | Role in the historical qualification | Protocol result |
| --- | --- | --- |
| `qwopus3.5-9b-v3` | Supreme leader and coordinator | Passed structured function call and tool-result round trip |
| `qwopus3.5-9b-v3:2` | Economy and proposer 1 | Passed |
| `qwopus3.5-9b-v3:3` | Military and proposer 2 | Passed |
| `qwopus3.5-9b-v3:4` | Diplomacy and proposer 3 | Passed |

All use `Jackrong/Qwopus3.5-9B-v3-GGUF/Q4_K_M`. Context is configured at 120000
tokens; output budget is 4096. A 120000-token capacity/quality benchmark was **not**
run. API model listing is not proof that every other listed model is loaded.
No model was unloaded, GPU placement changed, or inference service restarted.

## Real Model, Synthetic Game Qualification

The final controlled test used the actual Qwopus profile and production model client,
Harness, native tool discovery, PlanBook, GameDateScheduler, ExecutionBroker and
NativePlayService. Only the game World/Client/Operator were test fixtures. The model
was directed to find one fixture action; this was not an open-ended strategy test.

Run 05 made 19 model requests in 90.8855 seconds and produced exactly one synthetic
Broker execution with its expected simulated state change. It made zero real game
Posts or Steps and launched no game. This single success establishes wiring, not a
model reliability rate, native game effect, or long-horizon gameplay capability.

Four preceding attempts are retained, including their complete tool conversations:

| Attempt | Observed result and disposition |
| --- | --- |
| 01 | Test driver supplied the wrong fixture action name. Rejected; no submission. Corrected the driver to use its actual fixture contract. |
| 02 | Model claimed insufficient information without making the available queries. Valid no-action result, but failed the controlled integration goal. Prompt now permits read-only tool calls before the final JSON and forbids claims of unperformed checks. |
| 03 | Queries found current offers, but the model supplied its role's default Application instead of the action's compiled owner. Rejected. Tool offers now carry the owner; the planning schema delegates ownership to the existing resolver. |
| 04 | Model shortened an opaque offer handle. Rejected before Post. Prompt now requires verbatim handles; an existing target-only handle can be normalized only if it resolves to an actual same-action offer. No fuzzy handle matching or authorization relaxation was added. |
| 05 | Current offer was copied accurately, resolved to its compiled owner and executed once through the synthetic Broker chain. |

Separate deterministic regressions cover a later GameDate, restart, cross-empire
isolation, grant revocation, same-offer deduplication across different plans, and
read-only receipt recovery after a lost response. They are not real-game evidence.

Protocol tests ran **on R730**, using its `http://127.0.0.1:1234/v1`, through the
production OpenAI-compatible model client. Short per-instance round-trip times were
11.8658, 2.8072, 4.0933 and 3.5304 seconds, respectively. These are not throughput
benchmarks. A laptop's localhost is not R730. A laptop-only model client would need
an explicit SSH local forward and a profile using that local forwarded port;
no tunnel or public LM Studio listener was silently configured.

## Production Composition

Native bindings are trusted operator configuration, never model input:

```json
{
  "schema_version": "ogas.platform.native_play.v1",
  "bindings": [{
    "session_id": "EXACT_CURRENT_CAMPAIGN",
    "country_id": 0,
    "application_id": "economy_governance",
    "domain": "economy",
    "action_types": ["EXPLICIT_REVIEWED_ACTION"],
    "risk_classes": ["state_change"],
    "execution_authorized": false,
    "revision": 0,
    "config": {
      "native_capability_campaign_id": "EXACT_CURRENT_CAMPAIGN",
      "native_capability_session_path": "/absolute/current-session.json",
      "native_capability_sdk_path": "/absolute/current-sdk.json",
      "native_capability_ledger_path": "/absolute/current-capabilities.sqlite",
      "native_capability_evidence_path": "/absolute/new-evidence-directory",
      "native_runtime_endpoint": "EXACT_CURRENT_RUNTIME_ENDPOINT"
    }
  }]
}
```

This is a schema example, **not an active session configuration**. Do not copy old
PID/world/token/refs into it. Country 0 is illustrative, not an empire-selection
rule. A binding file and the current Platform empire grant both constrain dispatch.
Read-only preflight reports paths and configuration without creating Native services,
pausing a game, querying native legality, starting a scheduler or doing model calls.

```sh
python -m iag.harness.experiment_deployments --output /new/path/local-multi-instance.json
python -m iag.harness.model_preflight --base-url http://HOST:PORT/v1 --output /new/path/model-protocol.json
python -m apps.platform_backend --data-dir /new/path/platform --native-play-config /path/native-play.json --preflight
```

The first two output files are exclusive-create. The experiment configuration is supplied through
the existing `save_empire_config` or authenticated empire-config API after an empire
is selected. Native run configuration JSON uses `model_profile: "local_multi_instance"`
or `model_profile: "hosted_single_model"`. Previously saved selectors remain readable.
The recorded deployments in `scripts/benchmarks/recorded_deployments.json` (or the file named by
`OGAS_EXPERIMENT_DEPLOYMENTS`) supply model routes; they are not part of the installed product. Platform applies the same OGAS governance
and context defaults as desktop planning. Drivers can declare named policy overrides
for a particular evidence run.
`--no-scheduler` is **not** a general read-only safety mode: API requests may still
invoke planning/execution. Use `--preflight` for this turn's no-game diagnostics.

## Required Launch Conditions For The Next Authorized Turn

1. Confirm the intended save, empire and supervision policy. Preserve the current
   save/checkpoints and create a distinct evidence directory.
2. Use the existing Headless launcher and exact Runtime/Probe lifecycle. The game
   owner process must host the native Provider/Platform composition on R730. Linux
   Yama ownership is not bypassed by an SSH tunnel: a separate backend process
   cannot simply adopt an old game's `/proc/PID/mem`. Caller-owned adapters remain
   supported for the existing launcher parent. Do not change ptrace settings.
3. Bind the exact observed session, SDK, ledger and full Country ref. Ingest the
   corresponding current save through existing ObservationSource; keep later
   GameDate observations current. A save is planning evidence, not current IsValid.
4. Load the intended experiment configuration, explicitly authorize reviewed Application/action/risk
   scopes in both bindings and empire configuration, and confirm current native
   candidate enumeration. Do not infer legality from the capability count.
5. Only after user authorization, start the existing Harness tick/scheduler in
   that owner process and supervised date progression. Preserve uncertain intents;
   read receipts before any further action. Observe model decisions, not just Post
   counts. This document does not start or implement a second gameplay scheduler.

## Limits Not Hidden By Readiness

- The original trained HIMA expert diversity is absent from the supplied deployment.
  This is a transparent same-checkpoint inference adaptation, not original-paper
  reproduction or evidence of comparable strategic quality.
- Native-domain research area must be recoverable from actual native evidence.
  A different actor without an authorized matching native session still fails
  closed. Model labels do not expand native authorization.
- The production shared domain provider can report research effects. Without a
  building-specific after-state reader it records dispatch and **unknown effect**,
  not a fabricated effect check or forced replay. Research tooling can still
  supply its existing save-based building verifier.
- No real gameplay was validated in this turn. Existing OGAS-019/020 evidence is
  historical native qualification, not a real run of this newly combined Harness.
- Existing independent desktop/Bridge tests have two environment-sensitive failures
  (disabled Galaxy Meeting activation and discovery including real local saves).
  They are retained and reported, not repaired by weakening unrelated behavior.
- No active game binding, supervision experiment, long-context benchmark, or
  long-horizon model-quality claim is implied by this checkpoint.

## Evidence Index

All local names below are relative to
`.runtime-evidence/phase2-4.5.2-20261021-01/executor-20261025-01/`.

- `harness-design-google-doc-20261028.txt`: fetched original design.
- `harness-model-inventory-20261028-01.json`: actual R730 listener/model inventory.
- `harness-model-protocol-full-20261028-01.json`: four real API tool round trips.
- `harness-ready-regression-20261028-05.log` and `.xml`: broad regression,
  864 passed, 260 subtests passed, 1 skipped, 2 unrelated Bridge failures.
- `harness-ready-regression-20261028-01..04.xml`: preserved setup failures and
  earlier runs, including the import-mode/PYTHONPATH corrections.
- `harness-synthetic-model-full-20261028-01.json`: failed actual-model/synthetic-game
  attempt with an incorrect fixture action name; no native game interaction.
- `harness-synthetic-model-full-20261028-02.json`: model returned no action without
  querying; retained as model-behavior evidence, not a successful execution.
- `harness-synthetic-model-full-20261028-03.json` and `-04.json`: owner and opaque
  handle rejection evidence, with original model/tool responses preserved.
- `harness-synthetic-model-full-20261028-05.json`: successful controlled actual-model
  inference through the synthetic game execution path.
- `harness-final-readonly-20261028-01.json`: required API identifiers remain present,
  existing LM Studio processes and GPU memory observations. No matching Stellaris
  process was observed in this bounded inventory; no game was launched for testing.
- `harness-ready-focused-20261028-06.xml`: 96 passed and 5 subtests passed after the
  ownership/handle corrections.
- `harness-ready-regression-20261028-07.log` and `.xml`: final expanded regression;
  921 passed, 260 subtests passed, 1 skipped, the same 2 Bridge failures and 1
  collection warning for a helper class with a constructor. The skipped test is
  not counted as passed. Artifact hashes are included in the final evidence index.
- `harness-readiness-final-20261028.json`: source hashes, final checks, preserved
  foreign changes, limitations and machine-readable evidence index.

Runtime experiments remain isolated under `/tmp/ogas-harness-ready-20261028-*` on
R730. The shared source checkout and existing game processes were not redeployed.
