# Native FTL research and integration record

Status: IN PROGRESS. This is an engineering record, not acceptance of full FTL
navigation or special-movement execution. Production/campaign configuration is
unchanged. No model-facing action candidate cursor has been added.

## Source and evidence identity

- ELF build: `121ecb516cbc5f1d39917fbcc36620534384e2c2` (Stellaris 4.5.2 Linux).
- ELF SHA-256: `1c4c79a0ef8af7b984b797606373eb68b60fe421e4ef54c20e12e4a9398ba86b`.
- Local evidence: `.runtime-evidence/phase2-4.5.2-20261021-01/ftl-20261111/`.
- Server root: `/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021`.
- Disassembly: server `evidence/ftl-native-20261111-01` through `-05`, with
  SHA-pinned collectors, complete per-function assembly and manifests. Archives
  and failed collection/build/test attempts remain in the local evidence folder.
- New research is based on the actual binary, not general Stellaris mechanics
  or a replacement OGAS pathfinder.

## Recovered native chain

| Function | RVA | Evidence/use |
| --- | --- | --- |
| `CFleetPath` typed constructor | `0x2988540` | Calls the fleet's native movement settings and native path creation. |
| `CFleetPath::Create` | `0x29880d0` | Native route construction, not a save-derived hyperlane graph. |
| `CFleetPath` non-deleting destructor | `0x29936a0` | Releases owned nodes; the wrapper owns the stack value. |
| `CFleetPath::CalcEstimatedDays` | `0x2988830` | Native fixed-point day estimate; optional array records time BEFORE each node. |
| `CFleetPath::HasAccess` | `0x2989a30` | Fleet-specific native route-access predicate. Empty-path truth is not reachability. |
| `CGalacticObject::CalcFTLPointWith` | `0x260d110` | Native destination coordinate construction; no guessed coordinates. |
| `CBypass::CanBeUsedInPathfind` | `0x2279940` | Actual actor-dependent bypass predicate and actual definition key. |
| `CJumpDriveFleetOrder` constructor | `0x29d0160` | Typed target-system order, 40-byte value. |
| Jump fleet readiness / target possibility | `0x29d08d0` / `0x29a1fa0` | Includes native fleet restrictions; evaluated separately from queue validity. |
| `CQueueFleetOrderCommand` constructor / IsValid | `0x22e0110` / `0x22e0330` | UI construction uses cloned owning order and queue mode 2. |
| Queue value destructor | `0x22e0210` | Destroys the owned order clone on the non-submitting query path. |
| Catapult source selection | `0x29ce040` | Native lookup in the fleet's current system for the actor. |
| `CQuantumCatapultFleetOrder` constructor | `0x29ce200` | Typed mega-structure reference plus native galactic coordinate, 184-byte value. |
| Catapult readiness / target possibility | `0x29ce700` / `0x29a2e60` | Evaluated with native reason strings and queue IsValid. |
| Catapult value destructor | `0x1a7a460` | Non-deleting destructor, distinct from deleting destructor `0x29e3950`. |
| Queue Command Execute | `0x22e0290` | Calls ClearOrders as selected by queue mode, then AddOrder (`0x2926b30`); it is not called directly by OGAS. |
| Jump Start / Tick / Finish | `0x29d0380` / `0x29d04b0` / `0x29d05f0` | Native order progression. Finish sets ship cooldown and invokes OnAction. |
| Catapult Start / Tick / Teleport / Finish | `0x29ce860` / `0x29cedc0` / `0x29cef60` / `0x29cf2e0` | Native RNG, windup, landing and per-ship/per-fleet OnAction chain. |

Important semantic findings:

- Native path nodes are coordinate points, not simply distinct system hops.
  The same system can occur consecutively. The model projection labels these
  transitions `within_system` rather than inventing additional hyperlane jumps.
- Native method 2 is the `jump_count` sentinel, NOT evidence of a jump-drive order.
- Automatic fleet path construction and explicitly activated jump/catapult orders
  are different mechanisms. The wrapper does not combine them into a fabricated
  optimal route.
- `CFleet::CalcJumpDriveCooldown` (`0x292f7a0`) takes the maximum of ships'
  `CalcDaysOfJumpDriveCooldown`; the no-cooldown sentinel is negative. No guessed
  fixed cooldown duration or combat multiplier is published.
- Catapult constructor field `+0x68` is passed to `FindAllSystemsWithinRadius`
  after native min/max-radius calculations. Its raw value stays in the backend
  audit; the model receives unquantified arrival uncertainty until the full
  destination/scatter semantics are qualified.
- Native source lookup returns a class Null Object. `ReferenceForPdxObject`
  can return an engaged optional containing `UINT32_MAX`; this must not be
  mistaken for a usable catapult. The bug found in the second fixture was fixed.

## Implemented interface and safety

