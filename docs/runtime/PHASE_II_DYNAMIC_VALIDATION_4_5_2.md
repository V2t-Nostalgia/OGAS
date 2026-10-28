# Phase II: Dynamic Native Command Research (4.5.2)

This lane reuses `CGameIdler::Idle`, the generated SDK, `NativeCommandBuilder`,
the existing Unix transport and `GameApi::PostCommand`. The authorized automated
capability pipeline connects these mechanisms to the existing Action Registry
and Execution Broker; it does not introduce another execution queue. Dated
receipts below retain the earlier research-only behavior and its then-zero
promotion counters. See **Automated Generic Capabilities** for the current
contract and deployment boundary. The first time-control handoff was agreed in
conversation, not implemented as a temporary GameDate advancement gate.

## Exact Build

- Linux 4.5.2 Build ID: `121ecb516cbc5f1d39917fbcc36620534384e2c2`.
- ELF SHA-256: `1c4c79a0ef8af7b984b797606373eb68b60fe421e4ef54c20e12e4a9398ba86b`.
- Use the existing recovered SDK header through
  `IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER`, on both runtime and capture builds.
  The earlier checked-in header lacks the full recovery fingerprint; research
  session binding refuses that incomplete identity.
- Every deployment records source hashes, SDK hashes, binary hashes, PID/start
  identity, world pointer identity, player country, Mod configuration and save
  provenance. A world pointer/date is not proof of complete fixture equivalence.

## Session and Submission

`research_session` is dispatched on the existing Idle request lane, including
when the simulation is paused. Binding requires an exact-build single-player
controller-country context, a current world/date, runtime instance and a bounded
session token. `GetLocalPlayer` and `GetLocalObserved` must agree; Observer and
multiplayer contexts do not obtain write permission.

The control connection identifies the authorized single-player session, not a
Command capability's actor. Updated source treats an execution Country as an
ordinary complete reference argument resolved from the SDK database and checked
against the Command payload. The originally mapped Runtime has a narrower
controller-actor submission guard. That proven binary limitation remains until
a normal future load; it is not a reason to discard AI candidates or register
per-Country capabilities. No mapped module is replaced to remove it.

- `bind`, `status`, `check_pause_constructor` do not post a Command.
- `pause` and `resume` use the native `CPauseGame(CString const&, bool)` producer,
  the shared Builder, native `IsValid` and normal `PostCommandToSession(...,false)`.
  They do not call `SetPaused` or write the pause byte directly.
- Resume requires a pause initiated by this session and the matching native
  named pauser. Existing/user pauses are not adopted. Speed is never changed.
- `submit_recovered_command` initially admits the reviewed, country-correlated
  research/start, research/cancel and ordinary building native providers.
- `approve_recovered_candidate` and `post_recovered_candidate` reuse the strict
  constraint-plan codec and Builder. Broader experiments require a source/effect
  review artifact, explicit country actor field and postcondition contract.
  Approval is specific to the exact typed payload/date and consumed before post.
  It requires complete population evidence, safe lifecycle and nonconstant native
  validation. It is not a blanket whitelist for 351 Commands.
- Actorless global actions and unresolved owning payloads remain excluded from
  this generic permission path. Cosmic Storm Spawn's unresolved owning path is
  not bypassed; natural existing-object evidence can still be collected.

Runtime effect IDs are retained without eviction (bounded capacity), and the
Python coordinator reserves an immutable request directory before transport.
Timeouts leave `uncertain.json`; they are not permission to resend. Late native
completion is harvested without replay or permanently blocking the request lane.

`post_invoked` and `ownership_transferred` mean only that the normal post call
returned. `submitted` remains false in that response until separate capture
evidence proves session acceptance. The session owns a transferred allocation;
the Builder must not delete it again. Native validity is never execution proof.

## Passive Capture

The existing bounded pipe, writer and rotation implementation has a separate
exact-build target, `iag_stellaris_command_probe_4_5_2`:

| Hook | RVA | Evidence Meaning |
|---|---|---|
| `CSession::Post` | `0x3ca7880` | entry; separate accepted/rejected return record |
| `CNetworkServer::DispatchOrder` | `0x3d4d660` | network dispatch, when applicable |
| synchronous Execute call setup | `0x3ca891d` | entered execution dispatch, not completed effect |

Build ID and whole-instruction prefixes are checked before installation. PIE
relays use bounded nearby `MAP_FIXED_NOREPLACE` allocations, not `MAP_32BIT`.
The original virtual Execute call remains in game text; no executor calls
`Execute` directly. Capture can be disabled without live unpatching.

Command inline sizes come from the same generated SDK. Copying is bounded to
96 bytes and records the full recovered object size separately. No old-build
owning pointer/container offset is traversed. Accepted/rejected records reuse an
immutable entry copy: the Command may already have been consumed when Post
returns, and the header/serial in this result record are entry-time values.

Full nested Payload and State probes have not been ported by this change. Their
absence must not be presented as zero-loss capture or complete event coverage.
The 4.4.6 probes must not be loaded into this process.

## Tools and Evidence

`tools/phase2_research.py --mode prepare --context CONTEXT --output NEW_DIR`
binds the session, constructs/destroys the pause Command without submission, and
performs a bounded native-provider validation pass. It does not unpause or post.

`--mode watch --context SESSION_JSON --sdk SDK_JSON --output NEW_DIR` reuses
`ProcessObservation`, `SaveEvidence`, `LongRunCapture` and `ProcessMonitor`.
It writes immutable checkpoints and archives stable new saves with checksums.
This watch mode is explicitly read-only; experiment selection and reviewed
submission are separate explicit coordinator calls, not automatic catalog replay.

The capability coordinator described below is the authorized modifying client;
the separate watch process continues read-only capture and save archival.

Maintain separate sets for `static_recovered`, `candidate_generated`,
`native_valid`, `paired_capture`, `submitted`, `executed`, and
`postcondition_verified`. Save timestamp proximity alone proves no command
causality. Research state queries expose country-correlated current research;
other effects require reviewed object/save queries and competing-action checks.

The preparation evidence is under the new private
`.runtime-evidence/phase2-4.5.2-20261021-01/` directory and its server counterpart.
Build/test receipts and later live deployment receipts are separate: a passing
offline build is not a claim that the new capture hooks or pause/resume posts
have already been exercised in the running game.

## Preparation Receipt: 2026-10-21 UTC

The dedicated single-player process was checked before and after the one-time
loads: PID `2129536`, start ticks `85090202`, world identity `97287060563696`,
runtime instance `130843829241536`. Save metadata identifies `2200.01.01`;
the separately recorded raw date is `62808000`. Country `0` is confirmed by
both the fixture's player section and the native local-player/observed-country
binding. `human_ai` is enabled. Eight configured Mods and their bounded content
fingerprints are archived separately from save-declared and engine-loaded facts.

- Runtime and the exact-build Command probe each loaded once and reported ready.
- The named pause Command passed construction, native validation and destruction
  without submission. Actual pause/resume effects are not yet verified.
- The native research provider produced a valid candidate; cancellation lacked
  current research, and building lacked the provider's bounded owned-colony/zone
  context. These are not counted as execution failures or positive validations.
- The read-only observer is PID `2305080`, with 30-second polling, immutable
  checkpoints, stable-save archival and the existing rotated capture pipeline.
- The readiness receipt records zero post invocations, zero captured gameplay
  records and zero capture drops while still paused. The probe header alone is
  not natural-command or paired-capture evidence. Full Payload/State probes remain
  absent.
- A three-second readiness sample measured the observer at 0.3% of one CPU core
  and 130,539,520 RSS bytes. This is not a running-game overhead comparison.

The private local receipts include `deployment-01.json`,
`preparation-report-01.json`, `readiness-report-01.json`, source manifests and
ordinary build/test logs. Server originals are under
`/home/nostalgia/iag-captures/phase2-4.5.2-20261021-01/`.
Runtime source/build `source-final-04` is immutable; the Python-only observer
uses `controller-06`. Neither source-tree updates nor observer startup replace
the mapped runtime. The initial loader preflight's malformed transcribed save
hash and failed Windows tool-path attempt remain recorded; neither caused a
native load or game-state change.

At this preparation checkpoint, the first time-control handoff was pending. No gameplay submission,
execution effect, production promotion, commit or push has occurred in this
preparation. After the conversational handoff, test ownership-aware pause/resume
and reviewed submissions against capture plus observable state changes.

## Active Research Receipts

The operator confirmed the handoff. `active-01-pause` and later rounds prove
named-owner pause/resume through the normal Command path: session entry,
accepted return, execution dispatch and actual pause-state transitions. User
pauses are not adopted; neither game speed nor simulation pause memory is written
by the sidecars. `run_game_update` is not used as a synonym for simulation pause.

### Market And Mod Semantics

`active-06/report.json` contains independent buy/sell cases with all of:
generated construction, native validity, single-use reviewed permission,
allocation/type/time-correlated session acceptance and execution dispatch, plus
native resource-table readback. Both before/after dates were `62885232`, so these
specific market effects were verified without simulation time advancing.

| Case | Mineral Delta (Raw Fixed Point) | Market Currency Delta (Raw Fixed Point) |
|---|---:|---:|
| Buy one native lot | +10000000 | -13000000 |
| Sell one native lot | -10000000 | +7100000 |

The current effective currency is **`trade`**, not `energy`. Exact ELF
`CMarket::GetCurrency` at `0x1d4bd30` loads a current native NDefines CString and
resolves it through `CStrategicResourceDatabase::GetResource`. The read-only
query follows this actual definition, not an external Mod file or an assumed
vanilla resource key. The ordinary market Command layout/Builder/post route is
reused unchanged. This is evidence about the combined eight-Mod environment,
not attribution to an individual Mod.

`active-04` and `active-05` retain the earlier wrong energy-based postcondition,
accepted submissions and inconclusive reports. They are not overwritten or
silently relabeled. Research cancellation obtained native validity and session
acceptance, but its intended state transition/processing evidence remains
unresolved; it is not counted as successful execution. An occupied research area
also prevents the start provider from supplying a legal alternative in that
state. No repeated side-effect request was used to resolve uncertainty.

### Incremental Coverage

`phase2_operations.py` reuses the existing transport and Builder with immutable
request journals, ownership-aware time control, bounded capture correlation,
postcondition queries and read-only reconciliation. `research-control.lock`
serializes cooperating research clients; it is not another execution queue.
Only explicit pre-post stale-date rejection permits a fresh control request.
Time-control/status dates may be reread after durable request reservation;
the actual dispatch date is recorded, and authority/world identity cannot
change. Gameplay candidate dates/payloads never receive this late refresh.

`phase2_capture_candidates.py` incrementally learns typed candidate inputs from
actual exact-build execution captures. It checks the generated layout/vtable,
maps definition pointers back to current semantic keys, preserves generation
references and keeps the loaded scalar-domain/codec gates. It never replays a
captured gameplay Command. Short owned pauses perform at most eight native
validation calls, then resume. Negative results back off; types already positive
are not repeatedly probed. Source fields and native validity remain separate
from `paired_capture` and successful gameplay execution.

`incremental-01` encountered strict JSON-list versus Python-tuple contract
restoration errors before any validation dispatch. All errors and zero-dispatch
journals remain preserved. It was gracefully stopped; `incremental-02` uses
`controller-11`, with a hashed migration receipt and four prior same-session
positive types preserved. There was no game restart, Runtime reload, pending
request replay or evidence overwrite. Read its actual PID/start identity from
`incremental-launch-02.json`, not an old process listing. The read-only observer
continues separately as `watch-01`.

### Capture Loss And Limits

The running capture accumulated **77** lost records during bursts with the
original 64 KiB pipe. The exact probe-owned pipe was identified through its own
symbol and process FD, then enlarged to 1 MiB using `F_SETPIPE_SZ`. The receipt
is `pipe-capacity-review-01.json`. No sysctl, Hook, binary, game rule, graphics or
virtualization setting changed. At the subsequent `05:07:23 UTC` review,
capture reached 92,938 records and 62 types with the cumulative loss still 77.
This does not recover the missing records or justify a zero-loss claim.

Full nested Payload/State probes, actorless research submission, and the loaded
constraint codec's unsupported text/container inputs remain gaps. Save evidence
and read-only object queries continue; temporal proximity alone is not causal
postcondition proof. No production Action status, commit, push or tag is changed.

