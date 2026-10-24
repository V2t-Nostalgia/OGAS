# OGAS-002: Native Application Play, Stage 1

## Scope

This is a reviewable production-composition stage, not completion of every
OGAS-002 acceptance item. It follows the OGAS-014 review and the automation
pipeline assessment. Acquisition and play share one capability Store, Provider,
NativeRuntime client, Builder and ExecutionBroker. No second registry, model
loop, command queue or admission policy was introduced.

The exact Linux build is `121ecb516cbc5f1d39917fbcc36620534384e2c2` and the SDK
fingerprint is `6a8f371d3b2753d35532ef013a841a8032701f31052b5965a7c4f3e97e155ea4`.
Native Runtime93/revision17 and Probe88 are unchanged from OGAS-014.

## Production Boundary

Shared implementations now live under `src/iag/stellaris/execution/`:

- `capability_provider.py`: candidate binding, fresh validation, controlled
  submission, receipt reconciliation and existing ownership/effect queries.
- `native_world.py`, `native_process.py`, `native_session.py`: current native
  objects, exact process identity and journaled Runtime calls.
- `native_operations.py`, `native_command_evidence.py`, `serialized_scope.py`:
  controlled Session Post and the existing Reader/Clone/dispatcher association.
- `native_sdk.py`, `script_facts.py`: shared metadata and state-fact values.
- `native_instances.py`: bounded current invocation domains, never historical
  example tuples or a replacement for native IsValid.
- `native_play.py`: the production composition root and durable server-issued
  instance handles.

Research tools import these platform modules. The production root does not
import `services/stellaris_native_runtime/tools`. Compatibility modules preserve
the existing research entry points; launchers and acquisition remain in tools.

`SpecialistConversationAgent` augments its existing toolbox through
`iag.applications.native_tools`. Trusted configuration and ConversationStore
permissions determine Application assignment, Country, action grants and risk
classes. The model cannot supply these permissions or an arbitrary raw target.

The model-facing sequence is:

```text
inspect_native_capabilities
  -> inspect_native_instances(action_type, offset, optional explicit text)
  -> execute_native_instance(server_issued_handle)
  -> ExecutionBroker -> NativeRuntimeBackend -> shared Provider -> Session Post
```

The metadata tier is not a current-legality claim. Instance discovery resolves
current full references and parameter domains, checks relationships and calls
native IsValid. Submission rechecks snapshot, Country, references, ownership or
role, construction and IsValid. Unsupported scalar/definition domains return a
resolver gap; an old successful parameter value is not used as a fallback.

The production pause policy accepts a stable authorized single-player paused
window without pretending it is a research-owned fixture. Only the named pause
actually owned by this operator can be resumed. User pauses are not changed.

Broker request fingerprints and results persist in the same capability SQLite
database. A reserved request with no saved result returns indeterminate without
Post after restart. Repeated completed handles return recorded truth before
querying an expired world. Different authority or payload conflicts are rejected.

## Real Agent Evidence

Evidence root on R730:

`/home/nostalgia/ogas-p2d-20261022/evidence/ogas-002-llm-101-01/`

Frozen source:

`/tmp/ogas-phase2-20261021-01/controller-101-ogas002/`

Its manifest verifies411 source/SDK inputs, including68 unchanged native/SDK
inputs relative to the Runtime93 build. The experiment uses the actual
FleetConversationAgent, RuntimeConfig, ConversationStore and model client.
Launcher/bootstrap reuse is not a scripted Watch dispatcher. All eight model
responses are retained; tool selections were returned by the model.

The isolated session was Country0, world107021167755168,
Runtime125940610111392, GameDate63723816. It used the retained2305.12.30 save
with SHA-256 `9bd5f9a30b29d4c133be37d1c24678b3a57d52be07e58032ba8b1a25d7f350fb`.
No game-day advance was requested. Do not infer UNE/CoM empire identity merely
from Country0 or the old save directory name.

| Command | Request | Recorded Result |
| --- | --- | --- |
| `set_fleet_ground_support_stance_command` | `play-894c057ccef645989a4a8ee8d191d227` | `execution_observed`; no attributable effect query |
| `toggle_ai_needs_stations_command` | `play-f27afd444b3c47e1a17c9a600222ad75` | `live_verified`; frozen native field effect |

Both current tuples were discovered, prepared, chosen and submitted through the
ordinary specialist toolbox. The first contract was native_valid, not live, at
invocation. Native receipt tiers, not the model's prose, are authoritative: the
second final model response incorrectly denied its ability after it had already
executed successfully. That contradiction is preserved, not edited into success.