`native_navigation.cpp` adds a build/signature-qualified, research-only query on
the existing actor-bound object-query/session lane. It checks current object
generations, fleet controller, origin, target, world/runtime/date and paused
state. A path contains at most 4096 points. RAII destroys native path storage,
stack orders and queue-owned clones. This code does not call Post.

`NativeRuntimeClient.inspect_native_navigation` strictly decodes the result and
rejects identity/frame/contract mismatches. The application exposes
`inspect_fleet_navigation(fleet_id, destination_system_id)` only to roles already
authorized for `move_fleet`, using the existing frozen query window. There is no
offset, continuation, candidate scan or execution handle in this tool. Older
Runtimes return a capability gap, not a fabricated hyperlane fallback.

The semantic projection excludes SDK fingerprints, runtime pointers and raw
unqualified scatter fields. Complete results remain in the backend audit. A
native-positive movement predicate is NOT an executable offer or permission;
`execution_authorized` remains false. PlanBook, Scheduler and Broker are unchanged.

## Verified experiments

All fixtures are independent copies; no original campaign save is overwritten.
The first two failures remain preserved: wrong recovered command name, followed
by the Null Object/sentinel contract rejection. Neither issued a Post or Step.

| Fixture | Result |
| --- | --- |
| `ftl-query-20261111-03` | 5 successfully decoded native queries; one ordinary route, repeated stationary-fleet negative cases. Before/after gamestate hashes equal; zero Posts/Steps. Game and Xvfb identities independently confirmed absent. |
| `ftl-query-20261111-04` | 11 decoded queries across actor 0 and actor 11. Native adjacent and multi-hop routes; 2 separate advanced fleets passed all three jump predicates. Unreachable targets and no-drive/no-catapult reasons preserved. Before/after gamestate hashes equal; zero Posts/Steps; exact process identities exited. |
| `ftl-query-20261111-05` | 48 decoded late-S2 queries. 26 routes actually contain native `relay_bypass` points; 4 jump and 10 catapult fleet/target combinations pass their complete native predicates. Two catapult sources belong to actors 0 and 16777221. Zero Posts/Steps; identical before/after gamestate; both owned process identities absent. |

Fixture 04 includes a five-point native route to system 382 with an estimated
106.34968 days. This is a native estimate, not observed arrival time.

Public archive SHA-256:

- Fixture 03: `995641881dad30756826a49a5a96bbdac6814fa77a110a09fa5389967384e426`.
- Fixture 04: `fc23e4b34dd269fbfb1ac63b62977bf3f730a82696b03419fe023197a1b8d1ad`.
- Fixture 05: `47127200ff788f62d508936c9606840ea2607d71c4021d62b24049ff1d8ed53b`.

The late S2 fixture `market-236-s2-01/saves/scenario-baseline-f66dd240/autosave_2389.08.16.sav`
has SHA-256 `f59c96044569f0286db32798c44fa8b54c1c6cb3cabe656be5c2e67dd053cffa`.
Its save census found active gateway, wormhole, relay and catapult objects, but
all four L-gates inactive. Save presence alone is not native usability or execution
proof. Fixture 05's before/after gamestate digest is
`2d45aefb4f1a96c4d284612a35e409c1b939711d89e8c192c132c30fb6fd5203`.
The native pathfinder did not choose gateway/wormhole/L-gate paths in this matrix;
those modes are not counted as dynamically qualified. The catapult-positive
queries used current sources 564 and 100663890. Positive predicates are not
evidence that a catapult order was executed or that the target system is the
actual eventual landing system.

## Definition cross-check

The exact installed `common/bypass/00_bypasses.txt` has SHA-256
`78cae6b877f37174b3207b21af644836e67ef87b73b14cc291214141f5e063b3`.
It independently confirms the distinction between automatic and active movement:

- Gateway: native pathfinding, activation and technology conditions, border and
  hostile-presence checks. The wrapper does not replace those checks.
- Wormhole: pathfinding with exploration and stabilization prerequisites;
  one-to-one connections, not all-to-all links.
- L-gate: scripted node/nexus topology and global activation conditions, not a
  generic clique. All four objects in this late fixture are inactive.
- Hyper relay: native `hyper_relay` connection type with access/hostility rules.
- Quantum catapult: `is_pathfind = no`; target selection is an active order.
- Shroud tunnel: `uses_action = yes` despite `is_pathfind = yes`. The existence
  of a bypass definition alone is insufficient to grant automatic navigation.

These are definition facts for this installed build, not a second OGAS rules
engine, current actor eligibility, or proof of dynamic execution. No console
activation effect or event has been used to manufacture an L-gate positive.

## Broker execution qualification attempt

`ftl-execution-20261112-01` loaded another independent copy of the late fixture.
It rediscovered a current native route for controlled construction fleet 649
from system 413 to non-adjacent system 1, including hyper relays. It submitted a
typed `PreparedAction` to the existing `ExecutionBroker`, with actor/risk grants,
exact save/world/runtime checks and a second fresh native route check in the
candidate validator. No low-level Execute call or direct Post bypass was used.

