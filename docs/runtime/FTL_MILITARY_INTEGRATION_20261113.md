# FTL Military Integration: 2026-11-13

## Scope and evidence standard

This work connects the previously qualified 4.5.2 navigation and movement
implementations to the existing military HIMA, PlanBook, Scheduler and Broker.
It does not repeat ELF recovery or introduce another planner/execution queue.
The native library remains SHA-256
`b35d1cfa04a4bd16c0da5916fc6ea83c318d06a7ebb8d7f3b590bf0317caacff`.
Earlier execution qualifications are documented in
`FTL_NATIVE_RESEARCH_4_5_2_20261111.md`.

An accepted plan, native-valid tuple, dispatched command and verified arrival
are separate facts. In particular, successful Session Post/ExecuteSync is not
arrival. All new gameplay runs use independent fixture saves and directories;
the production campaign, historical receipts and unrelated Bridge/frontend work
are untouched. No push or release is performed.

## Integration

* `native_navigation.py` and `applications/native_discovery.py` provide
  authority-filtered movement alternatives and same-frame comparisons for up to
  eight controlled fleets. Ordinary navigation retains the game's chosen
  hyperlane, gateway, wormhole, L-gate and relay channels. Jump and catapult are
  explicit active orders, not invented edges in a hyperlane graph.
* Native ETA, path access, readiness, cooldown and scatter information remain
  observed evidence. Unknown destination/combat risk and active travel duration
  remain unknown. Optional whole-day departure offsets express an estimate, not
  guaranteed synchronized arrival. There is no model-side candidate cursor.
* The military brief, independent expert proposals and coordinator all receive
  the same operational distinction: choose fleet, destination, mode and date;
  obtain a current legal instance; use existing `due` and `depends_on` fields.
  Known existing game orders can deliberately be replaced; an unresolved OGAS
  submission cannot be retried or silently replaced.
* The Scheduler's due-task selection AND atomic claim now require VERIFIED
  movement dependencies. Previously ACCEPTED movement could release a dependent
  task before arrival. Existing non-movement dependency behavior is unchanged.
* `movement_effect.py` reads typed saved fleet observations, distinguishes the
  installed parent Order from nested suborders, and correlates original fleet,
  Order ID, native destination, system transition and Order completion. MIA,
  active, replaced, missing and wrong-destination states do not become success.
* `headless_validation.py` supplies real snapshots to the existing Provider.
  `NativeDomainProvider.reconcile_movement` is read-only, enforces the frozen
  actor/world/runtime/date boundary, and appends raw completion evidence. It
  promotes the existing request to `live_verified` only after the postcondition
  is observed. Cached completion does not issue another Post.
* `NativeHarnessAdapter.verify` connects this observation to existing intent
  verification and corrections. A catapult landing at its native actual target
  can prove the native effect while missing the model's requested strategic
  destination; that case does not release a rendezvous dependency as success.
* Durable military feedback is assembled into the following military context,
  not economy or diplomacy contexts. It retains semantic outcomes without
  exposing raw hashes or executable handles. Original dispatch receipts and
  full verification audit remain unchanged. Lookup is keyed to the selected
  intents so unrelated later economic audit traffic cannot hide their proof.

## Defects found in real use

1. The old adjacent-system and new semantic-target `move_fleet` contracts had
   identical typed parameters but different descriptive strings. Registry
   ambiguity blocked subsequent discovery. Compatibility is now limited to
   these two qualified scopes, identical type/range/requiredness/risk/application;
   both original variants remain in evidence. Other conflicts still fail.
2. A cold capability ledger had no active-order positive prototype, so the
   model could not discover jump/catapult despite the loaded Runtime exposing
   the qualified target adapter. The existing manifest now advertises a
   queryable, non-executable `build_validation_pending` descriptor when that
   adapter is present. It does not fabricate a native-valid candidate. Only a
   current exact-target validation registers an executable instance.
3. Successful movement verification previously had no durable semantic handoff
   to the next model review. It now uses the existing verification audit and
   context assembler rather than rewriting strategic history.

## Deterministic verification