The229 pre-existing request rows remained byte-for-byte unchanged. The global
ledger reported116 promoted Command types,118 contracts,61 types with dispatch
evidence and15 with live evidence. These are cumulative contract statistics,
not118 currently legal instances or118 Agent-tested operations. This experiment
authorizes two assigned actions, discovers two current types and Posts two types;
one has effects. No new recovered type or new live type is claimed.

Four earlier attempts ended on driver/configuration errors before gameplay Post:
status-envelope access, required endpoint priority, URL JSON logging and the
original model's actual4K context limit. Their separate source/log/failed/stopped
records remain under the100-series experiment names. No native incident is
inferred from these Python/model errors.

## Dual-GPU Inference

After the Agent experiment, a separate server was configured on R730 using the
existing Qwen3.6-27B Q4_K_M model and llama.cpp CUDA12 runtime2.25.2. Layer
partitioning (`--split-mode layer --tensor-split22,20`) uses the22GiB2080Ti and
20GiB3080. This is layer distribution, not a claim that tensor-parallel kernels
or a multi-request pipeline benchmark were tested.

The actual server advertises262144 context tokens, matching its native training
context, one sequence and Q8 K/V cache. A56037-token input passed the first/last
marker check in81.93 seconds; structured function calling passed separately in
2.35 seconds. This verifies a long input beyond the old32K setting, not quality
over all262144 tokens. Both GPUs held approximately13-14GiB after loading.

Evidence and model-only RuntimeConfig profile:

`/home/nostalgia/ogas-p2d-20261022/evidence/ogas002-inference-102/`

The service binds only to R730 loopback. This profile is for an Application on
that host and contains no game-session authority. It is not a retroactive claim
that the earlier two gameplay Posts used the new27B server: those used the
temporary4B32K laptop instance, which was subsequently unloaded. The user's
original laptop model was not changed. No driver, firewall, GPU/system security
setting or other project's service was reconfigured.

## Derived Gap Ledger

`capability_gaps.py` projects exactly one primary gap per SDK type, stage counts
and ranked shared roots without migrating source checkpoints or granting
capabilities. Append-only observations and durable evaluation inputs distinguish
state-dependent retries from code/knowledge gaps. Function/query-level source
identities target relevant parameter types. Tests cover restart, rollback,
relevant Fleet-versus-Leader changes and next-day state changes.

The existing CatalogFrontier can consult this ledger; no parallel scheduler was
created. It retains attempts and budgets when relevant inputs reopen a route.
`execution_observed` contracts now leave structure search just like native_valid
contracts, without claiming effects. Quarantined contracts remain a safety gap,
not an executable type. This stage does not claim a long-running gap-driven
discovery deployment or measured throughput improvement.

## Remaining Work

- The current native memory query implementation requires Linux parent-process
  access. The real experiment runs the Application inside the game-launching
  parent under the existing Yama policy. Ordinary Windows/live-GUI binding is
  not delivered by this stage; system permissions were not relaxed.
- Native-domain research/building Providers are not yet composed by the new
  production root. Their contracts are marked unavailable there, rather than
  falsely advertised as executable. Research still uses those existing Providers.
- Only specialist Applications using the shared agent loop are augmented. The
  separate economy loop and unclassified `etc` interaction need composition.
  Application assignment is explicit trusted configuration, not automatic
  semantic categorization of every recovered Command.
- Broker reservations suppress duplicate Posts, but a cached provisional Broker
  result does not yet automatically advance when later native reconciliation
  becomes terminal. The native receipt can advance independently. A read-only
  receipt tool/monotonic bridge remains necessary; never issue another Post as
  a workaround.
- The derived gap ledger needs deployment-scale ingestion, causal root audits
  and measured source-change/state-change reruns. Existing global frontier
  search-history policy compatibility remains; the new ledger limits effective
  selection but does not replace the old history format.
- Instance enumeration is bounded and typed, not a complete solver for every
  multi-object relationship or owning value. Unsupported domains remain visible
  gaps. Performance and long-lived model narration consistency are not certified.
- No OGAS-011 actor-role or matched multiworker throughput experiment was run
  in this production-composition stage.

All temporary gameplay processes are stopped after their bounded runs. No
continuing UNE/CoM worker is implied by their evidence directories. Runtime and
Probe were loaded once per new isolated process, never hot-replaced. Existing
quarantines, unknown historical requests, saves and failed evidence are retained.