The Broker rejected BEFORE POST because the existing 4.5.2 compiled
`move_fleet.v1` manifest is `build_validation_pending`. This is the deliberate
build-wide qualification override in `versions/stellaris_4_5_2.cpp`, not a failed
native movement predicate. Its C++ implementation contains native point
construction, but that does not grant production execution. The already promoted
SDK Provider's adjacent-hyperlane movement is a separate existing contract and
is not shown broken by this result.

The identical Broker request returned the same cached rejection. There was no
Post, no Step and no arrival test. The experiment saved and stopped normally;
game 3168453/start45168069 and Xvfb 3168442/start45167925 were independently
confirmed absent. Raw receipt, typed intent, manifest, fleet records and stopped
save references are preserved. Public archive SHA-256:
`949dd3e6b0f648c4e96c7b9257d7d7e0297e6f030b9e755ef4a4925faf10f254`.

Do not remove the global override to make this test pass. Non-adjacent movement
and active orders need current-target construction and qualification through the
existing native Provider contract. `CQueueFleetOrderCommand` owns a polymorphic
order clone: treating it as an ordinary persisted object reference or a raw
pointer parameter would violate the recovered lifecycle. This is implementation
work still outstanding, not a reason to bypass the Broker or request that the
operator lower acceptance requirements.

## Regression results

### Actual relay movement through the existing Provider

`ftl-execution-20261112-02` used a fresh, independent S2 load and the existing
NativeDomainProvider/ExecutionBroker contract. Fresh index 23 resolved precisely
to actor 0, fleet 649, origin 413, target 110. This index is test fixture evidence,
not a persisted mapping or an application targeting algorithm.

One Broker request produced one native Post, correlated Session acceptance and
ExecuteSync. The identical Broker request returned its cached receipt. The
receipt remains `execution_observed` / `dispatched`, with no automatic movement
effect promotion. Subsequent saved state independently proves the effect:

- The newly installed order targets system 110. Its native path contains
  `jump_bypass` nodes through relay objects 360 and 137.
- Three journaled Steps of 1, 10 and 20 days advanced 31 days. The final fleet's
  movement-manager coordinate is in system 110 and `last_ftl_jump` records
  413 -> 110, `jump_bypass`, bypass 360 -> 137.
- This proves arrival in the destination SYSTEM, not completion of its final
  in-system leg. The order remains active and the fleet is in `move_system`.
  The earlier 54.41947-day native estimate describes the full route, so it must
  not be compared with system-entry time as an estimate error.
- The isolated save is `work/ftl07/saves/execution-stop-24faedc6/`
  `autosave_2389.09.17.sav`, SHA-256
  `32c676633bc9b60600e1b2185085ee95f83cf79a7eab2924e4c7125063a661563`.
  Game 3184297/start45276313 and Xvfb 3184268/start45276099 are independently
  confirmed absent. No campaign state or historical receipt was changed.

The complete public archive includes the original command capture, ordered Step
journals, request history and native receipts. SHA-256:
`320b37c56e6fdef7b1e02df7904747cfe543239e6a8ed5d24bfab9256284537d`.
The initial archive helper used the wrong manifest filename; its read-only
failure is retained, and the corrected audit reads `session.json`.

### Direct semantic movement implementation and live qualification

Source07 adds a versioned exact-target selector to the existing native-domain
validation/submission lane. It supplies full fleet/destination references to the
same native point constructor and command Builder, without scanning the adjacent
domain or accepting supplied coordinates. Native IsValid, controller checks,
paused grant, current world/date, full identity equality, ownership transfer,
capture correlation and durable Provider/Broker receipts are retained.

The application uses this only when the current catalog declares
`native_movement_target_version=1`. Older runtimes retain their bounded sorted
selector, not a model paging interface. Provider prepare and execution-time
revalidation use the same semantic target; the internal index 0 is not an
enumeration lookup. The selector and resolved coordinates are both bound into
the candidate identity, so a changed target or origin cannot reuse a prior offer.
Ordinary movement remains distinct from active jump/catapult orders.

Local direct-path regression: 820 tests and 252 subtests passed; additional
Harness/role-tool regression: 32 tests and 10 subtests passed. Linux Native build
and six CTests passed; the typed-constructor ABI test remains skipped. Initial
Linux Python regression had 818 passes and two missing-file failures because
the source archive omitted Windows build scripts and an `.example` file. Three
unchanged test assets were copied with verified hashes; the two affected tests
then passed. One intermediate retry still lacked the second script and remains
preserved. This is 820 unique Linux tests passing across the original run and
targeted retries, not a claim of a clean single full run. No loaded Runtime was
replaced.