The thread's `ogas-phase-ii` heartbeat continues evidence review and new controlled
experiments. It must use current launch/checkpoint files, respect the shared
control lock, and stop unsafe native work on identity changes or uncertainty.

### Native Clones And State-Delta Evidence

`active-07-restricted` issued a reviewed `toggle_restricted_system_command` for
the bound local Country and a current generation-checked system reference. Its
native restricted-system list changed from empty to `[218]` while the before
and after GameDate both remained `62953464`. The initial allocation-only
correlator missed execution: the Session submitted allocation `0x587b6dc11890`,
but the game executed a clone at `0x587b71b5a5e0`.

The original report remains unchanged. `reconcile-07-clone-04/report.json`
separately proves the unique post/accept/execute sequence `164599..164601`
against the complete generated inline field identities, exact vtable,
world/date and a bounded time window, plus the original frozen-state readback.
This reconciliation submits no Command and does not use a later save or state
change as a causal substitute. Earlier incomplete reconciliation attempts,
including insufficient archive-read budgets, are retained.

`active-08-restore/report.json` then records an independent, explicitly reviewed
restoration, not a retry of the first side effect. It proves the reverse native
membership transition through post/accept/execute `215599..215601`, again with
a distinct native clone, and confirms restoration of the research-owned pause.
The market buy, market sell and system-restriction families therefore have
postcondition evidence in this session. They are three distinct gameplay
families, not all recovered or native-valid Commands.

The shared Python operator now permits clone correlation only when the complete
generated payload is comparable and both its matching submission and execution
are unique. It preserves full generation-bearing refs and excludes owning or
partial payloads from clone comparison. An ambiguous payload, changed world/date,
incomplete capture or missing effect cannot prove successful execution. Raw
allocation identities, serial differences and field-identity hashes remain in
the receipts. This is not a production `paired_capture`/`live_verified` promotion.

Reconciliation reuses the existing segment index and checksum-verified gzip
archives instead of assuming old records remain in the active file. Reads are
streamed, type-filtered, limited to a 30-second correlation scope and a 128 MiB
decompression budget. A shard in this session exceeded 36 MiB; insufficient
budgets correctly left the result unverified rather than replaying it. Archive
integrity, duplicate/changed payloads, unsupported owning data, incomplete reads
and already-newer raw segments have focused regression coverage.

`phase2_state.py` also reuses the existing version profile's owned-colony query,
the recovered native definition database, and exact ELF evidence for colony
designation and restricted-system members. It opens process memory read-only,
checks bounded lists and complete refs, and detects changes during a query.
These accessors are not a new executor or a substitute for native rules.

The reviewed helper source is `controller-16`, with all 354 packaged source/SDK
files hash-checked against `controller-source-manifest-16.json`. The continuously
running validator remains `controller-11`/`incremental-02`, and the read-only
observer remains `controller-06`/`watch-01`. No mapped Runtime or Probe was
changed, and no additional native injection occurred. Offline repository
regression after these changes ran 740 tests with 34 explicit skips; those skips
are not successful browser/live tests. The separate research suite passed 56
tests. This remains an ongoing game-cycle investigation, not completed coverage
of all 351 Commands or proof of object creation/destruction workflows.

### Progress Snapshot: 2026-10-21 06:06 UTC

The independent `review-20261021T060612Z/report.json` confirms the same process,
start identity, world and Runtime. Single-player and `human_ai` remain true;
the simulation is running without a research-owned pause. The latest archived
stable save identifies `2221.03.01`; the live raw GameDate is recorded separately
as `62994888`, without inventing a conversion formula.

- The incremental decoder has candidates for 36 types; 44 validation requests
  have 44 completions, no pending IDs and no native call exceptions.
- 28 different types actually reached native legality calls. All 35 allocations
  made by these incremental requests have matching destruction evidence. Other
  requests rejected stale/unresolved inputs before allocation; they are not
  missing destructors.
- The current-session positive set contains 24 native-predicate types, including
  four preserved same-session positive types. It is not 24 new executions or an
  increment to the prior world's 105-type baseline.
- The Command probe reports 218,383 records, 80 catalogued types and cumulative
  loss 77. Ready-file backlog is zero at this snapshot. Runtime queue depth is
  unavailable in the loaded status, not assumed zero. Full Payload/State probes
  remain unattached.
- Five-second CPU samples were 198.4% for Stellaris, 0.0% for the observer and
  0.2% for the validator. The sidecars' lifetime CPU averages were 4.68% and
  2.01% of one core; RSS was about 269 MiB and 64 MiB. Short earlier samples
  caught higher processing bursts. These measurements are not a controlled
  estimate of causal game slowdown or include all in-process Hook overhead.
- Free disk was 224,141,979,648 bytes. No game restart, Runtime/Probe replacement,
  production promotion, commit, push or tag occurred.

### Fleet Template Lifecycle: 2026-10-21 06:32 UTC

`active-09-fleet-templates/report.json` adds three distinct gameplay Command
types with construction, native validity, accepted submission, unique execution
dispatch and frozen-state postcondition evidence:

| Command | Observed Effect | Capture Entry / Execution Sequence |
|---|---|---|
| `create_new_fleet_template_command` | One new empty, human-edited Country-owned template | 274827 / 274829 |
| `copy_fleet_template_command` | A second new empty, human-edited owned template | 274830 / 274832 |
| `destroy_fleet_template_command` | Retire the copy, then the original research template | 274833 / 274835; 274836 / 274838 |

The game allocated full references `184549420` and `83886299`; neither identity
was predicted or borrowed from another world. Creation discovery reuses the
existing `resolve_created_fleet_template` resolver with a clearly labeled native
Country-member profile, not a purported save observation. All four requests
have distinct IDs and native Session clones matched through complete generated
inline fields. All four before/after GameDates are `63032736`. The
research-owned pause was resumed after the workflow.

Exact-build `CCreateNewFleetTemplateCommand::Execute` selects the embedded
Country manager at `+0x2558`. Native manager insertion establishes its ref-array
data/count at `+0x10/+0x1c`. The bounded read-only query checks these instruction
signatures, the database generation and the template vtable; it reads scalar
design count, human-edit flag and removal flag, not owning design entries. The
copy source was empty, so this trial does not validate populated-template copy,
design editing or reinforcement containers.

`CFleetTemplateManager::RemoveTemplate` removes membership and sets flag bit
`0x02` at template `+0x18`; it does not immediately prove physical deallocation.
The removal queries observed the exact Country-list subtraction and native
retirement state. The later `06:35:33 UTC` read-only follow-up found both old
generation-bearing refs unresolved and absent from the Country list. Neither
observation is promoted to proof of allocator-level memory release. The native
referent `IsValid` is constant true for a live template and does not establish
ownership; this workflow independently required Country membership and operated
only on its two newly created empty templates.

The manual helper is now `controller-17`, with all 354 source/SDK files checked
against `controller-source-manifest-17.json`. The native Runtime and Probe remain
the original one-time loads. The background observer/validator still use
`controller-06` and `controller-11`, respectively; neither was replaced.

`active-10-colony-designation/report.json` records a separate bounded selection
attempt: no current owned colony had an absent manual designation, so **no
designation Command was posted**. Its planned candidate was the same colony's
native effective definition, not an arbitrary alternative. This is a scenario
gap, not a new successful execution or an ABI failure. The exact native
`CSetColonyTypeCommand::IsValid` checks owner/referent validity but not every
designation rule; arbitrary definition keys are therefore not approved merely
because that predicate could return true.

### Progress Snapshot: 2026-10-21 06:35 UTC

`review-20261021T063528Z/report.json` confirms the original PID/start/world/SDK
and Runtime, single-player `human_ai`, with the simulation running and no owned
pause. The latest stable archived save is `2226.01.01`; live raw GameDate is
`63036360`. Three newly verified template Command types bring this session's
distinct gameplay postcondition-verified set to **six**, not 351.

- Incremental validation has 42 candidate types, 63 started/completed requests,
  no pending IDs, and no native call exceptions. Thirty-two different types
  actually reached a native legality call; all 47 allocations made by these
  incremental requests have matching destruction evidence.
- Its native-predicate-positive set has 26 types, including four preserved
  same-session seeds. These counters describe the incremental validator, not
  all manual experiments, the prior world's baseline or execution coverage.
- Capture has 279,823 records and 89 catalogued Command types. It includes
  natural and research-generated traffic. Cumulative loss remains **77**;
  ready-file backlog is zero. Runtime queue depth and full nested Payload/State
  coverage remain unavailable, not assumed zero or complete.
- Five-second CPU samples were 188.4% for Stellaris and 0.0% for each sidecar.
  Observer/validator lifetime averages were 4.92%/1.96% of one core, with about
  262/78 MiB RSS. These samples do not isolate causal game slowdown or all
  in-process Hook overhead. Free disk was 223,984,660,480 bytes.
- Offline regression ran 742 tests with 34 explicit skips, plus 30 focused
  Phase II and 56 research tests. Ruff `E9,F`, Python compilation and diff
  checks passed. Skipped tests are not live/browser successes.

Independent before/after reviews, exact ELF excerpts, source manifests, request
journals, effect receipts and the no-candidate attempt are preserved under the
private Phase II evidence root. Old failures remain intact. No Command is
automatically promoted to production, `paired_capture` or `live_verified`; no
commit, push, tag, reload or additional native injection occurred.

The private receipt bundle `receipts-20261021T064319Z/receipts.tar.gz` contains
125 files, including both experiments' journals, exact static excerpts, the
before/after reviews and source verification. A local copy was independently
checked against every member's SHA-256 and path mapping: no missing files,
1,860,410 uncompressed bytes. Archive SHA-256 is
`c30e1bc28a51b4b41bd69d2e85c87a2a6d1aa9211fcbba1f42767038ef1ea6f8`.
Server originals remain intact; this is a private research copy, not a public
download or replacement for the raw capture archives.

### Final Check This Review: 2026-10-21 06:47 UTC

`review-20261021T064722Z/report.json` again confirms the same authorized live
session, running without a research-owned pause. The latest archived save is
`2228.01.01`, with live raw GameDate `63052968`. Capture reached 304,245 records
and 89 types; cumulative loss is still 77 and ready-file backlog remains zero.
The incremental validator has 65 starts/65 completions, 49 matched allocation/
destruction pairs, no pending IDs and no native call exceptions. Its positive
set remains 26; the distinct gameplay postcondition set remains six.

Five-second CPU samples were 168.4% for the game, 0.2% for the observer and 6.6%
for the validator. Sidecar lifetime averages were 5.00%/1.88% of one core, with
about 310/70 MiB RSS; the short validator burst is retained rather than replaced
with its lower average. Free disk was 224,175,259,648 bytes. The two existing
sidecars and the ongoing Phase II heartbeat remain active; the game-cycle
research has not been declared complete.

## Automated Generic Capabilities

### Capability Identity And Invocation Safety

`native_capabilities.py` stores generic type/operation contracts separately from
concrete invocation candidates. A contract is keyed by exact Build ID, SDK
fingerprint, Command/class, supported operation scope and typed field shape.
Country IDs, world pointers, dates, object references and example parameter
values are **not** capability identities. A proof from an AI Country and a proof
from the local Country contribute to the same contract. No player/AI categories
or per-Country registration/approval lists are introduced.

Concrete candidates and requests retain full process/world/Runtime identity,
actor reference, exact bindings and source evidence. A different Country, target
or parameter tuple must be rebound and revalidated; a historical positive
predicate is never reused as present legality. `prepare_recovered_candidate`
uses the generic contract, caller parameters and the shared Builder to obtain a
new native result. Object ownership checks are relative to that invocation's
actor, not the control connection. Constant-true predicates alone are not
sufficient; empty-template operations independently check ownership and design
count, and arbitrary colony designations still require a rule provider.

`NATIVE_VALID` and `LIVE_VERIFIED` are both executable Broker grades. The manifest
overlay exposes generated parameter contracts to the existing Action Registry,
NativeRuntimeBackend and Application tool discovery. Discovery is not a grant:
the ordinary Application authority, risk, session, SDK, ownership, native-rule
and lifecycle gates remain. The C++ manifest advertises the existing generic
Builder transport, not a blanket executable list of 351 Commands. The six known
semantic aliases reuse existing public targets instead of adding six C++ layout
implementations. Unknown compatible Commands receive strict generated targets,
including signed 64-bit fields.