Local full relevant regression: **1,180 passed, 306 subtests** (40.80 s),
`strategic-integration05.xml`. The subsequent intent-specific feedback lookup
passed 20 focused tests, `strategic-feedback03.xml`.

Linux frozen source17: **1,177 passed, 3 skipped** (49.10 s),
`linux17-regression03.xml`. Three local historical-evidence replay fixtures are
not bundled in that isolated source archive. An initial missing test filename
and a second run lacking the existing test-only Capstone dependency remain
archived; the corrected run added the existing test dependency directory to
test PYTHONPATH, without changing the running environment.

Coverage includes authority isolation, exact target/native rejection, cold
active discovery, shared-frame group estimates, no paging schema, parent Order
identity, MIA/replacement/wrong destination, catapult scatter, cached completion,
multiple fleet dependencies and role-scoped feedback. Syntax/error-class Ruff
passes; this is not a claim that all pre-existing style findings were removed.

`movement-completion-replay01.json` applies the observer to original saved
bodies from already-completed catapult, jump, gateway, wormhole and L-gate runs.
All five retain pending states before evidence supports completion. This is
offline replay of real evidence, not five new autonomous gameplay successes.

## Real-model experiments

Remote root: `/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021`.
Local evidence: `.runtime-evidence/phase2-4.5.2-20261021-01/ftl-20261111`.

* `ftl-strategy-20261113-01` / `work/ftl21`: preserved failure. DeepSeek completed
  21 responses, but the contract ambiguity blocked a valid final plan. Zero
  Posts and zero Steps. The exact stopped save was used for the next run.
* `ftl-strategy-20261113-02` / `work/ftl22`: frozen source16. DeepSeek selected
  fleets 33557255 and 33557347 and destination system 330, compared native
  alternatives and owned-space destinations, then proposed two immediate
  ordinary moves using relay routes. The existing coordinator finalized both
  tasks and Broker issued two Posts. Fleet 33557347 became VERIFIED on day 39
  (2389.09.25); fleet 33557255 on day 66 (2389.10.22). Both current Orders
  cleared at system 330. New saved `jump_bypass` records identify 195 -> 84 and
  35 -> 84 respectively. There were 66 confirmed one-day Steps and no re-Posts.
* `ftl-strategy-20261113-03` / `work/ftl23`: frozen source17, independent saved
  active-FTL qualification snapshot. Tests cold active-capability discovery and
  autonomous logistics choice without changing the ongoing rendezvous run.
  The actual cold model request contains the active-order capability. The model
  compared ordinary and active availability for its selected fleets, chose two
  ordinary relay-assisted moves to owned system 43, and submitted both through
  PlanBook/Scheduler/Broker. Fleet 33557255 verified on day 22 (2389.11.08),
  fleet 33557347 on day 25 (2389.11.11). Both Orders cleared at 43, with new
  bypass transit 33 -> 27. There were exactly two Posts and 25 confirmed Steps.

Both successful runs saved normally and their exact game, Xvfb and controller
identities were independently verified absent before export. They collectively
prove four model-chosen, Broker-dispatched and automatically effect-verified
movements, not just four HTTP successes. The model chose immediate departures;
future-dated and verified-dependency behavior has deterministic regression
coverage, not a new real-model dependency-chain witness in these runs.

After run 02 stopped, a read-only model review used the exact final save and a
copy of its durable Harness state, the existing ContextAssembler,
SemanticPresentation and RoleModelInvoker. `feedback-model-review03` contains
the complete request and response. In one call (217,001 input, 1,974 output,
218,975 total tokens; 17.91 s), DeepSeek correctly reported both requested and
actual systems as 330, both effects VERIFIED and both current Orders inactive.
It explicitly distinguished movement success from strategic safety/readiness.
The request has no hexadecimal hash/fingerprint of 32 or more characters.
There were zero native calls, zero imported plans and zero game writes in this
review. It proves feedback consumption, not another executed planning cycle;
the model's unrelated strategic interpretations are not independent game proof.