`ftl-execution-20261112-03` independently loaded the same original S2 fixture
using source07 and Runtime SHA-256
`07704906a5ed0d5fb0868d6df9acd59a0454d7cb0aa6b8520168fbe08472062f`.
The target was fleet 649, origin 413, NON-adjacent destination 1. Fresh direct
Provider preparation returned `controlled_fleet_semantic_target`, without an
enumeration scan or previously recorded candidate index.

- Foreign actor 1 and a wrong-generation fleet reference were rejected with
  `fleet_movement_context_changed`. Same-origin movement was rejected with
  `native_movement_current_or_unresolved_origin`. These are pre-construction
  identity/domain rejections, not claims of three native IsValid=false results.
- Current target construction and execution-time revalidation produced one
  Broker Post, Session acceptance and ExecuteSync. Repeating the same Broker
  request returned the cached receipt; no second Post occurred.
- Five exact, paused-confirmed Steps of 1, 10, 20, 30 and 30 days advanced 91
  days. Final state places the fleet in system 1 with its movement order cleared.
  Its final jump was 327 -> 1, `jump_bypass`, relay 369 -> 392.
- Broker still records `dispatched`, not automatic effect verification. Arrival
  and order completion are independently demonstrated by saved-state evidence;
  historical receipts were not rewritten.
- Stop save: `work/ftl08/saves/execution-stop-ce68f5df/`
  `autosave_2389.11.17.sav`, SHA-256
  `62dda34986b28160558b5d9e99d27020ddbde6be7ccf67f0fc0be3631bb41be9`.
  Game 3269849/start45849363 and Xvfb 3269808/start45849172 were independently
  confirmed absent after normal stop. Production campaign and original fixture
  remain unchanged.

Public archive SHA-256:
`7e1124d482523b78881558a0d588451812259c9431ae6fd3d99ba8ea59427d47`.
`research/audit_ftl_movement.py` independently validates both movement archives,
including exact requested Step deltas, game process identity, no Step replay,
paused boundaries, receipt/capture correlation, target-system identity and
whether the final order cleared. The audit makes no native calls.

This qualifies the direct Provider -> Broker ordinary movement path in this
fixture. It does not claim a live LLM -> PlanBook -> Scheduler run, active jump
or catapult execution, or positive gateway/wormhole/L-gate route coverage.

- Harness and native client: 341 passed, 57 subtests passed.
- Execution and campaign-route regression: 730 passed, 239 subtests passed.
  The first run retained a stale test that expected model-side offset pagination;
  the test now checks the semantic target interface and explicit offset rejection.
- Linux focused query/application tests: 46 passed.
- Linux Native CTest: 6 passed, 1 typed-constructor ABI test skipped. The skip is
  not counted as native ABI acceptance.
- Scoped Ruff and diff whitespace checks passed.
- Final focused projection/client/Harness/Application regression: 48 passed.
- `research/audit_ftl_navigation.py` independently replayed all 64 successful
  raw query records from fixtures 03/04/05 through the final strict decoder and
  semantic projection. It checked archive counts, stable worlds/dates, original
  save equality, zero Posts/Steps and absence of candidate paging. This offline
  replay makes zero native calls and is not an additional live experiment.

## Remaining acceptance work

1. Positive/negative native route matrices for gateway, wormhole and L-gate;
   expand the now-positive hyper-relay cases with permissions/disabled links.
2. Expand positive catapult source/target cases with scattering and execution;
   jump cooldown/range and post-jump combat-state matrices.
3. Production read-grant qualification. Current navigation is research-only.
4. Owned polymorphic special-order construction through existing
   Provider/Recipe/Broker contracts. Non-adjacent ordinary semantic movement is
   now implemented and live-qualified above; the legacy indexed enumerator
   remains unchanged. CQueueFleetOrderCommand's existing SDK metadata confirms
   a safe factory lifecycle, but its owning `fleet_order` field is unresolved.
   A borrowed order pointer or scalar-field recipe is not a valid substitute
   for the recovered typed-order -> owned clone -> queue-command lifecycle.
5. Actual special-order Broker Posts, resulting cooldown/combat/scatter effects,
   live application-offer/PlanBook/Scheduler integration and cross-date/reload
   tests. Ordinary relay movement has two one-Post fixtures and cached-repeat
   proof, with full order completion in the non-adjacent fixture.
6. Strategic integration of native route evidence, risk and multi-fleet timing.
   The existing save-based strategic graph remains explicitly hyperlane-only.

Full FTL execution is NOT accepted by these query results or offline tests.

## Active FTL continuation: 2026-11-12/13

This section supersedes the active-order and wormhole gaps above only to the
extent explicitly demonstrated below. The production campaign was not resumed.
All experiments use independent directories and retain their original saves.

### Owned orders and semantic targets