The updated source supports a world-scoped single-player research grant with an
invocation Country argument. The currently mapped revision still only posts for
its session controller. The provider reports this as a **transport activation
gap**, keeps the original AI actor/evidence and retains its generic contract.
The game must not be restarted or its Runtime replaced for this task. The source
change awaits a normal future Runtime load; cross-Country submission on that new
binary is not claimed as live-tested in this uninterrupted process.

### Continuous State Progression

The existing `phase2_capture_candidates.py` coordinator now joins:

```text
Current SDK/native object domains + natural Command captures
  -> shared constraint planner / typed candidate
  -> Factory + Populate + native predicate + Destroy
  -> native_valid contract and Broker tool
  -> fresh invocation checks + durable request reservation
  -> existing game-thread permit and Post path
  -> unique Session/Execute-clone correlation + native state delta
  -> automatic live_verified contract + refreshed Broker tool
```

The coordinator does not stop a type at `native_valid`. It uses bounded rounds,
state-change detection and per-candidate backoff, while reserving write/time
control through the existing `research-control.lock`. SDK candidates use the
same constraint planner with native object/definition domains, so discovery is
not limited to natural Command traffic. Command and actor cursors are separate;
actors are ordinary domain values, not capability subclasses. Validation uses
fair per-type batches, preferring an unproven effect-query contract without
allowing a busy type to fill every slot. Both SDK-derived and natural candidates
retain bounded representation. Already-satisfied targets are not submitted just
to obtain another no-op receipt. Commands lacking a known effect query may stay
Broker-executable at `native_valid`; the automatic experiment selector skips
them until an attributable observation is available.

`native_capability_requests` reserves the unique request before any possible
Post. `execution_pending`, `accepted_unverified` and `indeterminate` requests
survive process restart and cannot be cleared by a new ID, revalidation or
historical evidence import. Explicitly observed pre-Post rejection can release
only its own unsubmitted reservation. Every successful execution still checks
current bindings immediately before Post. Full-payload clone correlation is
needed because the Session can allocate a different execution object.

One complete attributable receipt promotes the generic contract automatically;
there is no second-success requirement or manual promotion step. The immutable
event records contract identity and request ID. Repeated successful instances,
including another Country, do not inflate the new-contract promotion count.
Effect evidence is distinct from the current request phase: an uncertain later
invocation does not erase an earlier proven generic operation. Capture-only or
native-predicate-only records do not become `paired_capture` or live effects.

The SQLite file is an evidence/current-state ledger, **not another dispatch
queue**. All native work continues through the existing client, CGameIdler and
Builder. Native-state Broker fixtures have an explicit `source_kind`, world and
Runtime identity and their own digest; they are not mislabeled save-file hashes.

### Evidence Import And Deployment Receipts

The six established gameplay types were imported from `active-06`,
`active-08-restore` and `active-09-fleet-templates`, joined to original native
responses by exact request ID. The import also rechecked the original market
capture windows using SHA-256-verified stream archives; the old incomplete-budget
receipts remain unchanged. Empty-template evidence does not validate populated
template copy, reinforcement containers or physical allocator deallocation.

Old unresolved Posts in `active-04` were decoded against the exact SDK and their
original submitted allocations, then retained as `accepted_unverified` requests.
This includes the unconfirmed cancel-research effect and earlier market attempts.
Importing these rows neither grants a capability grade nor resubmits them. Their
original parameter/effect limitations remain visible.

`controller-20` passed Linux native build and four CTest targets; the Windows
build passed the same four offline targets. The first Windows build encountered
a long intermediate-path compiler error; its log is retained, and a fresh short
build directory passed without changing system configuration. The isolated
research virtualenv now installs the existing SDK Recovery requirements; no
system Python or game module was changed.

`controller-23` was verified against 358 source/SDK hashes. Before the Python
coordinator handoff, `incremental-02` stopped gracefully with all started native
requests completed and no native exceptions. Its checkpoints and logs remain
intact. `incremental-03` resumed into a new directory, imported generic contracts
and three old unresolved requests, and used the actual Broker for its first
new `native_valid` submission. The colony-designation attempt has unique
Session/Execute clone evidence but no attributable positive effect; it remains
pending rather than being promoted or replayed. Later read-only reconciliation
is not evidence of its original frozen-state effect.

The private evidence root contains source manifests, source verification,
preflights, handoff journals, independent pipeline reviews, Broker receipts,
the append-only capability events and all original failures. Exact live counts
must be read from the latest ledger/checkpoint, not the earlier dated snapshots
or an assumed zero-promotion constant. Captured record counts include natural
and research traffic. Full nested Payload/State probes remain unattached and
the cumulative 77-record loss must never be reset or described as zero.

### Running The Existing Coordinator

Use a **new** output directory and an already bound session. Never run a second
modifying coordinator alongside the first. On safe handoff, inspect its stopped
record, final checkpoint, started/completed pairs and unresolved requests, then
resume from that checkpoint. A previous SQLite ledger is copied with SQLite's
backup API; originals are not modified. Do not resume a native exception or
pending native call, and never replay an uncertain gameplay request.

```bash
PYTHONPATH=src:services/stellaris_native_runtime/tools \
  python services/stellaris_native_runtime/tools/phase2_capture_candidates.py \
  --context PRIVATE_SESSION_JSON --sdk EXACT_SDK_JSON \
  --evidence EXISTING_PHASE_II_ROOT --output NEW_OUTPUT_DIRECTORY \
  --endpoint EXISTING_RUNTIME_SOCKET --resume-checkpoint SAFE_CHECKPOINT \
  --hours 24
```

For the first ledger import, `--evidence-report`, `--validation-log` and
`--unresolved-report` are repeatable source options. `--validate-only` disables
gameplay submission but still requires authorized, owned pause control for
non-submitting native calls. Creating `OUTPUT/STOP` requests a graceful stop;
it does not stop the game, watcher or native Probe. Tokens remain in private
session files and must never appear in public reports or command arguments.

## Headless Full-Catalog Handoff

The user closed the original GUI game. Its watcher stopped safely; the old
single-player PID is not an active capture source and must not be resumed.
Active research now uses isolated Headless fixtures and the same public
capability store, Registry, Builder and Broker. See the
[Headless runbook](HEADLESS_AUTONOMOUS_RUNBOOK_4_5_2.md) for full-catalog shards,
automatic Human AI initialization, scenario selection and memory limits.

Three independent parallel tasks delivered catalog selection, expanded native
field population and evidence-backed fixture planning. The root integration
adds strict Python/JSON/Broker transport for native text, generation-bearing
reference arrays and current-date fields. The loaded codec must explicitly
advertise revision 8 / codec 2; old mapped modules do not acquire these abilities.
Raw IsValid truth from independent pools is kept separate from understood
candidate contracts and gameplay effects. Exact current coverage comes from
the shared ledger and per-worker receipts, not from a fixed 38-type queue.

Initial Headless sessions were confirmed to have Human AI disabled. Native
console activation and subsequent natural commands verified that player AI and
other AI countries both supply samples. The initial implementation also spent
excessive sidecar time rebuilding manifests during Country enumeration; this
was corrected without changing native command or authority checks. Original
reports, graceful Python interruption records, save-path failures, actual game
autosaves, and corrected deployment manifests remain separately archived.

The exact Fleet controller getter also supplies an execution actor for recovered
Commands whose sole ordinary object reference is a `CFleet`, without an explicit
Country field. This uses the same generic capability/Builder/Broker path, not
Country-specific Actions. It requires the mapped Runtime's revision 9 transport
declaration; older mapped modules do not gain this ability from Python changes.
The sidecar and native approve/Post lane independently check the full controller
reference, and the single-use approval binds the invocation Country. All other
parameter-provenance, lifecycle and nonconstant native-predicate gates remain.

The full-catalog loop now supplies the existing constraint planner's results to
the native codec, rather than leaving that route disconnected. Per-round native
queries correlate the invocation Country with controlled fleets, owned colonies
and empty fleet templates. Every candidate proof binds its own complete typed
values, exact SDK and substantive scenario; reference arrays are checked member
by member again at Broker invocation. Unknown object joins and independent
definition pools do not acquire relationship proof. Caller text requires the
SDK's constructor/Producer evidence, not an English field-name convention.

The first source-37 isolated runs automatically registered five additional
`native_valid` types: `change_fleet_name_command`, `disband_fleets_command`,
`fleet_cancel_orders`, `cancel_fleets_contract_command`, and
`set_planets_display_order_command`. The current-version receipts include native
Factory/Populate/IsValid/Destroy and exact candidate-provenance hashes, with
invocation actors including AI Countries and generation-bearing references.
Both mapped Runtime manifests exposed the shared Broker contracts. These are
not new gameplay-effect claims: the live-effect count did not increase in that
snapshot. Source-37 reuses the unchanged revision-9 native libraries in fresh
isolated processes after safe controller boundaries and saved-world handoffs.

### Shared Object-To-Country Binding

The revision-10 research transport extends the same derived-actor contract to a
single typed reference field or reference array. Exact 4.5.2 getter/setter and
typed-serializer evidence establishes current Country references for `CLeader`,
`CArmy`, `CPopFaction` and `CPlanet`. `CShip` instead resolves its full Fleet
reference through the native getter chain and the existing Fleet controller
query. A setter's instruction signature is evidence for a read-only projection;
the observer never calls that setter or writes the projected field.

The shared `NativeObjectCountryRef` resolver verifies exact instructions,
generation-bearing references and current database membership. The sidecar
performs matching read-only queries; native approval and Post independently
resolve every array member and require the invocation Country to match. The
single-use approval binds the complete parameter payload and Country. The
manifest advertises `command_parameter_or_object_country`; older mapped
transports cannot expose contracts requiring this new binding. Existing
`fleet_controller.*` contracts remain usable without changing their identity.

These object relations also feed the existing constraint planner. They do not
prove unrelated scalar/definition joins, unsupported owning layouts or historical
ownership fields. Unsupported types remain explicit gaps. There are no
Command-specific actor adapters, new hooks or alternate execution queues.

Source-39 passed Linux's four CTest targets and Windows's two core CTest targets.
Its Python run exercised 319 tool tests with eight skips; two skipped wire
fixtures were subsequently enabled and passed separately. Six external fixtures
remain unavailable. Execution tests passed 162 cases plus 64 subtests; the
launcher suite ran 15 cases with one skip. Static ELF, synthetic database tests
and real game outcomes remain distinct evidence classes. Source-38's earlier
build was retained but never deployed; source-39 corrected the comment describing
the Ship getter chain rather than claiming a direct serializer field.

Deployment uses fresh isolated processes only. Both source-37 controllers reached
graceful STOP boundaries with 5,260 and 5,356 paired native requests. The handoff
saves each actual current world, preserves its hash and old evidence, and does
not replay unresolved requests from other worlds. The deployment receipts and
shared ledger, not this dated paragraph, determine current capability counts.

At 16:30 UTC on 2026-10-21, the source-39 isolated workers exposed 69 shared
Broker contracts covering 67 Command types, compared with 58 contracts / 56
types before this extension. Eleven newly admitted types included Leader, Ship
and Faction naming, Leader recruitment/dismissal, fleet creation, ship/army
disbanding, MIA and orbital-deployment controls. Actual invocation actors included
`0`, `1`, `16777218`, `16777219` and `16777220`; these values are evidence inputs,
not separate capability identities. All eleven were `native_valid`; the 13
live-effect types were unchanged. Unsupported effect queries did not cause
destructive experiments merely to inflate that number.

The independent audit joins each registered candidate to its exact native
validation payload, request artifacts and original planner observation. Legacy
bounded discovery does not report native pause state: the existing integration
therefore revalidates those exact inputs on the guarded constraint lane before
admission. Early read-only audit assumptions about that nullable field and the
location of request IDs were corrected; the failed audit receipts remain beside
the successful join. They were not native exceptions or lowered admission gates.

### Query Support Is Not Actor-Transport Support

The next sidecar extension distinguishes read-only parameter relations from
derived execution-actor support. Typed serializers and native consumers establish
the current `CSector` owner, `CSituation` Country and `CConstructionQueue` owner.
For `CConstructionQueueItem`, the query follows the full queue reference,
verifies membership and its backlink, then reads the queue owner. It does not
mislabel the item's `paying_country` as ownership. Array bounds, duplicate refs,
generation, exact instructions and stable reads remain mandatory.