Review helper failures remain preserved: the first used the wrong Harness
configuration accessor before any model call; the second omitted the normal
semantic presentation and exposed five backend digests in its model-only
request. The corrected third review uses the actual presentation path and
asserts the wire boundary. Neither failure modified the original experiment
history or affected the 33 production-path planning calls, which passed the
same fingerprint audit. The corrected review archive is
`ftl-strategy-20261113-02-feedback03.tar.gz`, SHA-256
`1a1697da9cb776544ccb7a8b5768fb139d0c1588d23bf80963b7a82674fb5753`.

| Experiment | Model requests | Input tokens | Output tokens | Total tokens | Cached input | Sum of model-request seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 01, preserved failed plan | 21 | 4,632,524 | 9,314 | 4,641,838 | 3,528,576 | See independent audit |
| 02, two verified movements | 16 | 3,599,031 | 16,153 | 3,615,184 | 2,451,584 | 178.53 |
| 03, two verified movements | 17 | 3,908,493 | 14,079 | 3,922,572 | 2,708,224 | 172.62 |

These are actual DeepSeek usage records, not a controlled A/B cost comparison.
Request seconds are summed provider call time, not elapsed experiment time or
native travel time. The military full-state context remains large (roughly
220k input tokens per planning call); this integration does not claim efficient
long-running military context management. All 33 actual planning requests in
runs 02/03 were independently checked for hexadecimal fingerprints of 32 or
more characters: none were found.

Public evidence archives (SHA-256):

* Run 01: `90af0ca087db9a85469da3c3d1572a6488e89b5abe652c71209b1c9b6d25a7aa`
* Run 02: `329cbf7a95d123f2cd620b621026696a8b63d452ff774039d0c1f45e88676fe0`
* Run 03: `677b030360523611c0b59a46114bb4cd84597a64cc4bcf53f44b2a2330f2ec27`

Final exact saves:

* Run 02: `work/ftl22/saves/strategy-stop-5a9a42f0/autosave_2389.10.22.sav`,
  SHA-256 `b912baa698c4ddda7f29055733f272546a6d8920cef72b0c52d9c99bef0233e8`.
* Run 03: `work/ftl23/saves/strategy-stop-bf41ca74/autosave_2389.11.11.sav`,
  SHA-256 `59d1c2a57addb452ecf1f5095099e1937b23d26e2cd87d3c5e45205531863d70`.

## Limits retained

Native ETA is not a measured arrival deadline. No deterministic combat-risk
score, guaranteed simultaneous arrival, active-mode ETA or exact pre-execution
catapult outcome is invented. The full geometric scatter distribution is not
presented as friendly or safe territory. Native pathfinding chooses automatic
channels; the model chooses goals and whether to use an active movement mode.
The new autonomous runs did not select jump or catapult: those modes were not
available for the fleets the model chose to inspect. Their existing native
execution qualifications and the new observer's real-evidence replay remain
distinct from a new model-chosen special-FTL execution. This report does not
claim new autonomous executions for every FTL mode.

Automatic promotion requires the qualified Headless effect-reader composition;
a generic deployment lacking that reader continues to report dispatch without
pretending to verify arrival. The legacy manual dashboard's hyperlane-only
operation planner is not claimed to have become a second native strategy path.
The actual autonomous path uses the existing military Harness and native tools.

## Delivery and source preservation

Final frozen Python source18 archive SHA-256:
`02f66654c187357676ed8a4d3776eb66a16ddc7fa8dc9e10bc89ca3991f9d9cb`.
The scoped source12-to-source18 patch changes 19 Python/test files and excludes
the concurrent Bridge/UI changes. Patch SHA-256:
`3adfbd85b1adb3652df7183fe9fa85b80cccb393f381556719be2c184f6a530d`.
Source18 differs from the live source17 only in intent-specific historical
feedback lookup and its regression. Those 20 focused tests also pass on Linux
(21.50 s); source18 was used for the corrected model-only feedback review.

The shared source comparison found three matching baseline files and sixteen
files differing from both the frozen baseline and final source. Those shared
files were not overwritten. Frozen source, scoped patch, reports, test records
and actual experiment evidence are delivered together; running modules were
never replaced. No new Native binary, model service, Git push or unrelated
frontend/Bridge modification is part of this delivery.