The existing Native Producer/Provider/Broker path now accepts explicit jump or
catapult mode, current fleet full reference and destination system. It does not
enumerate a historical candidate index. Exact-build signatures qualify the
typed order constructors, Clone and destructors. A native heap clone is owned
by the typed CQueueFleetOrderCommand; borrowed stack storage never escapes into
the submission queue. Existing submission ownership transfer remains intact.
Fleet mobility, actor/control identity, world/date binding and fresh native
IsValid are checked before submission. The native station-positive catapult
case is not advertised as a mobile-fleet operation.

Two real pre-submission failures were repaired without replaying them:

- active01 failed while collecting an actor-bound effect snapshot, before Post.
  The original unknown receipt remains unchanged. The Provider now separates
  failures before submission starts from indeterminate submission failures.
- active02 found a valid typed selector but the queue family was absent from
  shared Producer registration required by ResearchSession. Registration now
  uses qualified queue metadata and signatures; the indexed fallback explicitly
  requires a semantic target instead of borrowing an unrelated candidate.

### Quantum catapult: isolated execution observed

`ftl-active-20261112-04` continued the exact stopped active03 save, without
repeating its relocation or jump. Fleet 649, country 0, used source structure
564 in system 199 and requested system 110. One Broker request produced Post,
Session acceptance, ExecuteSync and ownership transfer. Repeating that request
returned the identical cached receipt, with no second Post.

Raw saves show `quantum_catapult_order`, approach to the structure, then a
`quantum_catapult_windup_order` with a computed 22.5-day windup. Native selected
actual_target 110. At 61 and 91 advanced days the fleet was in system 110 with
an empty order and idle movement. Five exact paused-confirmed Steps advanced
1, 10, 20, 30 and 30 days. This is an independently observed isolated effect,
not an automatic Broker effect promotion or a model-directed gameplay run.
The stale `last_ftl_jump` field is not used as catapult evidence. Scattering
distribution, other actual targets and combat modifiers remain unqualified.

- Public archive: `ftl-active-20261112-04-public.tar.gz`, SHA-256
  `a9d234fa162c858d4eb752b6799f2bdc259d565e811f9e82ede10a9808e96900`.
- Local independent replay: `active-independent04-effects.json` under the
  `ftl-20261111` evidence directory. No native calls or writes during replay.
- Stop save: `work/ftl12/saves/active-stop-c9d1516d/`
  `autosave_2390.01.17.sav`, SHA-256
  `e1d7ba9e5fcdc1716b04c5f5b7a6dc9db5c9dd52e686ddd1e36fbb4d1f30f061`.
- Game 4088567/start51330583 and Xvfb 4088562/start51330546 were independently
  confirmed absent after normal stop.

### Jump, routes and remaining qualification

active03 installed a real `jumpdrive_order` on fleet 58 for country 11, target
9. The order later cleared without arrival or cooldown while the original AI
still controlled that country. This is dispatch, NOT successful jump execution;
AI cancellation is a hypothesis, not a proven cause. The same experiment's
ordinary relocation of fleet 649 reached system 199. Its follow-up stopped on
a stale ResearchSession date in the experiment driver, before catapult Post.
The driver now reads the actual post-Step date and verifies identity and the
exact requested date delta before refreshing the session.

active02 collected 48 real read-only route results, including 22 routes with
wormhole edges and 35 with relay edges (overlapping sets). Positive route
queries do not establish traversal. The original S2 L-gates are inactive.
Gateway, wormhole and L-gate traversal fixtures remain pending. No unlock is
implied by recovering an edge or by the presence of a gate object.

Native route/access/time evidence is exposed to the existing role-filtered
Harness for one fleet or an explicit group of at most eight fleets. Group
timing is computed only when every route has known access and travel time;
it is an estimate, not a simultaneous-arrival or combat guarantee. The legacy
save-based OperationPlanner remains hyperlane-only. Production read-grant
qualification, live PlanBook/Scheduler acceptance, reload/cross-date special
order tests, risk and combat effects remain open.

Source11 additionally reads qualified CFleet::CalcJumpDriveCooldown at
0x292f7a0. Negative sentinel means no active ship cooldown; zero remains an
active zero-day value. Unknown signatures do not produce invented values.
Controlled-jump cooldown is now live-qualified as described below, rather
than inferred from the offline tests.

### Regressions and frozen sources

- Source10: Linux 828 tests passed; Native CTest 6 passed, typed-constructor
  ABI test skipped. Runtime SHA-256
  `656ad2d970972a2608d032bbbc539bae34002490dbeff628a8efd1d5b83a32da`.
- Source11: Linux 836 tests passed in 27.52 seconds; Native CTest 6 passed,
  typed-constructor ABI test skipped. Local cooldown/navigation 57 passed.
  Runtime SHA-256
  `b35d1cfa04a4bd16c0da5916fc6ea83c318d06a7ebb8d7f3b590bf0317caacff`.