These relations feed the existing planner and Broker ownership checks for
Commands with an explicit Country argument. They do not expand the six object
types supported by the mapped revision-10 native derived-actor lane. An actorless
Command needing another native actor source remains unavailable; adding a Python
query cannot grant an unimplemented native submission path.

The ELF investigation also followed the Colony building arrays and native
`GetBuildingsOwnedByCountry` / `GetBuildingFromArray` paths. Those paths distinguish
owner types and polymorphic Colony implementations. They are not simplified into
an assertion that every building in a Colony belongs to its ordinary owner.
Multi-container building joins remain a separate recovery gap.

### Evidence Grade And Invocation Availability

An inventory of the shared ledger found five existing `native_valid` contracts
whose generic invocation lane still lacks a reference-relation query: `CPopJob`,
`CMission`, `CResolution`, `CStarbase` and `CPopGroup`. These are provider gaps,
not negative native-predicate results. A Resolution, for example, needs its real
global voting context rather than an invented ownership requirement.

The provider now uses the existing `execution_available` manifest flag to keep
that distinction explicit. It retains the contract and its original evidence
grade, but declines automatic submission and preparation until the required
query path exists. Supported `native_valid` contracts remain executable without
effect evidence. This is a shared reference-type check, not a Command or Country
allowlist. Invocation still rechecks current references, relations and IsValid.

This availability correction was developed and tested after source-40 was
deployed. It is not yet active in those controllers; their raw manifest count
must be reported separately from the implemented invocation-path count. The
running search continues unchanged until a safe controller handoff.

### Source-42 Relation Recovery

The next shared query extension follows `CStarbase` through its typed station
`CShip` reference and the exact virtual controller getter. `CPopJob` and
`CPopGroup` instead follow their typed `CColony` references. Native consumers,
serializers and getter instructions agree on these links; the implementation
does not infer them from field names.

`CColony::GetCarrierOwner` resolves a `variant<TPdxRef<CPlanet>, TPdxRef<CShip>>`.
The read-only projection verifies the variant-dispatch table, typed database,
interface adjustment, secondary VTable and owner getter. A Planet uses the
DepositHolder owner; a Ship uses its Fleet owner, not its Fleet controller.
Current Country Colony-list membership provides an independent check. Full
references and relation stability are rechecked, and unsupported variants or
virtual implementations are rejected. Ordinary Colony candidate enumeration
keeps using the existing owned list rather than scanning all carriers.

Source-41 was staged and tested but never deployed. Pre-deployment review caught
that adding Colony to the shared query set would otherwise bypass this cheaper
existing enumeration path. Source-42 restores its precedence and adds a direct
regression. Original source archives and both test runs remain available.

Source-42 activates the earlier availability correction along with these three
relations. It does not extend the six native derived-actor types or change the
SDK or native binary. Both source-40 controllers reached graceful boundaries
with 3,248 and 3,414 paired requests; the actual worlds were saved before fresh
isolated parents resumed them. At the first source-42 manifest check, Job,
Starbase and PopGroup contracts were available; Mission and Resolution retained
their native evidence but correctly reported unavailable invocation queries.
This is not new gameplay-effect evidence for those three contracts.

The remaining two relations must not be treated as simple ownership: contract
pickup permits an unassigned operator, while a Resolution vote checks Galactic
Community membership and voting rights rather than proposer ownership. These
native checks were inspected; their generic invocation-role binding remains open.
An inventory also found later 4.5.2 saves with additional content Mods. Version
match alone does not make them compatible with the isolated unmodded environment;
they were not loaded or silently added to the scene queue.

At 18:24 UTC, the current worker-0 Probe reported 37 dropped records; this
historical count is retained. Native validity evidence does not depend on this
capture stream. The existing submit/reconcile path rejects capture completeness
when the loss counter increases across an execution window, so such a window
cannot establish `live_verified` merely from otherwise matching records.

An offline-only Probe revision reserves up to 1 MiB of event-pipe capacity once
at initialization, retains the nonblocking default if the kernel refuses, and
records measured capacity, resize errno and event size in the startup header.
It changes no hooks, game state or system limit. Pipe reservation and fallback
are checked by the isolated fake-Command test. The mapped Probe29 is unchanged;
this is not yet evidence of improved live loss rate or overhead.

The bounded follow-up scanned the active and retained `.ready` segments of both
current processes. Nine worker-0 markers account for all 37 producer-side losses
between monotonic timestamps 908705928298573 and 908705929208064; the writer-loss
markers sum to zero. The unchanged segment ranges have SHA-256 receipts. This
locates failed nonblocking event writes during a short burst, not a proven disk
writer failure. The mapped Probe did not record write errno or pipe capacity,
so capacity pressure remains an explanation rather than a measured cause.

At the 18:34 UTC check, the shared ledger contained 78 Command types, 80 contracts
and 521 bound positive native candidates. The actual providers exposed 78
invocation paths; Mission and Resolution retained their two query-role gaps.
The source-40 tail added queue removal and the Situation pin token; source-42
then added fleet merging and starbase dismantling. These four additions are
`native_valid`, not new effect evidence. The 13 live-effect types are unchanged.
Both controllers were advancing requests with 2,235 / 2,083 completed pairs,
no unmatched requests, failure files or native-call exceptions at that instant.

### Shared Participation Roles

The next sidecar extension separates participation from object ownership.
`CMission` exposes full operator and issuer Country references in its typed
serializer. A current operator, issuer, or candidate for an unassigned operator
can supply a related object; this does not prove that a particular contract can
be accepted or cancelled. Native IsValid still checks the operation's mission
type, country rules, capacity, issuer restrictions and other conditions.

`CResolution` is a global target. The exact `CGalacticCommunity::IsMember` array
and its GameState consumer provide a current member relation, not proposer
ownership. The query checks full generations, bounds, duplicate refs, exact
instructions and stable membership. Voting rights, cooldowns, proposal state
and vote semantics remain the responsibility of the native predicate.

The recovered vote validator has a boolean branch that can skip normal voting
checks. Its ordinary invocation scope keeps that control false. The field is
located by the exact validator and SDK offset/type, not by its English name;
the candidate planner supplies only the constrained value. Registration and
Broker preparation reject a bypass-enabled tuple before it can acquire normal
execution eligibility. The generic submission path still reconstructs the
current candidate and calls native IsValid before Post.

These shared role queries feed the existing planner, per-tuple relationship
proof and invocation checker. They add no native actor transport or queue.
Static coverage reaches 16 catalog classes, not 16 new native successes.
Offline regression exercised 338 tool tests with eight skips, 162 execution
tests plus 64 subtests, and 15 launcher tests with one skip. The two wire tests
were enabled and passed separately; six external tool fixtures remain missing.
The staged server source passed 88 focused tests with one external fixture skip.

Source-42 later admitted `increase_max_buildable_priority_command`, reaching
79 types / 81 contracts before its safe STOP boundary. Its 3,407 / 3,796 native
requests were paired with no native exception or controller failure. The next
handoff saves the actual worlds and retains the old contexts. Existing bounded
CLI controls reduce frozen catalog rounds from 32 to 8 and increase advancement
from 90 to 360 days per cycle; this does not change game speed. Already-tried
alternative fixtures are excluded using their hashes in the last immutable
checkpoint, without copying stale object refs or rewriting that checkpoint.

Source-44 was activated in two fresh isolated processes. Each mapped the
unchanged Runtime39 and Probe43 exactly once; startup headers measured 1 MiB
event pipes, errno zero and 1,256-byte records. At 19:23 UTC the new processes
reported 29,360 / 24,205 records and zero drops. Old process losses, including
the 37-record burst, remain separately archived. Different worlds and workloads
prevent attributing a measured loss-rate improvement to the buffer alone.

The 19:37 check found both controllers beyond eight cycles, with 2,628 / 2,460
paired requests, no unmatched requests or native exception. The 79 types and
81 contracts remained unchanged; all 81 exposed invocation-check paths, while
live-effect types remained 13. Native checks and effect verification are not
implied for every possible invocation by that availability flag.

A follow-up found that the frontier's eight-scenario per-route limit was a
lifetime ceiling, which can exclude later-game states. An offline-only follow-up
changes it to at most eight new substantive scenarios per type/route in a
30-minute rolling window. Existing closed-state/candidate limits, native safety
suspension, pending requests and success exclusion are unchanged. Date-only
changes do not reopen states, routes do not borrow each other's budget, and
unknown historical timestamps are retained conservatively. This two-Python-file
change was not in the running source-44 controllers. Its 340-test tool regression
has eight skips; the focused scheduling/integration run passed 64 tests.

The 19:49 read-only budget audit found 106 / 126 uncovered types with at least
one route at that ceiling, including commands still blocked on other technical
requirements. This is not a projection of new executable coverage. Source-45
passed 90 server-side focused tests with one external fixture skipped. Source-44
then reached a safe STOP boundary with 3,145 / 3,736 requests paired and no native
exception. Its final ledger added `emergency_election_command` at `native_valid`,
bringing totals to 80 types / 82 contracts / 523 bound native-true candidates;
live-effect types stayed 13. The independent tail audit joined its guarded native
payload, original planner result and full actor ref 16777219. It did not claim
an election was submitted or executed.

The source-45 handoff saved each actual progressed world in a new hashed fixture
and launched fresh isolated controllers and engines. Runtime39 and Probe43 stay
unchanged and are loaded once in each new process. Deployment-17/18 and drain-45
retain the old contexts and unresolved outcomes; no pending request is replayed.
The rolling-budget fix is therefore no longer merely a local source change.
Successful source-44 checks, the transient SSH disconnect and all older failures
remain separate evidence rather than being overwritten by the new run.

By 20:04 both source-45 shards had issued new native requests and their actual
351-entry catalog reports recorded the rolling budget. The planner then admitted
`return_control_of_starbase_command` automatically, reaching 81 types / 83
contracts / 524 bound native-true candidates, with 13 live-effect types unchanged.
Both public Provider manifests exposed 83 invocation-check paths. Its original
constraint candidate and full actor ref 16777219 joined the native payload and
registration without a manual integration step. No gameplay execution or effect
is claimed for this newly admitted type. The live report confirms the deployed
selection policy; expiry after 30 minutes has regression coverage but has not yet
been observed over a complete live window.

### Source-46 Shared Membership Recovery

The next sidecar extends the existing read-only role query, planner and Broker
invocation checks rather than adding Command-specific builders. Ordinary
buildings are joined through the current Country Colony list, typed District
and Zone lists, and the Zone's full Building references. Native `HasBuilding`,
`GetBuildingIndex`, typed serializers and the Building definition's owner-type
branch establish this path. Nonzero owner types and external holdings are not
included in this recovered scope.

Building types are absent from the generated Serializer-derived definition
directory. The query therefore reuses the exact database already consumed by
the native building Provider, cross-checked against its ELF global and AI
consumer. It does not invent a missing generated entry or enumerate external
Mod files. Null Zone slots retain their original snapshot bytes but are not
treated as objects; nonnull stale generations still reject the query.

Ship designs use exact full-reference membership in the invoking Country's
native design collection and owner type zero. A name-equivalent design is not
an ownership proof, and Federation or Community design roles remain outside this
scope. All lists, definitions, object identities and owner-type reads are bounded
and checked again for stability. These Python queries do not extend the six
native derived-actor transport types.

The existing candidate planner accepts a tri-state current-relation filter.
Only a proven false relation prunes a tuple; an unknown relation stays unknown.
This joins a Building to its actual supplied Colony before spending the native
candidate limit. The resulting proof still binds each complete typed tuple,
SDK, scenario and invoking Country. Broker preparation checks the current
membership and context again before native validation or submission.

The existing scalar-effect reader also gains a projection for the Building
disabled bit. Exact Command Execute and `CBuilding::SetDisabled` instructions,
not the serializer label alone, establish the bit and toggle behavior. This
supports automated effect verification through the existing path; it does not
prove other enable scripts or downstream economic effects. No direct Execute
call or memory write is added by the query.

The source-45 live budget witness found ninth and tenth substantive states after
older attempts expired from the 30-minute window in both shards. That proves
rolling selection, not that unresolved commands became valid. It also exposed
repeated lifecycle diagnostics for unchanged incomplete layouts. Source-46
retains their first matching Factory/VTable/size/destructor evidence and does
not repeat that legacy diagnostic solely because the world changes. Other
routes remain eligible, and the unresolved type remains in the full report.

Offline static evidence relates the new member queries to 14 catalog classes;
this is not a claim of 14 newly valid or executed Command types. The first
source-46 regression ran 351 tool tests with eight skips, 162 execution tests
plus 64 subtests, and 15 launcher tests with one skip. Two Python/C++ wire tests
were enabled and passed separately. The staged server source passed 157 focused
tests with nine unavailable fixtures skipped. The seven changed files are all
Python; Runtime39, Probe43 and the exact SDK are unchanged. Activation and actual
coverage remain governed by the latest deployment and post-handoff receipts.

Separately, source-45 automatically admitted `fleet_upgrade_design_command`
from a natural AI Country-59 sample. Its raw capture line, startup header,
session identity, decoded typed bindings and guarded native validation were
joined with hashes. The catalog-only audit initially missed this separate
natural-discovery path; corrected receipts preserve that diagnostic failure.
This is `native_valid` evidence, not a new gameplay-effect claim or an automatic
formal `paired_capture` promotion. At that check the shared store held 82 types,
84 invocation contracts, 525 bound positive candidates and 13 live-effect types.

Source-45's final checkpoint also admitted `token_0_331`, whose exact SDK class
is `CTrackMissionCommand`; the unresolved serialized token name is retained.
The independent join found its Country-49 candidate and guarded native result.
The two controllers then stopped at safe boundaries with 2,448 / 3,773 paired
requests and no native exception. Their progressed worlds were saved and hashed
before deployment-19/20 launched source-46 in fresh isolated processes.

The first source-46 run automatically admitted `downgrade_building_command`,
`toggle_building_enabled_command`, `remove_ship_design` and
`destroy_building_command`. Their invocation actors include 0, 1 and full ref
16777224. Only the toggle has new gameplay-effect evidence: the generic Broker
performed fresh native validation, posted once, observed Session acceptance and
the unique execution clone, and read the same Building's disabled bit changing
from false to true at GameDate 63039120. Post / accepted / execute sequences
64 / 65 / 66 were independently recovered from the retained raw capture prefix
and hash-checked; allocation addresses legitimately differ. Capture loss stayed
zero across this particular window. The Store promoted the contract
automatically after that one attributable success. Re-enable scripts and other
secondary consequences are not claimed as verified.

The live contract retains the fresh pre-Post validation, which need not be the
initial discovery payload. Two read-only audit attempts initially searched only
discovery/completed artifacts and missed that newer payload. The corrected audit
joins `immediate-validation.json`, binding and construction-contract records;
the failed audit receipts remain unchanged. They were not game exceptions.

At 21:06 UTC the shared ledger held 87 Command types, 89 Action contracts, 531
bound native-positive candidates and 14 live-effect types. Both actual public
providers exposed 89 invocation paths with no reference-query gap. Current PID
counters are separate from all older capture losses. Ongoing requests may be
seen between started/completed writes and must be assessed by age and subsequent
completion rather than reported as a hang.

The handoff preserves actual world progress, all old checkpoints and shared
generic contracts. The full discovery-checkpoint argument deliberately retains
its same-engine identity check and is not used across a new PID. Consequently
some type-search history is currently reseeded at a parent handoff. A follow-up
may reuse only SDK-bound frontier history, never old request state, stream offsets
or executable refs; it must not weaken the existing checkpoint identity gate.
Another measured shared gap is that legacy scoped-ID queries can produce a valid
special-project candidate while the guarded codec still rejects its unsigned
field without an enum domain. Its existing scoped lookup/membership resolver
should be reused in that codec before a future new native build, not bypassed.

At 21:15 UTC, natural progression and the existing shared role providers added
`cancel_contract_command` and `delete_sector_command`, with full actor refs
16777222 / 16777223. The independent six-type source-46 audit reported no errors.
Totals reached 89 Command types / 91 contracts / 533 native-positive candidates;
both providers exposed 91 invocation paths and live-effect types remained 14.
The controllers had 318 / 1,031 paired requests, no unmatched request, failure
file or native exception, and had completed one / three cycles. A prior
1.436-second in-flight request subsequently completed normally.

The feature check observed 24 rejected Building/Colony combinations and 14
unchanged-layout legacy diagnostics skipped in one worker's current reports.
Both workers recorded actual membership proofs. These are work-selection
observations, not a measured causal CPU-overhead reduction.

### 2026-10-21: Guarded Scoped-ID Codec Prepared Offline

The guarded constraint codec now reuses the existing `ScopedBindingFor` /
`EnumerateScoped` implementation instead of treating every unsigned ID as an
enum. The generated recipe selects an exact generation-checked Country field;
the bounded member scan and native `lookup(country, id) == member` must agree.
Wire order, field names and local-player identity do not select the scope.
The lookup is repeated on the common validation/approval/Post path. The Factory,
Builder, IsValid, destructor, paused-world, version and authority gates remain.
An additional recovered scalar domain still applies; unsupported or ambiguous
recipes and arbitrary integers are rejected. No new Builder or native queue was
introduced.

Offline metadata inventory finds seven affected Command types across the three
existing recipes (`member_u32`, `member_u16`, `definition_index`). Regression
fixtures cover high unsigned IDs without TPdxRef masking, another Country,
stale generation, removed members, pointer disagreement, changing collections,
reverse search, budgets, explicit scalar domains and paired ownership. This is
not seven new real-game successes. Providers retain native evidence but mark
these contracts unavailable on a mapped codec older than probe revision 11.
Current tuple membership and native IsValid are still required on every call.

The final frozen bundle is `sources-48-offline.json` (371 files), staged at
`/tmp/ogas-phase2-20261021-01/controller-48-offline`. Its Linux Runtime SHA-256 is
`cc63175148e31beca7b151a72e14b801e46ffe33da1d3a26fff1d7311faf59ec`.
Linux and Windows builds and four CTests per platform passed. The Python suite
ran 352 tool tests (eight skipped), 162 execution tests plus 64 subtests, and
15 launcher tests (one skipped). Two real Python/C++ wire fixtures were also
explicitly enabled and passed; six external tool fixtures remain unavailable.
The source-47 intermediate bundle and tests are retained; source-48 additionally
preserves explicit scalar-domain restrictions. Neither new Runtime was loaded.
The active deployment remains source-46 / Runtime39 / Probe43. A future meaningful
safe handoff must preserve actual world progress and pending-request boundaries;
do not hot-replace it merely because the offline build is ready.

At 21:43 UTC both active controllers had progressed, with 1,013 / 3,115 paired
requests and no unmatched request, failure or native exception. Natural scene
development automatically admitted `join_community_command` (actor full ref
16777220) and `token_0_197` (`CPinMissionCommand`, actor 0). The eight-type
source-46 audit, including these two additions, matched current typed parameters,
Factory/VTable/size, nonconstant IsValid, destruction, frozen dates and original
planner/Broker evidence without errors. Shared totals reached 91 Command types,
93 contracts and 535 bound native-positive candidates; both actual providers
exposed 93 invocation paths. Live-effect types remained 14. No gameplay Post or
new effect claim was made for these two types. All new evidence uses independent
UTC paths; historical losses and unresolved requests remain retained.

### 2026-10-21: Search-Only Handoff and Scoped Validation Activated

`CatalogFrontier` now exports a bounded, SDK/build/shard-bound search projection.
`--frontier-history` is mutually exclusive with a full discovery checkpoint and
is checked before an owned game launch. The projection preserves the cursor,
rolling-budget timestamps, static SDK-layout observations and selection history,
but contains no bindings, executable object references, pending requests, capture
offsets, session identity, grants or production coverage. Historical positive
observations are not counted as current native evidence. Changed codec or search
policy reopens parameter routes without erasing rolling-budget history. The
existing same-PID/world/Runtime check on full checkpoints is unchanged.

Each safe cycle can write an immutable `frontier-search-history.json` alongside
its original full checkpoint. Suspended native work or a current-context pending
effect prevents portable export; an oversized projection does not discard the
full checkpoint. Input is bounded to 16 MiB. This extends the existing frontier,
not the execution queue or capability registry.

The two source-46 parents stopped at their STOP boundaries with 3,652 / 6,233
requests paired and no native exception. Their actual progress worlds were
preserved in `fixtures-recovery-49`, together with the old checkpoints. Search
projections of 1,145,962 / 1,942,595 bytes retained cursors 53 / 29. No full old
checkpoint or unresolved request was passed to a new process.

Deployments 21 / 22 use source-49, the already tested Runtime48 (probe revision
11, codec 2), and unchanged Probe43. The directory name `headless-runtime-48-offline`
records its build origin; it is now actually mapped in these new processes.
The 371-file deployment audit matched the source manifest, native48 compilation
inputs, library SHA-256 values, unique mappings and one Runtime-ready record per
process. Neither old process was hot-replaced. Both real frontier reports now
prove search-history import without importing positive validation evidence.

At 22:35 UTC the first new-runtime audit independently confirmed four automatic
generic contracts: `token_0_198`, `token_0_332`, `token_0_338` and
`cancel_project_command`. Actors included 0, 1 and full ref 16777219. Each matched
its generated Factory/VTable/size, populated parameters, nonconstant IsValid,
destruction, frozen date and original request/provenance. These are real
`native_valid` additions, not seven assumed successes from the static recipe
inventory, and none is claimed as a new gameplay-effect verification.

Source-49 added 17 offline tests. The full run completed 369 tool tests (eight
skipped), 162 execution tests plus 64 subtests, and 15 launcher tests (one skipped),
with Ruff, compilation and diff checks passing. Server-side focused tests ran
135 tests with one unavailable fixture. Runtime48's Linux/Windows four CTests
per platform and its two explicitly enabled Python/C++ wire tests remain the
applicable native evidence because source-49 changed only four Python files.
Six external tool fixtures remain unavailable. Earlier diagnostic failures,
partial-report observations and their corrected audits are retained separately.

At 22:37 UTC the shared ledger reached 100 Command types / 102 contracts / 544
bound native-positive candidates; both actual providers exposed 102 invocation
paths, with no reference-query gaps. Compared with the previous 21:43 review,
the nine additions were natural `activate_cloaking`, support/oppose resolution,
and six scoped-ID contracts. The latter now also include `token_0_203` and
`research_project_command`; all six passed the independent request/SDK/parameter
audit. `token_0_336` was not included in this positive set. Live-effect types
remained 14, and four old-world `accepted_unverified` requests remained retained.
The new controllers completed their first cycles with 314 / 377 request pairs,
no unmatched request, failure or native exception in that snapshot.

Both completed cycles subsequently produced their own revision-11 search
projections (1,224,878 / 2,023,739 bytes), independently checked at 22:41 UTC.
The first feature audit had read the envelope rather than its nested `frontier`
and encountered a partially written report; the corrected audit proved both
imports. A later shared scan budget reached worker 0 before worker 1, not a lost
import. The export audit's initial missing-summary-key assumption was also
corrected against the actual SDK-bound input. These were read-only diagnostic
corrections; their original failures and corrected results remain archived.

### 2026-10-21: Shared Colony and Starbase Actor Projections

The existing read-only object/Country projection now also handles `CColony`
and `CStarbase` in native approval and Post checks. It reuses the previously
recovered exact-build queries, rather than introducing per-Command Actions.
A Colony resolves its Planet/Ship carrier with the verified dispatch table,
secondary vptr, owner virtual function and full typed refs, and corroborates
the owner against the current Country Colony list. A Ship-carried Colony uses
Fleet owner `+0x44c`, not controller `+0x448`. A Starbase resolves its station
Ship, verifies the controller virtual target, and follows the existing Ship /
Fleet controller projection. No getter/setter is invoked by these projections.
Eight compiled instruction signatures and both variant/vtable links matched
the exact 4.5.2 ELF. The static single-reference surface is three Command shapes,
not three newly validated types.

The existing recovered-capability Manifest now declares `object_country_types`.
Old mapped manifests without the field retain only the six previously supported
types. Registration, Store exposure and Provider preparation check the actual
loaded list, so a newly recovered Colony/Starbase contract cannot be mistaken
for an executable path on an old Runtime. Native evidence is preserved while
an unsupported transport remains unavailable. Every invocation still checks
current full refs, ownership, construction, IsValid and native lifecycle gates.