- Frozen source11 archive SHA-256
  `b83f4ce6d69f3143a0029393d144d0235db718873fc9b2f20fb6cb0f852d0b38`.
- The independent audit enhancement and this documentation update postdate
  that frozen source. They do not change the runtime already loaded by a game.

active05 failed before ResearchSession binding because Headless console
dispatch is case-sensitive (`Play`, not `play`); zero Posts/Steps occurred.
The failure is preserved. active06 was subsequently launched as the isolated
controlled-country jump fixture. Its last available local observation showed
loading; after the session interruption, SSH transport timed out twice while
Tailscale DERP ping still responded. Its current completion/exit state is
UNVERIFIED at that interruption checkpoint. Native system SSH subsequently
recovered access; no launch or Post was replayed.

### Controlled jump: independent arrival and cooldown proof

At 2026-11-13T13:50Z the new read verified that active06 had completed normally
and both game 4102416/start51419309 and Xvfb 4102393/start51419277 were absent.
The isolated fixture used native `Play 11`, then verified country 11 and
HumanAI disabled before binding. This is test setup, not a movement action.

One Broker jump request moved fleet 58 from system 101 to system 9. Raw saved
states show order installation, then arrival and empty order after 14 advanced
days. Five exact Steps of 1, 10, 3, 1 and 30 advanced 45 days. Current native
cooldown observations after arrival were 200, 199 and 169 days; fleet readiness
and combined availability were false. Queue-command IsValid alone remained
true, demonstrating why the separate current fleet readiness gate is required.
The cached repeat matched the original receipt without a second Post.

- Public archive SHA-256:
  `d92a05701f4c34697d9d98bf71ed014320ca5955f812c42dac1dd34059bd1097`.
- Independent replay: `active-independent06-cooldown.json`.
- Stop save: `work/ftl14/saves/active-stop-73792977/`
  `autosave_2389.10.01.sav`, SHA-256
  `acbdc2a8f9c2ce24e6039fcf04bd7726e8f073bb84ffd487a5af3c61a194ada3`.

This qualifies one controlled jump execution, arrival and cooldown case. It
does not retroactively convert active03's failed arrival into a success or
prove its cancellation cause. Broker receipts remain dispatched; independent
effect evidence is recorded separately. Combat effects and cooldown expiry
remain unqualified. The prepared bypass fixture was launched only after these
exit checks, in a separate original-save instance; its results are pending.

### Bypass fixture qualification and negative cases

active07 used native vanilla `Event distar.11000` plus the archived activation
effect to construct an isolated L-cluster fixture. Original S2 and the campaign
were untouched. It stopped before any movement Post because the experiment's
substring flag lookup confused `lcluster1b` with `lcluster1`. Exact scalar lookup
corrected this test-driver defect. Native setup replies, raw before/after saves
and the failed run remain retained; no event was replayed.

active08 resumed that exact stopped fixture. It made two ordinary relocation
Posts and 22 exact 30-day Steps (660 days), reaching system 162 and then 98,
with orders cleared. It did NOT submit gateway/wormhole/L-gate movement when
the required channel was absent from the current native route:

- Immediately after loading the unlocked fixture, 413 -> 595 had no path.
  Raw HasAccess returned true for an empty path; the model projection correctly
  suppresses this as an access claim. Active bypass objects are insufficient
  proof that a fleet has a usable route.
- The later native 162 -> 168 route used L-gate/relay edges, not gateway.
  Country 0's saved technology text lacks `tech_gateway_activation`; the
  vanilla gateway definition explicitly requires it. This is evidence for a
  prerequisite-negative fixture, not an OGAS mandate to force a gateway path.
- The later native 98 -> 375 route also selected L-gate/relay rather than the
  wormhole. Country 0 has wormhole technology, but that alone does not prove
  exploration or current use rights for this wormhole. No wormhole Post was
  forced. The original actor-13 positive route is a separate controlled test.

The initial relocation estimate was 671.19348 native game days; its completion
was observed by 450 advanced days (30-day sampling). The next estimate was
178.1778 days; completion was observed by 210 days. These are point-in-time
native estimates, not deadlines or synchronized-arrival guarantees.

active08 archive SHA-256:
`225118c7c3689ff294b4e04a21a29209aac73617672ccbef7cbd5f38190be339`.
Stop save SHA-256:
`1e5263d6437799e9ffabe683832aa2dd1145e630b79a7b92d9606d92d8ceb1b7`.
Both game 570092/start55882341 and Xvfb 570090/start55882310 were independently
confirmed absent before the next fixture. active07's zero-Post failure archive
SHA-256 is `67008200e32708b5e14855fcf56386c3bff75d248901dc6bbeaf20bfd4b6e3d5`.