Source-50 contains 13 changed source/test files relative to source-49; the SDK
fingerprint is unchanged. Linux and Windows builds each passed four CTests.
The Python run completed 371 tool tests (eight skipped), 163 execution tests
with 66 subtests, and 15 launcher tests (one skipped), plus Ruff, compilation
and diff checks. Both real Python/C++ wire tests were explicitly enabled and
passed using the new Windows fixture. Six external tool fixtures remain
unavailable. Server-side focused tests ran 69 tests successfully. The initial
test's absent-tool API expectation and an audit's missing-key assumption were
corrected without changing production semantics; original failures remain.

Before the handoff, source-49 automatically admitted
`remove_support_for_proposed_resolution_command` for actor full ref 59. The
independent seven-type source-49 audit matched its original request, parameter
hash, exact SDK Factory/VTable/size, nonconstant IsValid, destruction, frozen
date and provenance, with no errors. The shared baseline reached 101 types /
103 contracts / 545 positive candidates / 14 live-effect types. The new type
was not submitted or claimed as effect-verified.

Source-49 stopped at its STOP boundaries with 2,890 / 2,909 paired requests,
no native exception and no current-context unresolved effect. Actual progress
worlds were saved separately in `fixtures-recovery-50`; search-only projections
retained cursors 123 / 197 and were 2,020,944 / 2,808,141 bytes. Deployments
23 / 24 start fresh isolated parents/games using source-50, Runtime50 (revision
12, codec 2) and unchanged Probe43. The source/build directories still contain
`offline` in their names because they were created before deployment; that
name is not the current activation state. The 371-file audit verified the new
compilation inputs, exact library hashes, unique mappings and one ready record
per game. No old mapped module was replaced. Initial loading snapshots are
not frontier progress or proof that new Command types have become valid.

At 23:31 UTC both source-50 controllers had completed two cycles, with 694 /
707 paired requests and no unmatched request, failure or native exception.
The shared ledger reached 103 Command types / 105 contracts / 547 positive
candidates / 14 live-effect types. Both actual public Providers exposed all
105 invocation paths, with no reference-query gaps and the explicit eight-type
actor metadata. `increase_planetary_ascension_tier` automatically registered
for actor 1 through the new Colony path; `defensive_platforms_upgrade_design`
also registered for full actor ref 16777221 during the ongoing search. The two
new-type audits matched exact typed parameters, Factory/VTable/size, nonconstant
IsValid, destruction, frozen dates, original requests and provenance. Neither
new type has a new Post/effect claim. Both real frontier reports also prove
revision-11 search-history import into revision 12 without reusing historical
positive evidence. Current-process capture counters were 11,599 / 11,680 with
zero observed drops at their recorded status times; all historical losses and
four old-world unresolved requests remain retained. Available RAM was about
13.7 GiB and disk about 94 GiB; short CPU samples are not causal overhead data.

### 2026-10-22 00:27 UTC: Shared Definition Context, Offline Only

Source-50 continued without a STOP, restart or module replacement. Its existing
pipeline automatically admitted `destroy_district_command` from actor 53's
natural sample and `change_leader_assignment_command` for actor 14 from the
catalog route. The cumulative four-type source-50 audit matched each exact
parameter hash, original request/provenance, Factory/VTable/size, nonconstant
IsValid, destruction and frozen dates. These additions are native_valid, not
new execution or effect claims. At 00:27 UTC the ledger held 105 Command types /
107 contracts / 549 bound positive candidates / 14 live-effect types. Both
actual Providers exposed 107 invocation paths with no query gap. Controllers
had completed 12 cycles, with 4,472 / 4,510 paired requests and no unmatched
request, failure or native exception. Four old-world unresolved requests remain.

The next shared relation is implemented and tested, but **not deployed**.
`CColony::GetPopJob` at RVA 42386176 traverses the Colony's typed job-reference
list at offsets 0x38/0x44 and compares each CPopJob's definition pointer at 0x18.
`CPopJob::Initialize`, the typed Serializer and the existing UI Producer
corroborate the CColony backlink at 0x1b0 and CJobType parameter source. A
read-only query now joins full typed members to the current definition database,
rejecting stale/duplicate references, ambiguous definitions, wrong backlinks,
signature changes and unstable lists/fields/definitions. The existing planner
uses this context-derived domain and prunes mismatched combinations before its
candidate limit. Proofs remain specific to each complete binding hash. Existing
registration and Broker invocation checks repeat the relationship query; a
definition remaining globally valid does not authorize its use after removal
from the supplied context. No Command name or country-specific branch was added.

The all-351 offline inventory finds one currently supported static Command shape
(`set_favorite_job_command`) and 43 other definition-bearing shapes still
without this relationship proof. These are static counts, not new native
successes. Source-51 freezes exactly six Python source/test changes relative to
source-50; all C++ and SDK inputs remain identical. The 371-file archive is
staged at `controller-51-offline` only. Local regression ran 378 tool tests
(8 skips), 163 execution tests plus 66 subtests, and 15 launcher tests (1 skip),
with Ruff, compile and diff checks passing. Server regression ran 119 focused
tests (1 unavailable SDK fixture skipped). Native50 build/wire evidence is
reused because native inputs did not change, not reported as a new build.
The first focused run's duplicate test-helper name and its correction are
retained. Current-process status counters were 110,406 / 111,849 with zero
observed drops at their recorded timestamps, not a historical zero-loss claim.

### 2026-10-22: Dual Track and Native Serialization Comparison

Deployment25 starts source53 (375 verified source/SDK inputs) with distinct UNE
discovery and CoM daily-playable controllers, after preserving and safely draining
source50. Actual old worker identities were CoM and Nomad, not UNE. The CoM
progress world was preserved at 2300.11.01; UNE uses the original, hash-verified
UNE fixture. New work/evidence is under `/home/nostalgia/ogas-p2d-20261022`; all
old data remains under the original data-disk root and the same public ledger.

The online constraint path now loads actual CWTools/content/ELF rule knowledge,
54 typed current-state projections, 26 rule paths and 21 guards. Its 378-script
artifact retains one parse error as UNKNOWN. Effective DLC/Mod content, exact
ELF and SDK are bound; current objects are not taken from historical saves.
The source51 JobType/Colony context relation is included in source53. No separate
parser, Registry, Builder or Broker was introduced.

CoM compiled all 351 Watches before the first explicit step. It completed nine
all-351 daily evaluations and eight fully paired one-day advance records. Ten
Command types automatically obtained real Broker Post/accept/execute-clone and
postcondition evidence. The independent full proof re-read raw capture prefixes
and line hashes and recomputed Store verification; these mostly existing live
types are not ten new live-type promotions. The ninth step actually reached
2300.11.10, but the subsequent native read-only status timed out and the controller
exited. A later Headless read-only state request also timed out. The game was not
restarted, its writes are isolated, and the unmatched advance is not replayed.
Its last saved baseline cannot be claimed to include all subsequent effects.
The current root cause remains unresolved; SSH itself continued to work.

At the independent 06:44 UTC review, UNE was still running with 32 completed
cycles, 2,536 paired requests and no failure/uncertainty. Shared state held 114
Command types, 116 contracts, 669 bound positive candidates and 14 live-effect
types. Those are separate metrics, not 116 currently legal parameter tuples.
CoM had 2,294 paired request records and one unmatched advance record. CPU
percentages in that review use an incorrect fixed denominator across the report
scan and must not be interpreted as valid CPU measurements; RSS/count/hash
evidence is unaffected. Later reviews must use actual per-process elapsed times.

Source55 preserves exact-save, non-executable completed/pending Watch intents,
retains fresh daily parameter resolution after an acceptance intent completes,
and limits pure status timeout rechecks to three. It does not retry Post or
time advancement. Source60 additionally persists an actual native world save and
intent-only checkpoint after submissions, before each next-day step. These
follow-ups are tested **offline**, not hot-applied to the primary processes, and
cannot retroactively recover the current CoM's unsaved progress. Ordinary OGAS
LLM tool discovery, broader postconditions and a real unmet-to-ready daily
transition still require acceptance; normal gameplay readiness is not declared.

The new [serialization experiment](SERIALIZATION_NATIVE_CONSTRUCTION_4_5_2.md)
confirmed the exact 4.5.2 Reader entry and performed a bounded comparison in a
temporary, separately owned engine after checking a 6 GiB reserve against a
7 GiB expected peak. The primary mappings were untouched. Three Command types
completed byte-identical Writer/Reader/Writer round trips; two had positive
native validity on both paths. Five complex representatives were accounted for,
including the nested Buildable and four explicit unresolved/gated cases. The
temporary engine was stopped with no experimental Post or date step. New
unconstructible types unlocked, new serialized-backend Actions and new effects
are all zero; no evidence grade was inflated.

At 07:19 UTC UNE had reached 2246.02.01 with 47 completed cycles and 3,798 paired
requests, still without a failure or unpaired request. The ledger remained at
114 types / 116 contracts / 14 live types. An independent event-history diff
against pre-05:20 evidence identifies `set_favorite_job_command` as the new type:
the source51 relation is now genuinely exercised, not just statically inventoried.
The 07:26 audit matched its CoM day8 original validation/started records, exact
bindings hash, SDK Factory/VTable/size, frozen date, predicate, destruction and
planner proof. It is native_valid only; no Post or effect is claimed. The current
CoM controller is still exited/isolated, with no new loss of its preserved logs.

### 2026-10-22: Incremental Watch Engine

The current mixed deployment is `DATA/evidence/frontier-deployment-26.json`,
not the earlier source53-only snapshot. UNE remains source53/Runtime50 in
`ROOT/work/une-03`; CoM uses source69/Runtime60 in `ROOT/work/com-08`, with
independent parents, sockets, worlds and journals. The same public ledger is
shared. Source69's 378-input archive SHA-256 is
`2006b86272e70852f257342766a04168e1466fb54a5347f92dffed003e646165`.
All native inputs still match the tested native60 build; Probe43 is unchanged.
The deployment audit verified source inputs, unique mapped libraries and one
runtime-ready record per game. Repeated same-grant per-cycle session receipts
on UNE are not repeated injection or distinct authority grants.

See [Incremental Command Watches](INCREMENTAL_COMMAND_WATCH_4_5_2.md) for cache
dependencies, bounded search, intent identity, detailed benchmarks and failed
comparisons. Same frozen-world source67 comparison: old resolver plus memory
code 264.7958 s/262 validations, optimized cold 16.3688 s and warm 12.4898 s,
12 validations each, all351 and no missed baseline eligible type. It uses common
current Broker/planner/knowledge, not two complete historic installations.
The following40 daily evaluations and40 exact one-day advances averaged14.07 s
evaluation (P95 16.68 s); saves and time/status advance are separate costs.
The estimated full-loop mean21.33 s is not interchangeable with resolver speedup.

Actual read-only samples by the owning parent locate the earlier ninth-step
stall in `CShipGraphics::RenderShip`, not the Builder. Two real exact-save
recoveries were performed, without replaying uncertain Post or Step. Initial
samples lacked floating registers; NaN/infinity is not a proven cause. Existing
Headless galaxy-view setup mitigated the issue over40 source67 steps. Source67
then exited on a Python research-area mapping gap, not a native exception.
Its responsive real progress was saved at2301.01.05, SHA-256
`c1844ef4c5a2042201b05246443baa6b761d4c8b6b80a223e9a439702f049945`.
Source69 resumes exact-save intents at tick64, with no current-context pending.

Research area provenance now uses current native research state and verified
effective script definitions, rejecting disagreements. A candidate's unresolved
semantic mapping is journaled and does not terminate all other Watches. A
separate source68 pre-bind view failure was preserved: `ok view system133`
was not accepted as galaxy mode. One bounded existing Headless camera pan then
view request was actually verified with unchanged date/tick/pause/speed. Source69
includes that startup fallback, no pointer click, guessed write or display change.

At18:12 UTC CoM had35 all351 daily evaluations and35 completed step1 records,
no recovery/failure, and no drops in that process's observed range. UNE completed
38 cycles and discovered `activate_astral_action_command` from actor3; this is
native_valid, not a new effect. The ledger snapshot was115 types/117 contracts/
15 live types; historical native validity and registered contracts are not current
playable-tool counts. All old accepted-unverified GUI requests remain retained.
Source69 local regression:423 tool tests (8 skips),166 execution tests plus68
subtests,15 launcher tests (1 skip), Ruff/compile/diff passed. Server181 focused
tests (1 skip) passed; unchanged native/wire evidence is reused, not re-executed.

Independent proof already recomputed11 actual Command effects, with original
capture-prefix/line hashes and full inline-clone correlation. An unmet research
condition at tick0 became actionable after the prerequisite and was automatically
cancelled on tick1, zero READY-to-Post ticks. These are not eleven new global
live types. Source69's90-day and same-process continuation gates still require
actual completion markers. Ordinary Application/LLM realtime tools acceptance
and remaining resolver/effect/implicit-intent-epoch gaps are not declared done.

### 2026-10-23: Architect Handoff and OGAS-001

The authoritative handoff is ARCH-20261022 plus ARCH-20261023 and tasks
OGAS-001 through OGAS-009. OGAS-009 overrides the earlier blanket deferral of
body construction: OGAS-007 has a dynamic GO gate before a single body-first
pipeline is activated. No new nested layout or assignment adapters are planned.

`execution_observed` is now a terminal request/candidate tier. It uses all
existing tuple, ownership-transfer, native predicate and complete unique
Post/accepted/Execute correlation guards, without requiring attributed effects.
It releases the reservation and resolves only the matching Watch intent.
`live_verified` still requires the original attributed postcondition checks.
The existing Execute probe is a dispatch hook, not a post-return callback;
neither this tier nor an unattributed byte difference proves a semantic effect.

Generated manifests retain `native_valid` admission and expose a separate
`execution_observed` flag. Factory-built validation is explicitly labelled
`factory_image`; Reader validation has not yet replaced it. The effect-query
allowlist is no longer a validation/submission gate in automatic paths. Optional
bounded SDK-ID-prefix witnesses cannot confer validity or live promotion.
Headless destructive/irreversible test intents save and hash the frozen world
before Broker dispatch. This policy does not authorize destructive Agent intent.

The first new disposable CoM experiment uses frozen source70, Runtime60 and
Probe43, continuing the exact final source69 save and intent history. Its first
correlated `activate_cloaking` request reached `execution_observed` automatically.
This is not an effect promotion or completion of OGAS-001 acceptance. Full
per-type outcomes and the dynamic review are kept under
`ROOT/evidence/ogas-001-com-01` and `ROOT/evidence/ogas-001-outcomes-*.json`.

The joined 2026-10-23 11:05 UTC report now records40 distinct terminal observed
or effect-verified types:68 requests reached `execution_observed`, and two
requests independently reconfirmed effects for already-live types. Thirteen
requests remain accepted without sufficient unique execution correlation. One
`auto_ship_design_command` request remains indeterminate after an actual native
SIGSEGV in `CShipDesignCollection::SetAutoGenerateShipDesigns(bool)`. Its exact
build/SDK/operation contract is quarantined; its historical native-valid proof
is retained. The recovered enum domain alone did not prove the current design
collection relationship. Reader construction is not presumed to repair it.

The safe CoM continuation completed three all351 daily evaluations and three
unique step(1) operations, then saved2306.01.03 and stopped at its existing
controller boundary to free an experiment slot. No unknown Post or Step was
replayed. All84 pre-Post checkpoints and the original native crash are retained.
The English task delivery is in the shared coordination directory at
`deliveries/OGAS-001/20261023-execution-observed/`; it does not claim general
Application/LLM readiness or40 newly recovered capabilities.

### 2026-10-23: Real Writer Bodies and Reader Diagnostics

See [Body-First Command Construction](BODY_FIRST_COMMAND_CONSTRUCTION_4_5_2.md).
The exact-build opt-in Probe captures the real `CDummyServer::Post` Writer body
before native Reader reconstruction. A corrected UNE controller completed30
single-day capture steps with367 complete bodies across39 types, including14
types in the Architect's gameplay-construction-gap census. Bodies, inline
snapshots and network frames are not interchangeable. Current-process drops
were zero; all older loss counters remain preserved.

Runtime revision14 adds a frozen, explicitly armed non-submitting Reader /
Writer / optional IsValid / native destructor diagnostic on the existing Idle
lane. No raw-body Broker tool or production construction switch is enabled.
The first composition rejected31 types before Reader because the passive hook
changed the exact Creator entry prefix. Source75 resolves only its own verified
original trampoline, with build, entry, relay, handler, original-byte and
continuation checks; it does not accept arbitrary hooks. New libraries are
loaded only in a new owned process. The dynamic GO criteria, mutation and
exact pre-Post determinism remain outstanding until actual evidence is filed.

Source75 subsequently completed62 non-submitting Reader diagnostics:31 types
all re-Write byte-identically,18 have current-state positive predicates (nine
Architect gameplay-gap types), and the before/after saved gamestate is identical.
These are not new Broker contracts or exact pre-Post determinism results.
An isolated four-byte truncation test then caused a native re-Write SIGSEGV in
`CItemFactory<CBuildableBase>::Write`. Reader had returned an incomplete object;
the C++ exception boundary did not contain the fault. The safe save and all
positive/negative evidence are retained, with no Post, date step or retry.
Synthesized/untrusted bodies are NO-GO pending structural/schema safety review;
proven native-Writer captures remain a separate, restricted research route.

### Second Architect Review and OGAS-010/012

The second reviews accept OGAS-001's terminal dispatch tier and exact-contract
quarantine, request further OGAS-005 measurements, and give OGAS-007 partial GO
for native-Writer provenance. OGAS-010 supersedes the old exact-pre-Post replay
criterion; synthesis remains separately unqualified. Runtime78/revision15 fixes
Reader ordering and enforces explicit body provenance. The isolated corrected
Buildable truncation returned native false, skipped Writer and destroyed safely.
The subsequent345-body census was byte-identical; it made no Post, Step or
Ledger promotion. Full malformed matrices, mutations, divergence, overhead and
header restamping remain outstanding. The body-correlation classifier requires
an independent request Writer digest; current transport does not yet provide
that evidence, so no uncertain historical request was reclassified.

OGAS-012 is now part of the implementation order: its static predicate-family,
producer-attestation and enumerator work may run alongside OGAS-010. Its dynamic
work yields an isolated engine slot to OGAS-010. The primary future player-action
source is the explicit-country **game-logic** availability layer, not widgets,
click handlers or an observer switch. Availability supplies candidates and
reasons, not a new admission gate. The existing Broker, construction routes and
shared capability Store remain authoritative. Covered native domains supersede
CWTools as a live candidate source only after their native validation; CWTools
remains an offline/diagnostic tool. No affordance integration or dynamic purity
result is claimed by adopting this task.

### OGAS-013: Delivered Corrections and Unresolved Attribution

Runtime16 and the companion Probe now carry independent pre-Post native Writer
and Creator-input SHA-256 values over the Command token plus complete `0x41`
member block. The full `0x1f3` header is excluded, with exact lexer framing and
offline Python/C++ agreement on345 prior bodies. The production Reader policy
has no captured-provenance exception: false IsValid destroys without Writer.
This does not activate a production Reader backend.

All eight new isolated comparison requests had fresh native-valid parameters
and Broker Posts. Member digests matched8/8; differences were exclusively in
three header fields. Nevertheless, all eight remain accepted-unverified because
the raw Execute allocation is not the Creator return and acceptance precedes
Execute. No existing guard was widened, no old receipt was reclassified, and
no new live effect or Command type is claimed. The213 historical receipts,
including17 uncertain ones, were checked unchanged. See the new OGAS-010 stage
delivery and `requests/20261023-reader-execute-identity-discrepancy.md`.

The separate read-only restored-save observation confirmed the federation
null singleton's `r--p` anonymous mapping, expected vptr and const getter result
at `singleton + 0xa8`. The auto-design contract remains quarantined. The static
null-write census is informational only: one known hazard candidate, no proved
guarded cases and292 unknown gameplay types, not292 safe Commands.

OGAS-012 now uses bounded exact-ELF call-graph roots rather than the Architect's
338-row name sample. The malformed lambda seed row is dropped, not normalized.
The generated map covers239/293 scope-eligible gameplay types and56/62 gap types;
it records unresolved indirect calls, graph budgets, raw instruction evidence,
Producer field attestation and unqualified collection-loop candidates. No
predicate ABI/purity qualification, dynamic availability call or production
affordance promotion is inferred from these static counts.

Both temporary native runs are safely stopped, including their parents and
Xvfb processes. Their requests are paired and original saves/logs/failed Python
diagnostics remain intact. The completed passive collector was stopped at its
existing safe boundary as well; this stage leaves no ongoing UNE/CoM engine.
Normal Application/LLM readiness, remaining OGAS-010 acceptance and general
body-first production admission remain unfinished. The stage deliveries retain
these boundaries instead of substituting static coverage for playable tools.

### OGAS-014: Corrected Clone Chain and Staged Affordances

OGAS-014 supersedes the prior requirement that Creator-return allocation equal
Execute. The native Update makes a second Clone. Probe88 now observes that
Reader-to-Clone pair, the first dispatcher pass and its own IsValid(C) result,
without replacing the original Clone/IsValid calls or enlarging the fixed event.
The independent Writer member hashes, exact identity, uniqueness, no-reuse and
30-second guards remain. Submitted-pointer equality is never evidence.

Eight new Broker operations obtained eight complete chains and
`execution_observed`; dispatcher IsValid(C) was true8/8. No effects or new types
are claimed. All221 old receipts and25 uncertain grades stayed unchanged. The
raw sequence table and ablation are in `OGAS_014_CLONE_AND_AFFORDANCE_4_5_2.md`.

The immutable raw association map now has an explicit exclusion/signature tier:
718 Tier A functions associate with202 gameplay/54 gap types, not202 available
tools. Runtime17's opt-in Reader research lane measured only two selected native
families across two countries:128 actual calls, byte-identical saved gamestate
and unchanged random state, no Post/Step/promotion. A Reader-specific tradition
definition namespace corrected an initially refused parameter matrix. True leaf
predicates were not sufficient for full Command legality. This remains staged
research, not another admission gate or production LLM availability provider.

All temporary processes are stopped for the Architect handoff. Historical
failures, the cancelled Python-preflight startup and corrected reports remain
preserved. The closed null census/quarantine is not reopened; broader Reader,
affordance and normal Application acceptance work remains explicit.

## OGAS-002 Production Play Stage 1

The shared native implementations have moved into the execution platform;
research imports that implementation rather than production importing tools.
`NativePlayService` supplies trusted Application/Country grants, lazy current
instances, fresh native validation, controlled Broker submission and durable
request reservations. A real FleetConversationAgent made two current-instance
Posts in the isolated source101 experiment: ground-support stance reached
execution_observed, and the station-needs toggle reached live_verified. All229
old receipts were unchanged. Neither type is a new recovered or new live type.

The shared ledger snapshot reports116 promoted Command types/118 contracts,
61 types with execution evidence and15 live types. This Agent experiment grants
two actions and exercises two types, not118 current legal tools. The model's
second final narrative contradicts its successful tool receipt; preserve both
and treat structured execution evidence as authoritative.

The bounded game/parent/Xvfb were stopped. Runtime93 and Probe88 were unchanged,
loaded once; no native hot replacement or replay occurred. The separate R730
inference service now has262144 actual context tokens on the22GiB2080Ti and
20GiB3080; structured tool calling and a56037-token request passed. The earlier
two gameplay Posts used the temporary4B32K laptop model, not this later server.
See `OGAS_002_NATIVE_PLAY_STAGE1_4_5_2.md` for exact paths, Linux-parent query
limitations, uncomposed domain/economy integrations, provisional reconciliation
gap and the derived gap-ledger scheduling prototype. Do not describe this
partial stage as full OGAS-002/003 acceptance or a continuing discovery worker.

## OGAS-015 Continuous Acquisition Stage

The amended acquisition priority is implemented on the existing daily Watch,
Provider, Store and Broker. Source103 resumed the real UNE 2389 save and completed
three full 351-Watch assessments with exactly three confirmed step(1) calls.
Its audited normal handoff paired 1,421 requests, retained six accepted-unverified
rows without replay, and saved exact 2389.05.04 continuation state. Source105 is
the new isolated continuation; Runtime93/revision17 and Probe88 are unchanged.
No new native library or live Python replacement was used.