The independent bypass audit requires a current native route with accessible,
active, pathfind-usable channel evidence AND a new saved `jump_bypass` record
whose two references resolve to the required bypass type, followed by target
arrival and order clearance. Stale last-jump records, route-only positives,
sentinel references and incomplete movement do not count. Its first test run
exposed a quoted/unquoted scalar parsing mistake, now fixed using the existing
bare-scalar parser; the failed XML is retained. Final focused regression:
108 tests and 3 subtests passed; scoped Ruff passed. Runtime source11 is
unchanged by these experiment/audit fixes.

### Gateway execution and remaining bypass checks (2026-11-13)

active09 advanced the unlocked L-gate fixture by one journaled day. The same
413 -> 595 native query still returned no path; zero movement Posts occurred.
A delay alone did not resolve this negative fixture.

active10 branched from active08's actual stopped relocation checkpoint at 162.
The pre-query selected relay/L-gate edges. This isolated branch then used the
vanilla `give_technology` effect to grant `tech_gateway_activation`, followed
by one journaled day. This is explicit fixture preparation, not autonomous
research or a change to the production campaign. The next native 162 -> 168
route used gateway references 4 -> 5, with estimated travel time 41.54757 days.
One Broker submission reached Session/ExecuteSync; its cached repeat did not
Post again. After two 30-day Steps the fleet was at 168 with an empty order and
a new saved gateway `jump_bypass` record. `active-independent10.json` verifies
this traversal independently; the historical dispatched receipt is unchanged.

- Global journal total: 3 Steps / 61 days, including fixture preparation.
- Public archive: `active10-public.tar.gz`, SHA-256
  `bd9f409df5b1fefbdab95493e5c0eab4c23c39234eb6a58b9d7b28841988c5cf`.
- Game 608777/start56008085 and Xvfb 608769/start56008033 were independently
  confirmed absent before launching the next isolated test.

active11 used the original S2 fixture, actor 13 and fleet 16778879, without
scripted unlocks or technology grants. The remote experiment reports wormhole
arrival, one receipt and five confirmed Step journals. Export verified game
615258/start56050198 and Xvfb 615256/start56050167 absent. Its local archive
transfer was interrupted before data arrived: independent saved-transit audit
is pending, so the experiment's success flag is not yet independent acceptance.

active12 was invoked after these exit checks, resuming active07's exact stopped
L-cluster fixture. It adds an explicit vanilla destination-survey precondition
and one settlement day; it may submit only if the current native route actually
uses an L-gate. SSH failed during this run. Completion, save and process exit
must be read back after recovery; neither launch nor the driver's finally block
proves successful cleanup. No launch or game operation was replayed.

### Catapult randomness: script parameters and native selection

The operator requested investigation of the vanilla scripting layer, without
requiring prediction of the final random destination. The installed 4.5.2 files
do contain catapult parameters. In
`common/megastructures/13_quantum_catapult.txt`, stages 1/2/3 specify
`catapult_spread_base` of 50/35/25 and `catapult_range_base` of 300/450/750.
These are definition inputs, not per-system landing probabilities. Other
definitions, including the Dyson gun, use their own values. Live modifiers
must still be evaluated by the native game.

Exact ELF evidence separates geometry from randomness:

1. `CQuantumCatapultFleetOrder` constructor at `0x29ce200` obtains distance,
   calls `NCatapult::CalcSpread`, uses fixed-point tangent arithmetic and
   clamps the radius with `CATAPULT_MIN_RADIUS` / `CATAPULT_MAX_RADIUS`.
   It calls `NUtil::FindAllSystemsWithinRadius` at `0x268f980`, stores the
   resulting reference array and removes the source system. The helper's
   detailed eligibility filters still require inspection before reproducing
   the complete domain in OGAS.
2. `StartOrder` at `0x29ce860` takes a game RNG seed, constructs `CCrudeRandom`,
   obtains `GetUInt32()` and selects `random_value % candidate_count`.
   It writes the chosen reference to order offset `+0xb0` before creating the
   approach suborder. There is no distance-weighted selection in this observed
   selection block. This is selection among system entries, not a uniform
   draw over continuous galactic coordinates.
3. Exact probabilities are not yet qualified. Interpreting this as approximately
   equal probability per entry assumes the RNG's output distribution and a
   complete, unique candidate array; modulo reduction need not be perfectly
   unbiased. No RNG prediction, repeated sampling, or probability table has
   been added to production.

The successful active04 catapult case had saved `targets={110}` and
`actual_target=110`. It proves execution of a single-candidate case, not a
multi-target probability distribution. In that case the current native query
returned radius raw 1383688 (scale 100000), exactly matching the installed
order's saved radius 13.83688. The local application projection now presents
that native search-circle radius with galactic-coordinate units, rather than
dropping it as raw technical metadata. Unknown radius remains null; arrival
uncertainty remains unquantified. No fabricated probability or guaranteed
destination is supplied.

Read-only collection completed remotely at
`evidence/ftl-catapult-randomness-20261113-01/`: nine matching vanilla files,
line-numbered excerpts, file hashes and constructor/StartOrder/Finish/spread/
radius-helper/RNG disassembly. Its first download failed with a connection
closure and is retained as a transport failure, not a missing game rule.

Final local targeted regression after the radius projection and bypass audit:
116 tests and 4 subtests passed (`final-navigation02.xml`). This local projection
does not hot-replace frozen source11 in any running instance.

Remaining integration limits are explicit: Broker dispatch and independent
arrival evidence are separate; automatic later effect promotion, cooldown
expiry, combat consequences, multi-target catapult statistics and full
LLM -> PlanBook -> Scheduler special-FTL acceptance remain unqualified. The
legacy `OperationPlanner` is still hyperlane-based; the current native route
tool supplies richer planning observations but is not proof of replacing
every legacy planner path. Gateway success does not by itself prove L-gate
or arbitrary actor access. No completed full-FTL acceptance is claimed here.

### Transport recovery and independently accepted bypass results

SSH recovered on 2026-11-13. Read-back at 15:20:25Z verified the exact recorded
game and Xvfb identities for existing ftl10 through ftl20 sessions absent, and
recomputed both latest stopped-save hashes. No launch, console effect, Native
query, Post or Step was repeated during recovery. The failed zero-byte local
download and transport log remain preserved. The three remote archives were
downloaded under their original filenames and hash-checked.

The following results supersede the pending active11/active12 audit status:

| Experiment | Controlled route | Native estimate | Confirmed advancement | Independent evidence |
| --- | --- | --- | --- | --- |
| active11 / wormhole | actor 13, fleet 16778879, 98 -> 375 | 45.29322 days | 91 days / 5 Steps | New wormhole transit, target reached, order cleared |
| active12 / L-gate | actor 0, fleet 649, 413 -> 595 | 16.51509 days | 1 fixture day + 30 travel days / 2 Steps | New L-gate transit, target reached, order cleared |

Each experiment has one submitted Broker intent, current native IsValid,
Session acceptance, ExecuteSync and ownership transfer evidence. Cached receipt
repetition is identical and does not create a second history entry. Both use
the same frozen source11 Runtime; no hot replacement occurred. Native ETA is
a point-in-time estimate, not an observed exact duration or deadline. Arrival
was sampled at Step boundaries, not continuously timed.

`active-independent11.json` qualifies the original actor-13 wormhole fixture
without technology, exploration or unlock grants. `active-independent12.json`
qualifies the explicitly unlocked and destination-surveyed L-gate fixture.
The latter does NOT prove autonomous L-cluster unlocking or surveying. The
earlier unlocked-but-unsurveyed negative result and one-day-only negative
result remain valid. Supplying the survey precondition plus settlement made
this fixture route positive; this is not a general claim that every L-gate
requires this exact preparation.

Evidence identifiers:

- active11 public archive SHA-256:
  `eb5db73d12f913d377eae03e28bcaaa30533a0f4dfd39495bfed4b9fd945fc08`.
- active11 stop: `work/ftl19/saves/active-stop-6b746876/`
  `autosave_2389.11.17.sav`, SHA-256
  `8c431bed144f0ea72b126adeaa59410f93ac7b77a9ed8684c698fc789c70b6b4`.
- active12 public archive SHA-256:
  `62a8f40deeb1cd475fc65f2f09fbee7cb3ae1efce60097848b7d241d50ac2e07`.
- active12 stop: `work/ftl20/saves/active-stop-9285bf7b/`
  `autosave_2389.09.17.sav`, SHA-256
  `122ee150951cc8daaf6cd668904afddb44c437fb661be48202dd35cb4afeffab`.
- Remote recovery record: `evidence/ftl-recovery-20261113-01/recovery.json`.

The retrieved catapult research archive SHA-256 is
`ff0c044e81260195a41db5c89b9f5c88605fd9c6d01893f6d7dd256e451322ea`.
Vanilla `common/defines/00_defines.txt` lines 1434-1436 specify minimum reach 5,
minimum circle radius 10 and maximum radius 100. Additional spread modifiers
exist in origins, edicts and static modifiers; stage base values alone are not
the effective radius. The radius helper at `0x268f980` iterates the game-state
system reference array, resolves generation references and inserts entries
whose coordinate passes native `IsNear`. No country access or diplomatic
weight is tested in that helper. Its geometric candidate set must not be
mistaken for a set of safe, friendly or conventionally reachable destinations.
The native order constructor then removes the source-system reference.

Recovery required no code changes or repeated regression: the previously
recorded 116 tests / 4 subtests and scoped Ruff remain applicable. Offline
audits made zero Native calls and zero Posts. Both new bypass observations
are independent effect evidence; automatic Broker effect promotion remains
false. All remaining strategic integration limits above still apply.