This stage adds Store-authoritative read-only receipts, separate dispatch/effect
semantics, date-independent offer identities with fresh same-parameter validation,
historical Watch/UNE and current play-root gap feedback, coarse complete input
invalidation, and selective reuse of the existing unified-platform Harness.
See `OGAS_015_CONTINUOUS_ACQUISITION_4_5_2.md` for evidence scope, failed disposable
Agent setup, tests and still-open acceptance items. Seven actual running days,
the corrected Qwen27B open-objective gameplay result, native page batching and
OGAS-004/011 remain independent work, not implied by registration or unit tests.

### OGAS-015 Amendment 2 And OGAS-016 Qualification

The next signed checkpoint is `7b6a80d616fd986433cc98b203c141fbe7f8d898`.
Source113 / Runtime113 revision18 and unchanged Probe88 are deployed only in the
new owned `acquisition-113-02` game. Its launch record under
`/home/nostalgia/ogas-p2d-20261022/evidence/` is authoritative; do not revive an
old frontier PID or assume worker identity. Source105 stopped normally after
15 complete all-351 days and 15 confirmed advances, with all 4,151 request pairs
closed. Its exact 2389.05.19 save and completed/uncertain intents were retained.

The relationship-understanding label no longer vetoes complete nonconstant
native-valid tuples. Six requested samples actually pass guarded validation and
this eligibility check, but their ambiguous/unsupported actor transports still
refuse registration. The authorization policy was not relaxed. A real legacy
array numeric-echo defect discovered during handoff was corrected at generation,
not by accepting inconsistent wire input. Startup planning failures and all
corrected tests remain preserved; none made a gameplay Post or Step.

The native constructor family experiment made 17 calls over four target types,
with 17 destructions, nine native-valid/byte-identical Writer-Reader round trips
over three types and eight current native rejections. The fifth target lacks an
integer source. No constructor trial was promoted or posted. See
`OGAS_016_NATIVE_CONSTRUCTOR_STAGE1_4_5_2.md` and the shared English delivery.

The 11:32 UTC ordinary-discovery snapshot was 119 types/121 contracts and 117
implemented public submission paths. At 12:11 UTC it was 129 types/131 contracts
and 118 implemented paths: twelve missing target-reference queries plus the old
auto-design quarantine remain unavailable. New log-tracking types must not be
presented as governance gains. At 12:10 UTC this new process had evaluated all
351 Watches on eight days, confirmed eight step(1) calls, dispatched seventeen
types and observed effects for two existing types, with no pending request at
that observation. Current legal parameters, dispatches and effects remain
separate measurements. D2/D3, general effect witnesses and production typed
constructor/Reader integration are still engineering work, not static coverage.

The subsequent bounded-observation correction distinguishes an oversized
derived report from a native failure. Both discovery and daily Watch retain the
original report and prior observations, write an explicit budget-deferral record,
and continue other work. Actual reads are bounded even if a file grows after
stat. Wrong SDK, malformed JSON and native exceptions still propagate. This is
not streaming ingestion: deferred reports remain unconsumed. The focused
regression passed 88 tests and 31 subtests. This Python correction is not loaded
in the still-running source113 parent; activate only at a normal safe handoff.

### Native Validation Incident And Isolated Continuation

The preceding health statements are historical snapshots. At 12:17:41 UTC,
source113 stopped after an unknown native validation result for
`end_senate_session_command`; it did not submit that request. Its original
started/uncertain records remain unmatched, not converted to failure or replayed.
The controller's owned game, parent and Xvfb are absent. No native crash or OOM
cause has been established. The final audit found nine complete all-351 days,
nine confirmed step(1) operations and 103 terminal local request rows: 87 dispatch
only, 16 effects over two existing types, and no current-context pending row.

`acquisition-114-01` is the new isolated continuation, using frozen Python
source114, unchanged Runtime113/Probe88, and the actual 2389.05.28 pre-test save.
The exact save predates the final known Post, so two later-than-checkpoint
operations are conservatively suppressed as pending intents; their old terminal
receipts are unchanged. The projection retains 409 intents and starts logical
tick27, without replaying the already-confirmed previous Step or importing refs.
The recovery audit and launch are under `/home/nostalgia/ogas-p2d-20261022/evidence/`.
Follow its actual bind, daily evaluation and Step journal before claiming health.

The failed type is isolated in the existing gap schedule, daily Watch and natural
sample route. All 351 Watches remain logically visible; this incident is not a
gameplay-false or successful-coverage result. Other types can continue. A small
optional exclusion on the existing natural-discovery method closes that bypass
without another Registry or queue. Windows and Linux focused regressions each
pass 89 tests; Windows also reports 31 subtests. The signed budget correction is
included in the frozen continuation. There is no new native build or hot load.

The independent `agent-date-113-03` comparison completed one confirmed day and six
Qwen27B calls, but made no native Post. Its eight instance queries did not expose
the current fleet settings needed to justify a non-redundant change; plan facts
also lacked a bound campaign. All three temporary processes are absent. This is
an observed D2/Application state-composition gap, not autonomous-play acceptance.

## OGAS-017 D2 Qualification Stage, 2026-10-24

The qualified native object query and bounded batch client are implemented and
measured in independent source117/118 engines. See
`NATIVE_OBJECT_QUERY_4_5_2.md` and shared delivery
`deliveries/OGAS-016/stage-20261024-02-native-query/` for the source, run identities,
exact save, full native responses, negative cases and comparison audit.

Fleet, Planet, Colony and Country `WriteMembers` outputs are returned as bounded
prefixes with full-size/full-hash metadata. Fleet owner/controller and Planet
controller accessors are qualified by exact native signatures. Both the native
lane and the existing `ReadOnlyWorld` consumer enforce current frozen context;
this does not grant a Command's later legality. The old relationship reader is
not retired, token rendering and Application fact composition are not complete,
and Windows-native profiles remain unqualified despite passing portable builds.

All 31 initial and 52 batch-comparison requests paired. No Command Post or Step
occurred; native save gamestate bytes agreed before/after. Four-object batches
averaged 1.183 s versus 2.738 s for separate requests on the same exact save.
No registered, dispatched or effect-verified Command count is added by this
read-only qualification. Source114 continues on its unchanged frozen code and
mapped libraries; the new temporary engines have been released.

## OGAS-019 Amendment 2 Qualification, 2026-10-25

The preceding deployment statements are historical. The continuing acquisition
instance is source124/Runtime123, not the new qualification source184. It was
not stopped, hot-patched or given a replacement library. The shared signed
checkpoint remains `7ab42827120de395fd764a2f46356d2ab4b121c4`; source184 is an
uncommitted experimental snapshot. These runbook updates follow that snapshot.

The Watch now separates a frozen read phase from serial Broker mutation. It
shares the frame, native inputs and union-path relation graph, plans all types,
validates mixed-type batches through the existing Runtime lane, and learns
recipes on the same graph. A frame change discards decisions and retries the
read phase once without retaining cursor progress. No Post is permitted inside
that phase. The Broker still re-prepares each mutation against current state.

On the same S2 save (`fb88fa61...`) with matching cursors and four candidates,
serial control183 took 1303.874 s and final optimized185 took 153.117 s. The
conservative planning total is 65.460 s; validation plus evidence/registration
is 87.340 s. All 351 Watches were evaluated. Under the Architect's unchanged
gameplay census, 136 types were checked and 57 were positive, with no lost
gameplay-positive type from run169. Raw counts of 160 checked/80 positive include
non-gameplay types and are not gameplay coverage. All actual native outcomes and
per-type status/domain results match control183. There are 564 IsValid results
and one candidate-index-exhausted result, not 565 IsValid calls. Five versus 35
explicit budget-not-started responses remain in the respective raw journals;
only authenticated non-execution is rescheduled with a new, pre-journaled ID.

Fleet-to-Ship typed Reader recovery and Ship-to-Fleet typed getter recovery were
tested on S1/S2 for country 0 and the two largest-colony AI countries. Every
decoded ship resolved and matched its Fleet backlink. The strict Fleet role
criterion remains open: 51 S2 controlled fleets are absent from their controller's
owned entries. A fresh follow-up located all 51 in their actual owner's kind-2
entries, corroborated by both native getters. Kind 1 and token 0x3157 are not
qualified. No Fleet membership edge was promoted to authority on this evidence.

The English ruling request and complete copied raw evidence are in shared
`requests/REQUEST-20261025-fleet-controlled-completeness.md` and its
`-followup-01.md` supplement. This is a reproducible acceptance conflict, not a
partial completion submission. OGAS-019/020 remain open. All temporary engines
have stopped; neither the no-Post qualification nor its tests add production
dispatch or effect counts. The full source184 local regression passed 1305
tests and 1065 subtests, with 6 external-fixture skips; both enabled Python/C++
wire tests passed. Original failures and corrected runs are retained.

## Independent Continuation, 2026-10-26

The 2026-10-25 Fleet ruling supersedes the unresolved-role boundary above.
Source187 subsequently proved the complete owned and controlled domains on
both prescribed saves for all three actors, including leased fleets. The
executor now also owns evidence-backed technical review; no further decision
is waiting for Claude. Original OGAS-019/020 acceptance conditions remain
unchanged. See `OGAS_019_020_DECISIONS_20261026.md` for the evidence and limits.

Subsequent typed-constructor qualification registered three construction-gap
types and observed two production Broker dispatches. Lifecycle, Reader,
admission-route, migration and Watch evidence remain separate from final
candidate-matrix acceptance. The all-351 Watch224 observation was 148 gameplay
types checked and 61 positive; planning was 74.507 s, validation 81.871 s and
total 157.955 s. That is a historical measured result, not proof that every
later source version has already repeated the final Watch criterion.

The ongoing matrix has completed the six sector actor/save checks and a real
market-listing setup followed by native-valid production buy instances. It is
still completing the building, resettlement, Fleet/Queue and old-generator
comparisons. The positive market setup has a real Post/Reader/Clone/Execute
chain but is not labelled an independently effect-verified receipt. Copied
raw253 archives retain 2,119 original files, including failed harness records.

Current-population reconciliation found a lifecycle distinction: five S1
PopGroup database entries omitted from the current Colony list are killed and
zero-sized according to both the native Writer and the newly saved world.
Native IsValid alone does not establish current collection membership. The
candidate service retains the Producer's current list; the database inverse
remains a diagnostic, with the S2/same-world comparison still to finish.

Source260 adds only an opt-in research query for the native nearest-shipyard
selector. It has not yet been qualified in-game or enabled in production at
this checkpoint. Linux/Windows each passed four CTests. The full Python suite
passed 1,375 tests and 1,112 subtests, with two explicitly enabled wire tests
and six other external fixtures skipped. This is not OGAS-019/020 completion.

Acquisition124 stopped itself at its disk reserve on 2026-10-26; do not report
it as continuously running. Its final Step, save and intents must be reconciled
before a normal isolated continuation. Existing matrix games are not stopped
or hot-patched for source changes. All original checkpoints and evidence remain.

## Current Evidence Boundary, 2026-10-28

The source260 and matrix-in-progress statements above are historical. Building
comparisons, original resettle279/287 lifecycle reconciliation, six-actor graph
oracles, admission-route comparisons and two canonical S1 Play offers now have
copied raw evidence and independent joins. See
`OGAS_019_020_DECISIONS_20261026.md` for identities, scope limits and the narrow
operator-approved Watch345 timing exception.

A real support audit repaired actor-owned path inference incorrectly narrowing
four qualified Fleet controller domains. Corrected domains match all six S1/S2
actor oracles, restoring actual leased-in references. Static and inter-field
restrictions remain binding. Watch383 retained all 62 positive gameplay types,
but its later bookkeeping assertion failed after the full evaluation was saved.
That failure is preserved, not renamed a native failure or successful harness.

Final Python Source399 is a two-file delta from Source344, using unchanged
Runtime289 revision45 / Probe88. Local regression passes 1,418 tests and 1,112
subtests; six external fixtures remain skipped. Watch402 is the bounded
final-source S2 qualification; its actual records determine completion. No new
Post/effect count is attributed to these read-only audits. Acquisition124
remains stopped at its disk guard: temporary qualification is not continuous
gameplay, and OGAS-019/020 completion still requires the full acceptance package.

Watch402 has now completed: 351 logical / 145 gameplay checked / 62 positive,
595 native predicates, no lost positive type versus Watch345. Planning,
validation and total are 86.136996 / 76.344885 / 165.432391 seconds; all numerical
bounds pass without an exception. Its 671 request pairs close, date and Post
count are unchanged, and the temporary processes are released. Raw406 and the
independent raw comparison404 preserve the final Source399 qualification.
