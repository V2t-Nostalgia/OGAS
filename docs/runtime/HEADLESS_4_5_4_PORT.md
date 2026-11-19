# Stellaris 4.5.4 Linux Headless Port

## Current Integrated Baseline

The current integrated source is `ogas-native454-full-20261115/source157`, with
`sdk71/linux_sdk.json` (fingerprint
`586a45c682b24d63b4572bcf0e5b4ffd6722370efe9a68a6d23ab1f5e91ba69a`),
Native154 and the unchanged Probe130 built separately for each exact game version. Their
hashes and tests appear in the dated acceptance entries below. Earlier numbered
SDKs, builds and claims in this chronological report are historical, not an
instruction to deploy them over Source157. Native154 is unchanged by Source157's
two-file save-projection correction. Source154's mixed-queue and ascension
real-game acceptance is recorded below; Source130's earlier live evidence is
not relabelled as a Source154 or Source157 run.

The historical baseline now matches **67/67** previously achieved command
tiers: **41 effect-verified, 26 dispatch-only**, including ascension155's strict
receipt and independently compared saves. The old
baseline was 11 effect-verified and 56 dispatch-only. These counts neither mean
351 executable commands nor promote dispatch-only receipts to effect proof.
The broader 351-entry SDK/catalog comparison is separate: the two exact-version
same-save matrices had identical 40 Native-valid command sets and 340 matching
statuses; catalog73 subsequently closed the eleven remaining naming/coordinate
construction-status differences using the corrected SDK71. An unresolved caller
parameter or an unavailable action in that fixture remains a gap, not a grant.

Source130 regression: Linux 2528 passed / 1227 subtests / 12 environment skips;
both versions' Native tests 9/9 and Probe tests 1/1. A supplementary, previously
Windows-tested template-effect test file was outside Source130's frozen source
manifest: `evidence/template-effect148.xml` records its independent Linux run
against Source130 as 5 passed / 16 subtests / zero skips. It is not included in
the 2528 count. Source154 includes that file and passes **2553 tests / 1243
subtests**, zero failures and the same 12 environment skips in 106.56 seconds.
Both exact-version Native154 CTest runs pass 9/9. The first supplementary
invocation omitted the existing isolated `test-deps`
PYTHONPATH and reported `No module named pytest`; using that existing test path
resolved collection without installing into or changing the runtime environment.
Source157's final full Python run passes **2563 tests / 1243 subtests**, zero
failures and the same 12 environment skips, in 98.38 seconds. Its Native and
Probe artifacts are byte-identical to the already-tested 154/130 builds.
All twelve Linux-skipped historical-save/SDK/preflight/CWTools cases were then
explicitly run on the shared current Python source with the existing local
fixtures: **12 passed, zero skipped**, 16.53 seconds. Exact command and output:
`.runtime-evidence/native454-full-20261115/verify_optional158.ps1`,
`optional158.xml`, `optional158.log`. This is offline fixture coverage, not a
Windows game port. The three warnings concern pytest JUnit record-property
formatting, not failed assertions or an omitted test.

Final86 independently checks all 67 ledger rows and ascension155's original
receipt/saves. The primary agent rehashed all 221 delivered files and the archive:
zero mismatches, archive SHA-256
`bf0b3cc7ad5f4a6ac24e322ae89cb4eaba3bdeaeff28f337825a143c908bcf2f`.
The new 4.5.2 `actor452mixed87` Headless acceptance uses Native154 and Probe130:
Country1 project237 and Country3 project163 match their saved queue records;
the actual singleton, vtable and function bytes match the qualified 4.5.2 image.
Actor claim/release succeeds; wrong token, date and country are rejected.
It performs zero OGAS Posts, Steps or model calls. Before/after saves have the
same SHA-256 `e929fedf030b714b9405c908bffc9cc539061fde82f40a9eaafade507ed7747e`.
Game392296/start79863091 and X392286/start79862931 exited. Failed drivers84
(log read before creation) and85 (indexing an optional validation field) remain
in the same archive; neither submitted a game action. Driver87 corrects those
test assumptions, not production permission gates.

Multiplayer menu Host/Join acceptance remains valid. A separate loaded-world
case is not yet accepted: the current test command requires a frontend, while
`CInGameIdler::ReopenMultiplayerLobby` uses an owned lobby/GUI chain. Audit88
identifies its call into the already-hooked `ReopenForHotjoin`; qualifying that
object lifecycle and observing original AI passthrough is ongoing. No fabricated
lobby pointer or synthetic lock invocation substitutes for this test.

### Current Native Rebuild

The commands in this subsection reproduce the current Native source. Later
sections retain earlier build commands as chronological evidence. Set `N` to
`/media/nostalgia/data_disk1/experiments/ogas-native454-full-20261115`, use a new
output directory, and retain both version-specific SDK/constructor pairs:

```sh
cmake -S "$N/source157/services/stellaris_native_runtime" \
  -B "$N/build/repro157-4.5.4" -DCMAKE_BUILD_TYPE=RelWithDebInfo \
  -DIAG_NATIVE_RUNTIME_BUILD_TESTS=ON -DIAG_STELLARIS_VERSION=4.5.4 \
  -DIAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER="$N/sdk71/stellaris_linux_sdk.hpp" \
  -DIAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER="$N/sdk71/qualified-constructor-plans.hpp"
cmake --build "$N/build/repro157-4.5.4" -j4
ctest --test-dir "$N/build/repro157-4.5.4" --output-on-failure --no-tests=error
```

For 4.5.2 select `IAG_STELLARIS_VERSION=4.5.2` in another build directory,
SDK `ogas-headless-m3-m4-20261021/sdk/recovered_linux_sdk.hpp` and constructor
header `ogas-headless-4.5.4-20261114/build/baseline452-constructor.hpp`, both
relative to the experiments directory. Never substitute SDK71 for the 4.5.2
pair. Actual completed dual-version commands/logs are in
`$N/evidence/integration154/commands.json`; Source157 changes Python save
projection only, leaving Native154 and Probe130 source/artifacts unchanged.
These instructions do not replace any running or production library.

## Scope And Identities

This is an independent exact-image port, not a version-label override. The
4.5.2 installation, SDK, libraries and previous campaign saves remain untouched.
No game executable or proprietary content is redistributed with this source.

| Property | 4.5.4 Linux |
| --- | --- |
| Steam build | 26557690 |
| In-game version | Cygnus v4.5.4 (1b4f) |
| ELF SHA-256 | `a34b6c817c70214462180498aef9be0276740b8600c8114229db6e52368e1068` |
| ELF Build ID | `d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46` |
| Private R730 root | `/media/nostalgia/data_disk1/experiments/ogas-headless-4.5.4-20261114` |

The legal Steam installation was independently copied into `ROOT/game` and its
ELF checked against the source. The Linux executable is stripped. Its version
must not be inferred from a filename, and old 4.5.2 addresses cannot be reused.

## Source And Recovery

Upstream: <https://github.com/MattMills/stellar-headless>, GPL-3.0.
The patch base is OGAS commit `a4b81339ba1f25b33e7e01aee822dd7b307744f7`,
which retains the previously tested disconnected-client handling. Upstream
inspection at `ccf1494bec9b7e4b5354ccf194cb2104c41b3219` still assumed a
symbolized 4.5.2 image. The OGAS patch adds an exact-SHA symbol resolver; it does
not remove the original resolver, alter the executable on disk, or suppress
required-symbol failures.

Recovery compared the symbolized 4.5.2 ELF to actual 4.5.4 `.eh_frame` functions,
normalized only external PC-relative references, and retained member offsets,
internal branches and immediate values. RTTI, virtual slots and incoming/outgoing
references disambiguated duplicate bodies. Contradictory identities were removed
and dependent reference evidence rebuilt. Identity-only mappings are not proofs
of unchanged ABI.

The final private evidence is `evidence/recovered-symbols-4.5.4-pass03.json`.
Do not substitute the earlier unreviewed map. Every one of the 117 Headless table
entries matches that final map (`headless-final-symbol-audit.json`). Optional
unresolved GUI/new-game helpers do not establish new-game creation support.

The existing SDK pipeline recovered 351 command types, 1,032 serializers,
54 object databases and 40 definition databases. Constructor recovery found
347 constructors, including 154 supported experimental ABI families and 159
raw-allocation families. These are static recovery counts, not execution grants.

`sdk-recovered02` was the initial private SDK. Its token names came from the actual
4.5.4 Windows image (SHA-256
`10d2613a392fe8ac7982701899dc2e43ebf4c1c721ea1baeba6c3fb25db36eb1`),
not the old 4.5.2 token table. All Runtime libraries require exact SDK/profile
Build ID and platform equality before installing hooks.

## Initial Port Build (Historical)

Run on Linux with GCC/G++, CMake, OpenSSL development headers, the existing OGAS
Python environment, a legally installed exact game image, and the reviewed SDK.
Use a NEW output directory. Commands below assume `ROOT` is the private root and
the current backend source is staged at `ROOT/source/ogas`.

```sh
python services/stellaris_native_runtime/tools/build_headless_454.py \
  --source "$ROOT/source/stellar-headless" \
  --output "$ROOT/build/headless-repro01" --binary "$ROOT/game/stellaris"

cmake -S services/stellaris_native_runtime -B "$ROOT/build/runtime-fresh" \
  -DCMAKE_BUILD_TYPE=RelWithDebInfo -DIAG_STELLARIS_VERSION=4.5.4 \
  -DIAG_NATIVE_RUNTIME_BUILD_TESTS=ON \
  -DIAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER="$ROOT/sdk-recovered02/stellaris_linux_sdk.hpp" \
  -DIAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER="$ROOT/sdk-recovered02/constructor-plans.hpp"
cmake --build "$ROOT/build/runtime-fresh" -j4
ctest --test-dir "$ROOT/build/runtime-fresh" --output-on-failure

g++ -O2 -g -Wall -Wextra -Werror -std=c++20 -shared -fPIC \
  -DIAG_COMMAND_PROBE_PROFILE_HEADER='"command_probe_4_5_4.h"' \
  -DIAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER='"'"$ROOT"'/sdk-recovered02/stellaris_linux_sdk.hpp"' \
  -Iservices/stellaris_native_runtime/include \
  services/stellaris_native_runtime/research/command_probe.cpp \
  -o "$ROOT/build/command-probe-454.so" -ldl -pthread
```

The Headless build helper verifies the exact ELF, pinned Git source and patch,
preserves `LICENSE`, and records the build command and all artifact hashes.
Default CMake/launcher selection remains 4.5.2. Explicitly select 4.5.4; Windows
4.5.4 is not supported by this Linux port.

The initial accepted Runtime build was `ROOT/build/runtime02`, not the earlier
`runtime01`. It includes exact-profile Writer/Reader serialization bindings:

| Artifact | SHA-256 |
| --- | --- |
| Headless `headless-repro01/headless-4.5.4.so` | `06ea8db8aa1fb11e3971558457640b15a81d73926a11ba71c18c73116a658840` |
| Runtime `runtime02/libiag_stellaris_native_runtime.so` | `53342f7c5fc0d378b247333282d0ef3729330fa5e85d00fb29d3800a0593098d` |
| Probe `command-probe-454.so` | `cd4b1018d1cb96c404b20b75167ac63598d0159fe5e56d3be9e7b2a82b26e2c4` |

For SDK regeneration, the private `recover_linux454.py` invokes the existing
`sdk_recovery.linux_elf.recover_linux` with the reviewed map and current token
registry, then `emit_ogas.emit_header`. `typed_constructor_plans.py` accepts
`--binary`, `--sdk`, `--symbol-map`, `--output` and `--header`; use those exact
4.5.4 inputs. The retained recovery scripts, intermediate evidence and source
archive are required inputs, not permission to replace missing symbols with
old RVAs. The standard manifest is
`services/stellaris_native_runtime/versions/manifests/stellaris_4_5_4_linux.json`;
its 21 prefix anchors were verified against the actual ELF.

## Operating Rules

- Use separate HOME, XDG directories, ports, saves, capability ledgers and logs.
- Launch through `headless_validation.py --launch-game ... --game-version 4.5.4`
  when inspecting native memory. The validator must own its child for Yama-safe
  reads; do not change system security or adopt a production process.
- After loading, establish the existing galaxy view before advancing. The
  validator already implements this. A local system ship-rendering stall was
  reproduced when an ad-hoc test omitted that existing step.
- Confirm the exact requested date delta and paused state after every Step.
- Save into an existing private destination directory and verify the actual
  save hash. A successful transport reply alone is not proof that export moved.
- Never replay an uncertain command or Step. Bind new worlds/instances after
  restarting; old handles, grants and candidate indices are not reusable.
- Keep generic recovered actions at `build_validation_pending`. Promote only
  exact-build capability evidence through the existing ledger/Broker mechanism.
- Navigation, special FTL, raw ownership projections and other helpers with
  remaining 4.5.2-specific ABI guards remain unavailable on 4.5.4 until separately
  qualified. Accepting the new transport identity does not remove these guards.

## Acceptance Evidence

Private artifacts are under `ROOT/evidence`; local copies and regression XML are
under `.runtime-evidence/headless-4.5.4-20261114`.

- `headless-accept01`: loaded a 4.5.2 migration seed, confirmed 1/30/360-day
  advances, then created a genuine 4.5.4 save at 2201.02.02.
- `headless-reload02`: loaded that 4.5.4 save and confirmed ten successive
  360-day advances, ending paused at 2211.02.02, with save hash
  `d26f7851f2f7eccbc169841da3d6cce61bf2060b4ff1b75c9f9e57f9dc1c248b`.
- `baseline452`: separate HOME using the original unmodified 4.5.2 install;
  confirmed 1/30/360 plus ten 360-day advances and normal shutdown.
- `native03`: Runtime/Probe loaded, but Python rejected the newly returned Build
  ID before binding or submitting. The client now explicitly recognizes the
  verified identity while retaining malformed/unknown identity rejection.
- `native04`: START changed actual research, but the request Writer proof was
  unavailable because serialization bindings still selected 4.5.2. Its original
  `accepted_unverified` record remains; the operation was never replayed.
- `native05`: CANCEL had independent Writer evidence and actual effect, but the
  Python correlator still expected 4.5.2 caller RVAs. Exact-build profiles now
  cover the body/clone/first-pass/validation/execute callsites. Read-only
  `read-only-correlation.json` proves the original eight-record chain, without
  resubmitting or editing its historical ledger. Offline body indexing uses the
  same profile and does not classify a 4.5.2 AI callsite as a 4.5.4 producer.
- `native06`: fresh production-validator/Broker path completed **18
  effect-verified requests**, across START and CANCEL research, with **zero
  pending requests**. Writer member digest, Reader, Clone, native IsValid,
  first dispatcher pass, Execute and actual research state are linked. The
  validator also advanced 30/180/180 days and saved at **2212.03.02**:
  `runs/native06/saves/final-2663716b/autosave_2212.03.02.sav`, SHA-256
  `550a442a12d65920b73856b5893196b7c211cca9759a0c67818c066b2d0d178d`.
  Building tests produced 48 `native_building_slot_unavailable` and 16 native
  IsValid rejections across the sampled dates; no building Post was attempted.
  Those samples do not prove that the entire construction domain is unavailable.

### Restart Consistency Result

`native06/restart-audit` stopped the old game and reloaded the exact final save
into a new PID/Runtime instance with unchanged Build ID and SDK fingerprint.
No Native operation was replayed and no old grant was reused. It saved again at
the same paused date. The initial **strict full-projection equality assertion
failed**, solely on ten `country.monthly_balance` values. The original failure
is not reclassified as a pass.

The raw `country.budget.current_month` data changed on load, for example energy
81.11940 -> 81.16191 and food 5.90536 -> 5.85453. Stocks, research, fleets,
colonies, queues and every other extracted section remained equal. This was not
a Python floating-point-only difference: `raw-budget.diff` shows the changed
saved income/expense entries.

`reload-control454` then loaded **the same input save without Runtime or Probe**,
with zero Native Posts and zero advanced days. Its entire projection exactly
matches the Runtime restart projection, including all ten budget values
(`same_projection_as_runtime_restart=true`). This establishes engine-side
load-time budget recomputation rather than an OGAS Native hook side effect in
this fixture. Consume a fresh observation after reload; do not retain old
derived budget caches. It is not a claim of byte-identical save files.

The earlier `load01` graphics stall occurred during the seventh annual Step.
Its outcome was not replayed. The exact disposable process was stopped and its
own crash trace identified ShipGraphics rendering. `reload02` is a separate
checkpoint experiment, not a claim that the uncertain Step was reconciled.

## Baseline Comparison

`evidence/comparison.json` aggregates ten consecutive 360-day steps per version.
The shared seed lineage is the same, but game-version trajectories, cache/IO
conditions and concurrent startup/compilation differed. This is an observed
operational comparison, not an isolated causal engine-performance benchmark.

| Metric | 4.5.2 | 4.5.4 |
| --- | ---: | ---: |
| Confirmed segment days | 3,600 | 3,600 |
| Total Step wall time | 245.21 s | 281.17 s |
| Median 360-day Step | 24.89 s | 27.66 s |
| Sampled peak RSS | 6.444 GiB | 6.426 GiB |
| First / last sampled PSS | 6.363 / 6.389 GiB | 6.382 / 6.385 GiB |
| Sampled owned swap | 0 KiB | 0 KiB |

All steps in these completed segments had exact day deltas and paused endings.
Ten game years do not establish day-long wall-clock stability or absence of a
memory leak. The earlier renderer failure remains part of the stability record.

## Regression And Capability Boundaries

- Python execution/SDK/Headless regressions: **1,597 passed + 1,155 subtests,
  zero failed or skipped**, `native-full-regression05.xml`. Optional tests were
  enabled with the existing Cwtools bridge, constraint-codec executable and
  preflight report. The Windows codec fixture is not 4.5.4 Linux execution proof.
- Linux C++ Runtime tests: **7/7 passed** for 4.5.4 and **7/7 passed** for the
  4.5.2 rebuild using its own constructor header; zero skipped in the final runs.
- Final delivery source on Linux: **64 passed + 74 subtests**, zero failures or
  skips (`linux-final-regression02.xml`). The first invocation lacked pytest;
  pytest 9.1.1 was installed in this experiment's `test-dependencies`, not the
  production environment. The first collected run found two omitted read-only
  Windows packaging script fixtures; they were copied unchanged and all 64
  tests rerun. The failed XML remains alongside the passing result.
- Default 4.5.2 identities remain unchanged. Wrong SHA, wrong Build ID, mixed
  SDK/profile, unknown/cross-version capture callers and malformed identity
  tests continue to reject. No authority or validation gate was removed.

This qualifies loading an existing save, date stepping, saving, core Runtime
session/query transport and the tested research receipt/effect path. It does
not qualify every recovered Command. Special FTL/navigation, fleet ownership
helpers, some typed/nested constructors and affordance helpers still contain
explicit 4.5.2 ABI guards and stay unavailable on 4.5.4. New-galaxy generation
and a positive building execution were not established. Full-feature production
autonomous gameplay must not be inferred from this bounded support matrix.

## Delivery

`ROOT/delivery/acceptance-report.json` records the final results, all owned
process identities and archive hashes. **All experiment game and Xvfb
identities were confirmed absent.** The old 4.5.2 ELF still has its original
SHA-256. A fresh Headless rebuild from `delivery/source-final` produced a
byte-identical library to the one used in `native06`.

- `delivery/reproducible-source-sdk.tar.gz`: frozen backend source, the exact
  recovered SDK, reviewed symbol map/token registry, GPL Headless baseline and
  acceptance scripts. SHA-256
  `5b19ae589a6d4554c5634a0cf698a0b2873a750a3686f85778d771da76e5449f`.
- `delivery/headless-baseline.bundle`: GPL upstream/OGAS Git history retaining
  the pinned disconnect-fix commit. SHA-256
  `243164a0749bb3ee1d514d0bad5e49fb0774ec0075cc5acece1125624555f5b7`.
  A fresh `git clone` of this bundle was verified at
  `a4b81339ba1f25b33e7e01aee822dd7b307744f7`; use that clone as the build helper's
  `--source`. This avoids depending on an unpublished commit existing upstream.
- `delivery/acceptance-evidence.tar.gz`: actual requests, receipts, logs,
  restart/control comparisons and regression results. SHA-256
  `9b3672fe82ce693533049b18c7634efdba9c00ed6729cff4c083e908271415fd`.
- `delivery/native06-body-index.json`: 2,844 exact-world Writer body records,
  zero indexing gaps. This count includes observed engine traffic; it is not
  2,844 Broker-authorized actions or effect-verification claims.

Archives contain no game executable/assets. They remain private to the user's
machines. Original SDKs, saves, partial recovery attempts and failed experiments
are retained outside the archives as well; no production instance was adopted.

## Native Completion Work, 2026-11-15

This follow-up uses a separate root:
`/media/nostalgia/data_disk1/experiments/ogas-native454-full-20261115`.
It does not replace the preceding delivery or the 4.5.2 baseline. Multiplayer
guard development has its own worktree, process identities and test root; its
results must not be counted as main-line compatibility acceptance.

### New-Galaxy Acceptance

`runs/new01` failed before world creation with three missing Headless bindings:
`CGameState::GenerateNewGalaxy(int)`, `CStaticLexer::GetString(int)` and
`CGalaxyGenerator::GenerateFromRandomScenario(...)`. No Post or Step occurred.
Both of its process identities subsequently exited. Its immediate cleanup
check raced Xvfb's exit; the independent follow-up verifies absence instead of
treating SIGTERM delivery as proof of exit.

The exact 4.5.4 symbol header now includes these reviewed RVAs:

| Entry | 4.5.4 RVA | Identity/ABI evidence |
| --- | --- | --- |
| GenerateNewGalaxy | `0xa19440` | Unchanged LaunchNewGame caller; body differs in logging line numbers, not call ABI |
| GetString | `0x31c04c0` | 1,963 unchanged caller references agree; new index check retains the integer-input/string-result ABI |
| GenerateFromRandomScenario | `0x150f980` | Reviewed GenerateNewGalaxy -> Generate call chain; body differs in a logging line number |

`runs/new02` then **created a new galaxy, entered InGame, queried the Runtime,
saved, advanced exactly one day, and saved again**. The generated world's seed
was 1064022505. Generation took 5.661 s after cold startup; InGame was logged at
291.214 s. The experiment game and Xvfb exited, checked by their exact identities.
This is not a positive building or FTL execution claim.

- Evidence: `evidence/new02/{ready,catalog,save,one-day,summary,exited}.json`.
- Final save: `runs/new02/saves/new-galaxy-day1-def5583e/autosave_2200.01.02.sav`.
- Save SHA-256: `f3716fa496a4b03d46aa45e79e62ecffeafe81a16aec1b8c7acf0405839706fe`.
- Headless SHA-256: `52980e762f61de724d34b4e7c63a28d22666c1eaf16b5b271b0d76d3441c4dde`.
- Runtime SHA-256: `89c665289afeec9471c29df9b5b5d92984068cc5fc052536f035502eafd089b9`.
- Frozen source03: 1,150 files; archive SHA-256
  `aa23baab23698ffb521c00428d06a296de6fc51ab533db3138ec6adb583c02fe`.

### ABI Recovery And Regression

Navigation, active FTL orders, clone/destructor ownership, path and bypass
helpers, fleet controller/owner access, colony carrier ownership, affordability
helpers and typed-constructor build checks now use separate exact-build
profiles. The 4.5.4 inner CanEnterSystem call has an additional argument; OGAS
retains the reviewed outer native call instead of inventing a replacement.
Native navigation advertisement is checked independently of optional object
serialization. Restored addresses are not automatically live-qualified actions.

Source03 builds and CTest pass for both versions, seven tests each. The first
source01 configure omitted the test option and reported no tests; that invocation
is not a pass. Subsequent runs enable tests and use `ctest --no-tests=error`.

Current Python regression: **1,616 passed, 1 Windows platform skip, 1,160
subtests passed** (`full-python03.xml`). Existing CWTools, codec and preflight
fixtures enable the eight formerly environment-skipped cases. The Linux-only
listener test was subsequently run on R730 with the complete launcher suite:
**17 passed, 5 subtests passed, zero skipped** (`build03/linux-launcher.xml`).
Pytest comes from the prior isolated test-dependencies directory, not a changed
production environment. These regressions do not substitute for live FTL effects.

Source05 resolves all 18 static Object Writer profiles, including unique primary
RTTI tables for CPlanet, CShip, CPopGroup and CPopJob. Population group and job
layouts changed; the port calls their current native Writers, not old raw field
offsets. Exact current GameState Writer and consumer anchors restore CMarket and
CSlaveMarketManager roots. Ownership anchors remain separately qualified;
CPopFaction Initialize copies the full Country reference to +0x20 in both builds.
Static evidence is under `evidence/object-profiles02`; live object oracle checks
are still required. Source05 CTest passes 7/7 on each build. Source04's failed
4.5.4 test used the old selector RVA in its assertion; it is retained, and the
corrected test checks the exact address for each build rather than dropping it.

`building02` tested all 498 current building candidates on the new day-one save:
100 were rejected by IsValid and 398 lacked an available slot. The 499th query
established exhaustion. Foundry, laboratory and commercial candidates explicitly
reported insufficient minerals (200); no Post or pending outcome occurred.
Both owned processes exited. `building03` is a separate resource-sufficiency
control using an explicit test-only Minerals command before fresh IsValid/Broker
submission; its result must be read before claiming positive construction.

`ftl-jump01` loaded the old isolated S2 save but stopped before any FTL Post:
Headless's dynamic console lookup lacked OnExecute_Play. Its error receipt and
stopped save are retained. The existing whole-function recovery also identifies
Play, Minerals, Effect and Event; these four handlers are added to the exact
4.5.4 symbol table. Headless06 SHA-256 is
`112ba908cd9d4146c07fc8d2845c8a1de24678e3b2975290127dd166742275f0`.

The Python explicit shipyard-selector contract now checks the current Runtime's
unique selector profile, including address and return type, instead of hardcoding
4.5.2's address. Cross-build response addresses and absent/duplicate profiles
remain rejected. Focused regression: 113 passed, 50 subtests (`selector06.xml`).
The legacy ReadOnlyWorld raw-memory helper still has other 4.5.2-only signatures;
its identity guard is intentionally unchanged pending per-helper qualification.
### Positive Construction And Jump Acceptance

`building03` passed: the same current foundry candidate (colony 0, zone 2)
changed from insufficient-minerals rejection to native-valid after test-only
`console Minerals 1000`. Broker request
`headless-352f05eb2f3e4773afb9324a3b50cca4` has Session acceptance, ExecuteSync,
and independent saved-state proof of one new queued `building_foundry_1` item.
Its phase is `live_verified`, outcome `effect_verified`, pending count zero.
This proves queue insertion, not completed construction. The queued item records
400 minerals and 360 required progress. Final save SHA-256:
`ced0aa28efd6c0fecb142ea108dbb0f3bf1671f8cde601f71b1200d7ddbd8c05`.
Game 3133465/start71855591 and Xvfb 3133449/start71855558 exited.

`ftl-jump02` passed controlled jump arrival: actor 11, fleet 58, system 101 -> 9.
The actual installed order records a 14-day windup. At 2389.08.30 the saved
fleet is in system 9 with empty current_order; native cooldown is 200 days,
then 199 and 169 in later samples. Five exact paused Steps advanced 1/10/3/1/30
days. Broker receipt remains `execution_observed` / `dispatched`; the independent
effect audit establishes arrival rather than promoting that receipt by fiat.
The repeated request returned an identical cached receipt. Evidence:
`evidence/ftl-jump02/independent-effect-audit.json` and raw receipt/saves.
Arrival save SHA-256:
`3938089115f403c5e5c103e6d71b4e01c111b333a0897d2a85dde802943d48dd`.
Game 3139020/start71886886 exited; subsequent launch checks both prior identities.

Full current Python regression: 1,622 passed, 1 Linux-only skip on Windows,
1,160 subtests (`full-python06.xml`). Source05 Native library SHA-256:
`b5b818788649ae1a020d4da806c24c043cd679f612b84cb4f02831b0353e5e3f`.
### Quantum Catapult Acceptance

`ftl-catapult01` passed actual catapult travel on Native05/Headless06. Actor 0,
fleet 649 starts at system 199 in the exact retained relocation checkpoint;
the new Broker request installs quantum_catapult_order using structure 564.
The native saved order records scatter radius 13.83688, range 450 and
actual_target 110. That is the observed result of this order, not a guarantee
that future catapult requests arrive at their requested system.

Independent saves show the nested move-to-source order, then a 22.5-day windup
(2389.11.15 to 2389.12.07), then system 110 with current_order empty at
2389.12.17 and again at 2390.01.17. Arrival save SHA-256:
`272700a1ae3695f9955ee30874783db5f4a1bc988e13f7400132f10f5665c773`.
The receipt remains dispatched; the saved-state audit proves arrival separately.
The duplicate request returned the identical cached receipt. Stationary fleet
869 was rejected with native_fleet_order_requires_mobile_fleet before submission.
Game3150243/start71939239 exited; the following fixture checks both owned game
and Xvfb identities before starting. Evidence:
`evidence/ftl-catapult01/independent-effect-audit.json` plus raw saves and receipts.

### Bypass And Combined Build Acceptance

`ftl-wormhole01` used the original S2 save, actor13/fleet16778879, with no
scripted unlock. Native navigation selected the accessible wormhole98 ->375
(estimated45.29322days). Five Steps advanced91days; the fleet reached375 and
cleared its order. The independent audit matches the new saved jump_bypass
references10 ->11 to the same frozen wormhole definitions, not merely the route
estimate. Final arrival save SHA256:
`b7e27cbed22ae3e352ff40fd219ef01ecd93b531dfc0adf14412fb7d095293a3`.
Game3157416/start71981205 exited. The initial additional audit incorrectly
looked for a top-level last_jump; corrected inspection reuses the existing
movement_manager.last_ftl_jump parser. No game operation was repeated.

Source07 merges the focused multiplayer delta into the concurrently modified
mainline, preserving the version-specific fleet controller and navigation work.
Archive:1168files, SHA256
`4d1c41570e0716cbef61c4245b8136b57a7c7af3ae2393b44a174fde6a496e7a`.
Both versions build and pass **8/8 CTest**, including the guard concurrency test.
Combined Python: **2142passed,0failed,2skipped,1196subtests**. Both skipped
conditions were then exercised: genuine-save Bridge parsing1passed; Linux
Headless launcher17passed plus5subtests,zero skips. The initial six Python
failures were missing modules/galaxy_meeting in PYTHONPATH; the corrected full
run includes it and does not exclude any case. XML files: combined07.xml,
combined07-corrected.xml, real-save07.xml and build07/linux-launcher.xml.

`ftl-gateway01` uses the combined Native07 library SHA256
`2ef809f9056c97106e98a3d0a1492667e4573b273130232a8bc4ca7ee862c6d3`.
The guard reports installed/current single-player with exact PID/start binding.
The retained active08 **final** checkpoint starts at98, not162; the actual route
therefore includes intermediate relay travel and the terminal gateway162 ->168.
Explicit disposable-fixture gateway technology and one settlement day precede
fresh native validation. Eight30day Steps reached168 with order cleared. Saved
jump_bypass references4 ->5 resolve to gateways; the independent effect audit
passes. Estimate192.33234days is a point-in-time estimate, not an exact promise.
Arrival save SHA256:
`4371cc3090b0e63df984fdf912e11304a17177e262ef88ca32b6697de8617d39`.
Game3171747/start72059306 exited. This is also a combined guard + Broker +
Session/ExecuteSync/capture + real FTL effect check, not just static integration.

`ftl-lgate01` passed with the same combined Native07 build. Actor 0 / fleet 649
uses the retained isolated L-cluster checkpoint, explicit vanilla destination
survey preparation and one settlement day. Native route 413 -> 595 estimated
16.51509 days; the next 30-day saved observation has current system 595 and no
order. The new jump_bypass references 7 -> 502 both resolve to L-gates in that
fixture. Arrival SHA-256:
`2ee70b8831792b2e9086e8b5414d563307834b1df4de65ccc9c18045189647ac`.
Game 3180592/start72111676 exited. The independent v4 audit also proves fresh
intermediate relay transits in gateway01 (332 -> 330, 396 -> 403, 374 -> 359,
275 -> 288, 354 -> 181), matching the current native route and saved references.
These are actual traversals, not just enumerated route possibilities.

### Construction Completion Across Restart

`building04` reloads the exact `building03` accepted-queue save with the combined
Native07 build. One paused, journaled 360-day advance moves 2200.01.02 to
2201.01.02. The zone 2 foundry becomes the real building reference `16777230`,
and construction item 0 disappears from the queue. No additional construction
Post was submitted; pending requests remain empty. Completed save SHA-256:
`3afcb013b56eb7408064c79e9ff842803328ff8a4846658e0d1540d98b49cc2a`.
This extends the earlier queue-insertion evidence to actual completion after
process restart. Game 3189419/start72165473 and Xvfb 3189417/start72165442 exited.

The same paused observation successfully serialized 17 current typed objects:
Country, Colony, District, Zone, GalacticObject, Sector, Fleet, Planet,
Starbase, Ship, Leader, Army, PopGroup, FleetTemplate, Building, ShipDesign and
ConstructionQueue. These reads establish identity resolution and bounded
Writer execution, not full semantic equivalence with every saved field.
Country exceeded the requested 4096-byte presentation bound and was correctly
marked truncated; it is not a complete object oracle. CPopJob was not queried
because its save-to-object mapping remains unqualified. Detailed results are
`evidence/building04/{summary,object-writers-summary,exited}.json`; the exact
requested/confirmed Step and raw before/after saves are retained alongside them.

Full object-oracle comparisons and remaining legacy raw-memory helpers are
unfinished acceptance items. Static helper review identifies a real
CPopJob backlink shift from+0x1b0 to+0x218 in both current GetPlanetRef and the
unique Initialize instruction sequence. It must not be restored by changing
only the global build guard. The independent changed-function disassembly is
`evidence/legacy-world-changed-functions.json`; it is not live helper promotion.

### Source08 And Complete Writer Capture

Source08 integrates the incremental fresh-check diplomacy/platform fix and the
shared standard Headless guard patch. Archive: 1173 files, SHA-256
`0227d069b3705e77634b61a4fda3a18b853d80d0e29133ebb5eee40027ddf62e`.
Both 4.5.2 and 4.5.4 builds pass 8/8 CTest. The combined Python command covering
execution, Harness, Platform, Diplomacy, Galaxy Meeting and Native tools/tests
passes **2217 tests and 1198 subtests**, with zero failures and one Linux-only
listener skip on Windows. The Linux launcher/guard supplement passes all
20 tests and 5 subtests without skips. The three JUnit record_property warnings
are format warnings, not excluded cases. Files: `combined08.xml` locally and
`evidence/build08/{4.5.2-ctest,4.5.4-ctest,linux-launcher}.xml` remotely.

The frozen-save adapter now includes the actual top-level `pop_jobs` database
as `CPopJob`, preserving full-generation references. It does not infer Country
ownership from the saved field named `planet`. Two focused regression fixtures
initially used a compact empty-slot notation unsupported by the existing
line-oriented index; corrected save-format fixtures pass without changing that
parser or weakening assertions. Focused regression: 102 passed, 52 subtests.

`object05` independently reloads the completed foundry save using the standard
guarded Headless08 SHA-256
`c37ea01797e6630194d82b21ac71c17d816aa35d852919d95febcd28a0b84bc6`
and Native08 SHA-256
`3bc0e569ba1458990edfa8af207d123ea8d25ed816bfce4fd1290918da70f1dd`.
All 18 advertised typed Writers succeed for two current saved identities each,
including CPopJob 0 and 200 and generation-bearing Leader/Building/Design refs.
All 36 results are complete, untruncated and losslessly decoded against the
exact recovered 4.5.4 token registry. The standard guarded Headless also
confirms a one-day paused Step, save and exit, with zero action Posts/pending.
Game 3212929/start72303089 and Xvfb 3212927/start72303057 exited.

Independent local CWTools parsing compares those captured members to their
same-observation saved bodies: **3687 scalar matches, zero mismatches, 843
uncompared entries**. The comparison preserves repeated keys and compares only
known string, bool, token and 32-bit integer representations. Fixed-point,
date/float semantics and differing/unlabelled shapes are explicit gaps, not
assumed zeros or successful matches. CPopJob type and full saved relationship
refs agree, qualifying the previously missing object-table mapping. Its
workforce fields still remain raw 64-bit payloads in this oracle. No command
capability is promoted by the partial comparison. Complete raw captures,
decoded trees and `partial-oracle.json` are retained under `evidence/object05`
(the latter generated locally from the downloaded archive).

Legacy helper global recovery separately found consistent relocation evidence
from unchanged native bodies for CurrentGameState, CheatManager, building-type
database, market currency, AI/economy/template vtables and carrier dispatch.
`evidence/legacy-world-global-audit01.json` records every supporting reference;
those findings do not yet enable the old raw-memory ReadOnlyWorld on 4.5.4.
The optional remote parser-file census blocked in filesystem I/O and was
terminated by exact owned PID/pidfd (3215542/start72318949). No game was affected;
the already available local CWTools parser completed the independent comparison.

### Source09 Legacy Read Projections

The legacy `ReadOnlyWorld` now selects an exact Build-ID/SHA-256 pair through
`native_world_layout.py`, with a separate generated 4.5.4 evidence table. The
table contains 65 explicit code anchors and 12 data anchors; it does not apply
an address delta or search for signatures at runtime. Original 4.5.2 evidence
keys remain unchanged. Every actual helper still compares current mapped bytes
before interpreting members. SDK-generated object/definition database locations
are already version-specific and are deliberately not translated again.

The substantive member-layout change is CPopJob's Colony backlink, `0x1b0` to
`0x218`. Both Country derivation and definition-context membership use the
reviewed offset. The folded CPopFaction setter is verified against its current
Initialize body, which stores the full Country ref at `+0x20`; it is not resolved
from a non-unique four-byte match. Validation-bypass controls remain forced false
using the current validator address. Unknown identities/anchors fail closed.

Source09 archive has 1176 files, SHA-256
`682bddc1f7962f776d950ac82d6631348a27e5e3242a6a958cd2f9f589ffef07`.
Staging verified every file and confirmed no Native C++ delta from source08;
the live reader test therefore reused the exact Native08/Headless08 libraries.
`world06` exited after a test-script assumption that every saved family exists
failed at the absent `pop_factions` section. The corrected `world07` captures
each result immediately, distinguishes absent save sections from native DB
enumeration, and retains both failures without replaying any action.

Actual `world07` results: **59 live code signatures, 43 successful read queries,
four unavailable queries, zero action Posts**. This covers current resource
stocks, market quantity units/currency, construction positions and membership,
job definition membership, design membership, fleet templates, designation,
queues, HumanAI and typed Country/controller relations including full-generation
refs. Native market currency is `trade`; two lots correspond to 200 minerals,
50 alloys or 200 food in this exact fixture. Costs/fees remain unknown here;
these quantity observations are not transaction execution evidence.

Independent CWTools parsing of the same frozen save matches all **11 explicitly
saved resource stocks** to the native raw values at scale 100000. Omitted saved
resources are not assumed zero. The four unavailable results are Colony8 owner,
Colony8 designation, Planet2107 controller, and PopJob200 owner. The saved job
links to Colony8, whose carrier is Planet1222 and whose population is pre-sapient;
the save has no designation. Planet2107 is an astral scar with no saved owner or
controller. The three Country-resolution failures imply the null full ref under
the unchanged u32/reference guard; the review explicitly labels that as a
control-flow deduction, not a directly logged memory value. No unknown owner
was converted into an empire, enemy or neutral authorization. These four results
are not counted as successful positive queries or full capability parity.

Game3253361/start72544586 and Xvfb3253357/start72544555 exited. The immutable
archive `evidence/world07-export01.tar.gz` has SHA-256
`771806bc9365bd251fdb4845b5f79f9bd42f5de8fa0264ce7889c8f6fd76728c`.
`world07/independent-review.json` is the separate local save oracle, with the
original failure/summary unchanged. Earlier world06 identities also exited.

The market intent witness now obtains its multiplier proof from the same exact
world profile, requiring candidate/recipe/profile Build-ID equality. It no
longer rejects a matching 4.5.4 intent solely because a constant names 4.5.2;
resource/actor/direction domains and fresh execution-time checks are unchanged.
This application change has offline coverage but has not yet received a new
4.5.4 transaction Post in the source09 experiment.

Combined local regression including construction-search tests: **2269 passed,
zero failed, one Windows skip, 1198 subtests passed** (`combined09-corrected.xml`).
The skipped Linux-listener case was exercised in the unchanged source08 Linux
launcher suite. An initial regression failure was a `__new__` test fixture that
omitted the newly required explicit layout; the fixture is now complete, with
no production fallback. A new market test initially used the wrong dataclass
field name (`identity` instead of `snapshot`); its corrected run passes. Original
failure XML is retained. Remaining fleet-role evidence promotion and all-command
effect coverage are separate work; this read-profile restoration does not grant
unexecuted commands or establish full 4.5.4 parity.

## Source10 Synchronous Guard Integration

The Astra scope delta was integrated as 13 focused file patches, not whole-file
copies. Its patch SHA-256 is
`e302bea68f76a8044dd2f7f819833c977b0b0a61ec380a7d8cfa81bedcb2fba6`.
Source10 freezes 1176 files, archive SHA-256
`7aa9629567fac083303030452bbe69a29397458de7c082075259b862cb45d1d6`.
The new execution scope shares the Hook/Post admission gate. Closing is
published before waiting for an admitted synchronous operation, preventing
repeated Step admission from starving the transition. Unknown outcomes are not
replayed. The original final Post ownership contract is unchanged.

Both exact Native builds passed **8/8 CTest**. Standard 4.5.4 Headless compiled
with the pinned disconnect repair and no multiplayer laboratory verbs. Native
SHA-256 is `a20d4dcf4d06d1eac19ec77c418b319037651ab4e7b3c531b59509c6b409ef0d`;
Headless SHA-256 is
`eb723966ac3792f39b98702fd43dde2df51b99da98b05ddf0a2248be0a8fb198`.
Build commands and logs are under `evidence/build10`. The initial driver failed
before source extraction because its generated Path expression lacked grouping;
`build_candidate10b.py` corrects that test-driver error without rerunning a game.

New Native exports are `iag_multiplayer_execute_guarded` and
`iag_headless_set_pause`. Pair the newly rebuilt libraries. Asynchronous XTest
verbs fail closed; validation uses the existing qualified CPauseGame producer,
observes the resulting pause state, and never retries an unknown Post. Galaxy
view now uses AbortObjectFocus followed by LeaveSystem, rather than synthetic
held input. These adapters do not change ordinary Stellaris UI or networking.

Real 4.5.4 `guard11` acceptance confirmed load, galaxy view, rejection of
`key space` without date advancement, native pause on/off/on, Broker research
submission and a changed research state (`tech_space_science_1`, live_verified).
Only after the receipt settled, Step7 advanced 2201.01.02 to 2201.01.09 and
confirmed paused. The final save SHA-256 is
`182afbd6f5eb55179561138e9858a54e93d91d2362be04443e1cbf97ef536fc5`.
Game3293165/start72776862 and Xvfb3293160/start72776831 exited. The preceding
`guard10` script mistakenly expected the rejected input to return normally;
the command API correctly raised with a stored rejection receipt. That run
saved and exited; guard11 explicitly checks the failure receipt instead of
weakening the guard or retrying the input.

Combined local regression: **2270 passed, zero failed, one Windows skip,
1195 subtests passed**, 104.61 seconds (`combined10.xml`). Linux independently
passed **20 tests / 5 subtests, zero skips**, including the Windows-skipped
listener test. The first Linux invocation omitted the existing isolated pytest
dependency directory; the corrected PYTHONPATH uses that directory without
changing the production interpreter or installing packages.

The existing bounded relation analyzer also ran against the exact 4.5.4 ELF
and recovered symbol map: 15 classes, 138 entries, 144 unresolved records in
33.99 seconds (`evidence/relation10b`, schema SHA-256
`075e7683f3f54013faf17151e68870e835dca9dec7b219dd809d07a65a320aac`).
This is static relation evidence, not complete runtime graph coverage or new
execution permission. The original 4.5.2-only Fleet/Ship typed witness and role
promotion still require separate 4.5.4 qualification.

Multiplayer acceptance remains separate. Retained peer logs show no running
Steam and `API loaded no`; identical cached minidump IDs are not authenticated
accounts. Host/Join Hook hits and sticky rejection were observed, but successful
two-peer joining, MP save restore and hotjoin have not been demonstrated. Neither
a firewall cause nor an already authenticated first peer is established.

## Source11 Generic Operator Observation

The first market intent acceptance exposed another real legacy ABI dependency:
`PhaseTwoOperator` constructed ProcessObservation with the 4.5.2 World-global
RVA. On 4.5.4 this raised `OSError: [Errno 5] Input/output error` while reading
`/proc/<pid>/mem`, before validation or any trade Post. `market13/failure.json`
records the full stack; its exact game/Xvfb identities saved and exited.

`native_operations.py` now selects the existing exact Build-ID/SHA layout before
opening an operator, also checking the Runtime catalog build. The read-only
`phase2_research.watch` path uses that same profile. No exception fallback,
guessed RVA delta or memory-write permission was introduced. Both versions use
their reviewed World-global location; the proven GameDate member remains 0xc0.
Tests cover both identities, original452 address retention and mixed identity
refusal before any filesystem/client/observation access.

Source11 archive: 1177 files, SHA-256
`2062397e0ae958111c6bcb152111890a39aaf861b123eb5c2317b30a73b3ea54`.
Staging verified every file and unchanged Native compiled inputs before reusing
the exact Source10 Native/Headless pair. An SSH timeout interrupted monitoring
during upload; the original upload eventually completed successfully and its
hash was verified. No staging or game launch was replayed on an unknown result.
Focused regression passed 31 tests / 5 subtests. Combined regression passed
**2273 tests / 1195 subtests**, zero failures, with the one Linux-only listener
case separately passed on Linux. The earlier market12 driver omitted recipe
version1 before storing its version2 refinement; that test driver now records
both immutable versions consecutively instead of weakening the Store contract.

## Source14 Market Quantity And Actual Effects

The next isolated run, `market14`, exposed a different pre-Post rejection:
`constraint_plan_scalar_without_recovered_domain`. The constructor recovery
correctly recorded Factory's multiplier sample 1, but generic validation treated
that sample as a closed enumeration. The directed market query had already
established resource-specific quantities through native GetAmount. No trade was
posted in that failed run; it saved and exited normally.

`sdk_probe.cpp` now recognizes the existing immediate buy/sell multiplier as a
positive signed-32-bit constructor input, only for the exact market profile,
command/class, IsValid address, 0x40 command layout, i32 field at 0x38, and audited
constructor bytes. Both real ELFs independently prove that the constructor copies
the integer argument into that field. Other scalar candidates and commands are
unchanged. Native IsValid still decides current affordability and legality.
`market-quantity14.json` SHA-256:
`4d9dad7ea61f37db370d660be90c7d96503af0bbe1f11de63e7bd2a91850e70b`.

The isolated `market16` acceptance used Source14 through the real intent query,
recipe, Broker and Session path, with no model-side candidate pagination:

| Trade | Native amount | Observed stock delta | Observed trade-currency delta |
| --- | ---: | ---: | ---: |
| Buy minerals, lots=2 | 200 minerals | +200 minerals | -262.6 trade |
| Sell alloys, lots=2 | 50 alloys | -50 alloys | +139 trade |

Both receipts are `live_verified` / `effect_verified`, with actual Post,
acceptance and ExecuteSync correlation. Post counter advanced 0 -> 1 -> 2;
duplicate requests returned their existing receipts without further Posts.
Pending requests were empty. The date remained paused at 2201.01.02. Research
resource counters also changed during engine updates, so this is not a claim
that every unrelated value remained invariant. The final save SHA-256 is
`9a8e6d93f5081bf8639f3d63d807bfd7610542e9913a0c84d69adf52bbf53c1d`.
An independent `/proc` PID/start-tick audit confirmed the market14/16 game,
Xvfb and market16 driver identities absent, and rehashed the final save.

Source14 reconstructs 1177 independently hashed files from immutable Source11
plus three reviewed deltas. Archive SHA-256:
`93ba560323371a9c4c398e8d70fc5e7a274902e36193346432292794a8f0401c`.
Native454 SHA-256:
`5cb0104d8408a4d7231244a5c0961fa46fdc2a47da4e14768fe628da86c6bc2e`.
Headless14 retains the Source10 hash. Both Linux versions passed **8/8 CTest**,
with the explicit matching SDK and constructor headers. Windows built all
targets and passed **7 tests, zero failed, one Linux-ABI-only skip**; that ABI
test passed on both Linux builds. Windows Post now checks the shared boolean
admission result, destroys a rejected untransferred command, and never marks it
posted. This fixes both `/WX` C4834 and false posted-state reporting; it does
not qualify unsupported Windows multiplayer hooks.

Initial Source12/13 transfer, test-fixture and build failures remain separate:
Source12 was uploaded but not extracted or launched; Source13's large archive
upload was incomplete and was not reused. Small verified deltas reconstructed
Source14 instead. The initial boundary test dereferenced an empty parse result
for signed-32 overflow; the corrected test asserts that parsing rejects it.

Reproduction drivers are under `.runtime-evidence/native454-full-20261115/`:
`build_candidate14.py`, `audit_market_quantity14.py`, `market_acceptance16.py`
(reusing `market_acceptance12.py`) and `collect_acceptance15.py`. The server
prefix remains `/media/nostalgia/data_disk1/experiments/ogas-native454-full-20261115`.
The 350-file acceptance export was downloaded and independently hash-verified:
`acceptance15-export.tar.gz`, SHA-256
`26e3612edc45c1d9227923f6430d826801ed51f1e86db8ef2f9442cad64efd4d`.

## Fleet/Ship Relation Recovery15

`sdk_recovery/fleet_relation_profiles.py` supplies exact 4.5.4 addresses/bytes
for the existing typed relation proof. No runtime ownership authorization is
added by this profile. `relation_schema.py` retains separate 4.5.2 addresses,
requires matching typed reader/mutation destinations, Writer member/token,
Ship getter database and generation comparison, and now accepts an explicit
`--symbol-map` for stripped ELFs. The map loader verifies full ELF SHA/Build ID.
The missing CShip Writer symbol was recovered from the already audited primary
RTTI Writer profile and full-function hash, not guessed from a relative offset.
The original pass03 symbol artifact is unchanged.

Real ELF verification recovered both CFleet -> CShip and CShip -> CFleet on
**both versions**. The full 4.5.4 analysis now has 152 entries, 15 classes and
164 unresolved records, schema SHA-256
`110606d93617f7eb2220dd9363104fdf918a037ea2df3a27d1db0f1346d9de98`.
The count increased in part because CShip's Writer is now analyzed. Unresolved
records are not discarded or reclassified as complete. The required direct
CColony -> CDistrict edge remains unproved in this generic relation analyzer;
the separately verified construction path is not evidence for that edge.

Profile regressions reject every changed instruction witness, wrong destination
type, mismatched member/token and unknown build: **52 tests / 13 subtests
passed** with the existing relation/local-serializer suites. Full combined
regression after supplying actual saved fixtures, CWTools, C++ codec and the
coordinate-capable catalog report: **2292 passed, zero failed, one Windows-only
Linux-listener skip; 1195 subtests passed**, 122.77 seconds (`combined15-final.xml`).
The unchanged listener test was also rerun on Linux Source14 using unittest:
**17 passed, zero failures/skips**, 0.112 seconds. Earlier omitted
optional environments and the wrong preflight report are recorded in separate
XML files; no skips, assertions or production defaults were changed to hide
them. Reproduce with `run_regression15.ps1` from the repository root.

This static typed-edge recovery does not qualify the still-4.5.2-only Fleet role
ruling, leased fleet semantics or every fleet command. Same-Idle manager and
native owner/controller getter evidence must be checked independently before
promoting those roles or compiling their recipes for 4.5.4.

The subsequent isolated `fleet18` test obtained a complete **single-Idle
53-object snapshot**, including 136 Country manager records. An independent
parse of the exact paused save matched every country's manager membership;
actor0's **9 fleets and 11 ships** matched, including every Ship -> Fleet
backlink. All nine current owner/controller getter values matched Country0
at the independently recovered 4.5.4 RVAs 25129056/25123968. No action was
posted, no date was advanced and no role was promoted. Its graph has no
unresolved nodes. This is positive runtime relation/read evidence, not an
execution receipt or a test of leased fleets.

The existing Python role qualifier still deliberately fails closed with
`fleet_role_build_unqualified` and `owned_getter_mismatch` /
`controlled_getter_mismatch`: `native_fleet_roles.py` and its recipe consumers
still pin the 4.5.2 ruling/getter RVAs. The live values themselves are not
mismatched. A build-specific role-ruling integration, leased/foreign-control
qualification and recipe/execution verification remain required; do not remove
the checks or reuse the old ruling hash for 4.5.4.

The first `fleet17` test used the graph API's default `read_only` label with a
Validator-issued `research` token. Native correctly rejected enumeration with
`native_read_grant_mismatch`, before any action Post. `fleet18` explicitly uses
the token's existing research grant; production permissions are unchanged.
Both instances saved/exited. An independent identity audit confirmed game
3380659/start73291693, Xvfb3380656/start73291663, game3384614/start73316387 and
Xvfb3384585/start73316355 absent. The immutable 40-file archive including the
failed first test, raw batches and independent audit is
`evidence/fleet18-export.tar.gz`, SHA-256
`414745e03e47bc13da5d71cf3f675f94d100e33d7f09eb21db7e68159a2d4145`.

## Full Compatibility Inventory And Fleet Qualification24

The subsequent `fleet22` late-game audit resolves the role qualification gap
above. See `FLEET_ROLE_RULING_4_5_4_20261115.md` for the exact binary, SDK,
getter addresses, saved manager records and independent Native observations.
The save distinguishes `lost_control` (0x41c6) from `leased_out` (0x41a1).
Both observed delegated records require the live controller to match the
recorded debtor; numeric membership alone grants no control. Ordinary records
were checked against live owner/controller getters. Actor 0 had 220 ordinary
pairs and one lost-control pair; actor 16777224 had 24 ordinary pairs and the
leased fleet, independently corroborated from its owner's context. The
4.5.2 profile remains separate and unchanged in behavior.

Five successive Headless saves were immediately readable with identical hashes
after moving the success acknowledgement behind autosave-file relocation.
This fixes the observed save ACK race, not the Native execution protocol.
The audit issued zero action Posts and zero Steps and both owned processes
exited. Evidence is `evidence/fleet22` under the existing full-compatibility
experiment root.

Source24 freezes 1183 files; archive SHA-256:
`85d10cf0137d09da1180605bd6f6b529997cfc0eaae9407c37f93f3f6198c1f7`.
Its Native C++ sources are byte-identical to Source23, which passed **8/8
CTest tests on each Linux version**. The matching Native library hashes are:

- 4.5.2: `d96981c2d8930c79990e4012556d006c8598793a27ba604cad3707d28cf9e258`.
- 4.5.4: `3721784a78d68179b1852af17075303424667dd00c4a887b8e16b1a7b23b994a`.

Source23 integrates the reviewed multiplayer guard and multi-empire backend
deltas. Its combined Python run passed **2332 tests and 1195 subtests**, with
one Linux-listener test skipped on Windows. Running that suite on Linux
Source24 passed **17 tests, zero skips**. Later profile/CLI checks passed
64 tests. These regression results do not establish live command parity.

The stripped-ELF rule compiler now accepts the existing exact-identity-checked
`--symbol-map` input. The real 4.5.4 compilation covered 351 commands, 378
content files, 25 Native rule paths and 21 Native guards. The effective game
content and DLC context remain checked at runtime; no rules were borrowed from
an unmatched binary or unconfirmed Mod load order.

`compatibility-inventory26.json` compares the actual SDKs and runtime manifests:
both contain 351 commands and 48 registered tools, with no missing identifiers.
`galaxy_configuration_command` and `spawn_cosmic_storm_command` have changed
parameter layouts. The read-only 4.5.2 frontier ledger also identifies 11
effect-verified and 57 dispatch-observed command types for targeted revalidation.
This ledger is not the entire historical acceptance record; separate FTL,
market and construction evidence remains applicable to the acceptance inventory.

Full parity is **not yet established** by these counts or the fleet ruling.
The current `catalog27` test evaluates all 351 commands against one frozen
late-game world and separately journals selected baseline actions through
Broker. Its predecessor `catalog25` stopped before evaluation because its test
driver omitted the owned-launch marker; the existing frozen-window gate
correctly rejected the operation. The driver was corrected, not the gate.
No Post or Step occurred in that failed test; its final save and exit records
remain in `evidence/catalog25`.

## Integrated Source41 And SDK48 Recovery

The completed `catalog29` read-only matrix evaluated all 351 commands in the
same paused late-game world: 73 parameter-resolvable, 107 resolver gaps,
39 Native-valid, 68 construction gaps, 58 non-gameplay and 6 rule failures.
No Post or Step was issued by that matrix. These categories describe that
world and resolver coverage, not universal command availability.

The subsequent `catalog32` used existing Broker dispatch for baseline commands:
27 real action Posts, 5 effect-verified and 22 submission-verified only, zero
Steps and no pending unknown receipts. The five confirmed effects were
`destroy_fleet_template_command`, `set_autopick_leader_traits_command`,
`toggle_ai_needs_stations_command`, `toggle_include_in_army_builder_command`
and `track_all_situations_command`. The final date stayed 2389.08.16. The
saved artifact SHA-256 is
`13c834587b38fa37b53663c1fca162ac5435251617e68ba7a30cb078e38a69ab`;
both owned processes exited. Earlier driver scope failures remain separate
failed runs, not execution evidence. The independently collected 16,720-file
archive `evidence/acceptance30-export.tar.gz` has SHA-256
`dcc734bb7478143c06111cf6e06f97ef753de1421419d510f623e9812bdf5f00`.

Source41 freezes 1191 files and includes the reviewed per-actor read contract,
typed Colony/Planet correction, multi-empire Provider serialization and the
tested labelled-Writer recovery helper. Both Linux Native builds passed 8/8
CTest. The source archive SHA-256 is
`6ac967faf9f92d54ac330d0f0d12401cb2163bde2365b34848be22ce8992e44e`.
The `actor_status` operation is independently verified in actual Headless
sessions on both game versions, including actor-specific research, rejection
of stale/unbound requests, zero Posts and byte-identical before/after saves.
This is not a substitute for the separate two-AI execution acceptance.

The initial full Python regression reported 2507 passed and one failure: the
military visible-map fixture expected 366 systems and received 361 after the
Colony identity correction. Raw-save investigation proves the five removed
systems (120, 309, 316, 495, 534) were undiscovered/unowned Colony-ID aliases,
not legitimate authorized-map losses. The updated regression reconstructs the
entire authorized set and checks every alias, retaining the lane/fleet checks.
After integrating that test and the adjacent-movement effect scope correction,
`combined58-final.xml` reports **2510 passed, zero failures, one Windows-only
Linux-listener skip and 1195 passing subtests**, 121.95 seconds. The listener
suite has separate Linux coverage. No test was deselected or downgraded.

Static recovery then restored five missing command factories by matching each
complete function body and its own command vtable reference:
`cancel_terraformation`, `create_fleet_command`,
`set_expansion_flag`, `sync_players_request_command` and
`toggle_ai_needs_buildings_command`. Only these five command metadata records
change against the previous 351-command SDK. Recovering an infrastructure
factory does not grant permission to execute it.

The independent `sdk48` has fingerprint
`6a7e4355139ddc500edbe1f060ff22332caf0fa29fad4e61280260340f60bb15`.
Building frozen Source41 against it passed CTest; the resulting Native library
SHA-256 is `cfdf8015ce89168329f323c6f3d276c2382e73022658c2cff451172c1387e007`.
The older SDK/library directories, 4.5.2 baseline and the other agents' test
instances were not overwritten or hot-replaced.

Labelled serializer calls, exact RTTI virtual tables and current constructor
data flow restore the missing generic relation families. The `pop-relation53`
schema has 179 entries, all ten required edge families, and 184 explicitly
unresolved records. Comparing `(owner, element, cardinality, token_path)` against
the actual 178-edge 4.5.2 schema finds no missing baseline edge; 4.5.4 additionally
exposes `CCountry -> CSector` at `[13114, 13210]`. This is static typed-path
coverage, not evidence that every relation instance has been read successfully.
Its SHA-256 is
`67d3a4483c7bfb1f83b97d97ded134be2286cd9b76c32ef7fd71bd04ee973e98`.
The PopGroup species edge is derived from the actual 4.5.4 embedded-key vptr
store and Writer, not copied from a 4.5.2 member offset. The initial diagnostic
incorrectly expected the still-unnamed owner vtable in a named-symbol-only
helper; the corrected diagnostic checks actual dominating stores. A subsequent
missing Python import path was fixed for schema generation without replaying
the successful symbol-map write.

`catalog54` loaded the new library but stopped before binding because its old
RuleKnowledge SDK fingerprint did not match. `knowledge55` was rebuilt using
the exact SDK48, binary and observed DLC set. `catalog56` then passed that
preflight, but its first read-grant attempt was rejected because the compiled
object Writer profile still pinned the former SDK and the catalog consequently
did not advertise object read grants. Both instances saved/exited without
candidate execution or Step. All 18 Writer/vtable/database profiles were then
requalified against SDK48 in `object-profiles61`: exact ELF, complete Writer
bodies, actual RTTI/virtual-slot evidence and unchanged database records were
checked. Only the generated SDK/evidence pins changed; no identity gate was
relaxed. Source62 passed both versions' Native CTest (8/8 each). The previously
Windows-skipped listener suite also ran on Linux: 17 passed, zero skips/failures.
Static recovery, builds and counts alone do not establish full 4.5.4 execution
parity. Galaxy-configuration and cosmic-storm changed layouts remain
separate ABI investigations owned by agent A; agent B owns multi-empire live
acceptance and the map projection investigation. Each line may keep at most
one isolated Headless instance when useful, with independent ports, saves,
process identities and resource checks. No instance may adopt another line's
process or replace its loaded library.

## SDK48 Live Matrix And Probe Pairing

The `catalog63` actual frozen-world matrix completed all 351 entries in
291.28 seconds: 75 parameter-resolvable, 107 resolver gaps, 40 Native-valid,
64 construction gaps, 58 non-gameplay and 7 rule failures. Object read grants
and complete fleet-role domains were confirmed before evaluation. No Post or
Step occurred during the matrix. Newly recovered factories are not all legal
in this fixture: create-fleet and cancel-terraformation had no positive result,
and set-expansion-flag failed its current rule. Agent A's independent 4.5.2
same-save matrix also found no positive create-fleet/cancel-terraformation
candidate and reproduced the building/Colony registration rejection.

In catalog63's later execution phase, one `retract_slave_from_market_command`
Post returned, but capture correlation reported
`request_writer_digest_or_sdk_mismatch`. Both actual member digests equal
`f6fef0d6d820f09440cbd82d23c69845b25935d4661c7b811315a5cfa3bbc568`;
the Probe was still compiled against SDK779c while Runtime used SDK48. The
request remains unknown, not reclassified or replayed. No later command or
Step was issued. The normal final save is
`runs/catalog63/saves/catalog63-stop-0b1fb763/autosave_2389.08.16.sav`, SHA-256
`ea741cb5cbdc0fd69b309a11bc88b9c9ca0d7eda74eeb1926a5dbf1c29e4c93c`.
Game 3661985/start74758799 and its owned Xvfb exited.

The research CMake project now has an explicit
`iag_stellaris_command_probe_4_5_4` target and the same consumed-ownership test
compiled with the exact 4.5.4 hook profile. Build the selected version in its
own directory with `IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER` pointing to the
same generated header used by Runtime. The separate probe64 builds passed
both version tests (1/1 each); the matched SDK48 Probe SHA-256 is
`1d1afcc25ed09e6231b83dd72b1d6676e4c452fa21562894763b3de70de47bd8`.
Build commands, logs and SDK/header/profile/library hashes are in
`evidence/probe64`.

`Validator.bind` now checks an enabled body-capture Probe's actual startup
header (PID, Build ID, SDK, schema, body and Clone capture) before probing or
binding execution authorization. This detects the demonstrated packaging
mistake before any Post, rather than discovering it during reconciliation.
Non-capture runs retain their existing behavior. Focused regression:
`test_headless_validation.py` plus `test_command_bodies.py`, 78 passed and
52 passing subtests; no skips or failures. No frontend/API contract changed.

The cold `catalog65` session then used Source65, Native62, SDK48 and Probe64
with that preflight. It loaded catalog63's exact final save, did not replay its
unknown request, and tested only `toggle_ai_needs_buildings_command` rather than
repeating the 351-command matrix. Result: one real Post, `playable_verified`
with the existing actual-effect check, zero Steps and no pending requests.
Final save SHA-256 is
`8f42895147cd5692cab1291f1259f08ead150a3b2d2d18d0faaeed3cf90f0199`;
game3705184/start74960525 and its owned Xvfb exited.

Independent comparison `same-save-catalog66.json` matches command names across
A's actual 4.5.2 matrix and catalog63: 340/351 statuses equal; the 40 Native-valid
command sets are identical (zero lost or gained). The eleven differences are
nine naming commands with unresolved embedded-value lifecycle proof and two
coordinate commands. They are not dismissed on the basis of aggregate counts.
Agent A owns the nine naming-command read-only lifecycle observations; main
owns coordinate proof and combined SDK integration. Historical 4.5.2 validity
is never imported as a current 4.5.4 grant.

For coordinates, all required ABI functions were already recovered except an
unreferenced duplicate `RandomizeDisplayHeightIfSet`. A strict attempt to prove
that duplicate by exact callers failed with two equal bodies and no caller
anchor (`coordinate68/audit.json`); no symbol or address was guessed. The shared
recovery now proves the same reciprocal conversion in the actual coordinate
vtable's `InitPostRead` and verifies its membership in that vtable, in addition
to all existing Writer, constructor, flag and numeric-conversion checks.
Actual static runs on both exact ELFs (`coordinate69`) recover size40, scale100000
and both existing native CalcFTLPointWith providers. This is value-ABI recovery,
not another navigation execution acceptance. Local combined focused regression
is now 98 passed plus 52 passing subtests, zero failures/skips. The original
4.5.2 SDK and binaries remain unmodified; the new proof awaits the next combined
4.5.4 SDK and matching profile/Probe/knowledge build.

## SDK71 Integration And Targeted Headless Recheck

The isolated Source71/SDK71 build now combines the coordinate finalizer proof,
A's three galaxy enum converters and typed cosmic-storm constructor, and nine
same-ELF naming-command lifecycle observations. Existing `refine_catalog`
accepted all nine actual construct/populate/IsValid/destroy observations; no
lifecycle flag was assigned manually. Their original fixture produced six
Native-positive and three Native-negative tuples, with zero Posts/Steps. Only
lifecycle evidence transfers, never historical object bindings or legality.
The raw report SHA-256 is
`fcd7409e5307d840efadaa1f44281a72b3fa1f950ef7b733205ec33341ae4ed0`.

SDK71 fingerprint:
`586a45c682b24d63b4572bcf0e5b4ffd6722370efe9a68a6d23ab1f5e91ba69a`.
There are still 351 Commands, 1036 serializers and 1429 globals. Typed constructor
recovery has 348 entries, 154 experimental binders and 159 raw-allocation binders;
these are static counts, not new execution grants. All 18 object profiles were
requalified; the generated shared header changes only its SDK/evidence pins.
The regenerated 179 relation entries are identical to the prior schema. Rule
knowledge was rebuilt from the actual observed 24-DLC content set and exact SDK.

Matched artifacts under `ogas-native454-full-20261115`:

- Runtime: `build/4.5.4-71/libiag_stellaris_native_runtime.so`, SHA-256
  `1f30469e2dfb51be578c4d4fa41ffd04e837a66e41126045d84f1033554c8776`.
- Probe: `build/probe71-4_5_4/libiag_stellaris_command_probe_4_5_4.so`, SHA-256
  `0a5a7e77f2093fc5335288735b4d16345384c69bce52e2c57b66ad5e7fa25691`.
- SDK header: `sdk71/stellaris_linux_sdk.hpp`; typed constructor header:
  `sdk71/qualified-constructor-plans.hpp`. The copied earlier unqualified plans
  are provenance only and must not be selected when building SDK71.
- Object profile proof: `evidence/object-profiles71`; relation schema:
  `evidence/relations71/schema-454.json`; rules: `evidence/knowledge71`.

Build71 initially omitted `IAG_NATIVE_RUNTIME_BUILD_TESTS=ON`: CTest returned zero
tests, which is not a pass. The separate `build/4.5.4-71-regression` tree then
explicitly enabled tests and `--no-tests=error`: **8 passed, zero failures/skips**.
Probe's selected ownership test passed **1/1**. No loaded library was overwritten.
Other corrected staging failures were a missing `iag_native_runtime` include-path
component, exclusive-output rejection of copied SDK70 constructor plans, and a
missing subprocess `PYTHONPATH`. None issued a game action.

`catalog72` loaded the exact matched pair but the disposable driver selected its
ordinary domain provider instead of the generic capability provider. Its
`using_operator` AttributeError stopped before candidate evaluation; save and
exit succeeded. `catalog73` corrects only that explicit driver selection, uses a
new independent world and port 19473, and checks the eleven previous differences.
All eleven now return the same resolver-gap status and reasons as 4.5.2: nine
require caller-supplied names/titles, two require actual coordinate domains.
The previous construction/lifecycle gaps are gone. The targeted matrix took
33.21 seconds, with zero IsValid calls, Posts or Steps and no pending requests.
It is an actual Headless compatibility recheck, not coordinate execution proof.
Final save is `runs/catalog73/saves/catalog73-stop-c8e89f82/autosave_2389.08.16.sav`,
SHA-256 `ea741cb5cbdc0fd69b309a11bc88b9c9ca0d7eda74eeb1926a5dbf1c29e4c93c`;
game3765685/start75262779 and Xvfb3765680/start75262748 exited normally.

A's separate ledger audit identifies 67 historically executed types, not 351.
Thirty currently have matching-or-higher evidence; 37 need fixture-specific
execution/effect acceptance. The shared building/Colony context rejection and
new empty-fleet-template effect attribution are concrete remaining work; an
unknown catalog63 receipt remains unknown and is not replayed. B's real05 also
proved country1 native AI still submitted commands before Step, so multi-empire
exclusive control is not yet accepted. B owns the per-country Native management
repair; A owns template-effect auditing; main owns remaining Native compatibility.

The subsequent template audit identified catalog32's exact new empty template
`469762062`, solely owned by Country 0, with unchanged prior templates and one
Post. The actual request used `is_human_request=false`. Existing effect coverage
only selected the true-human alias and required a true saved human flag. A's
two-file repair has now been integrated into the shared tree: the generic create
command uses the same bounded effect snapshot and matches the actual canonical
request flag. Native authorization, alias/risk and old receipts are unchanged.
Real-record offline replay changes query/effect detection from false/false to
true/true; it is not a new game operation. Main integration regression passed
122 tests plus 60 subtests with zero failures/skips. The original dispatch-only
receipt stays intact; this separately attributed save proof closes its historical
effect-evidence gap. The 30/37 audit counts above are the prior frozen inventory,
not a claim that the new matcher has already been deployed in another instance.

`building74` then closed the positive building-toggle execution gap using the
existing current Native Country/Colony/District/Zone/Building membership query.
It found 22 owned building tuples and retained an eight-validation budget. The
first two tuples were Native-negative; the third was Country0/Colony134/Building1480.
The unchanged ownership gate, fresh Native IsValid, Broker and matched capture
confirmed one Post and actual scalar-bit change `false -> true`, receipt
`membership74-post-10708310bbe64807a2bcf7fb53fb95a4`, `playable_verified`.
No Step or unknown request followed. The original generic matrix had combined
Colony0 with Building33554432 without an established relation; its rejection was
not a reason to weaken ownership validation. This fixture acceptance supplies
the real membership tuple; it does not claim the generic unresolved recipe has
automatically learned every building relationship.

Final save: `runs/building74/saves/building74-stop-f48b960c/autosave_2389.08.16.sav`,
SHA-256 `8b5c4420b2362bbb3ed63f3bcd87c77690c27655510621f6d132dd0c9704d031`.
Game3784617/start75367030 and Xvfb3784615/start75366998 exited normally. Combined
with the independently attributed template evidence, both missing old-effect
cases in the prior audit now have effects established. Remaining historical
dispatch-tier fixture coverage and multi-empire native-AI exclusion are still
separate unfinished work.

## Current Definition Domains And Owned-Subject Acceptance

Source76 addresses a shared discovery omission, rather than changing either ELF ABI:
`research_parameter_sources` already had recovered definition-pointer metadata and
the exact Native definition databases, but only supplied reference/scoped-ID
domains. `research_candidates` therefore rejected `CJobType` and
`CBombardmentStance` pointer parameters as `field_source_unrecovered`. It now
consumes current definition keys through the existing bounded `world.definitions`
reader and immutable `NativeValueDomain`, bound to the exact invocation identity.
The result remains `relation_unknown`, never a legality or authority assertion.
No pointer address is accepted from the caller; existing construction, ownership,
fresh IsValid, Broker and execution checks remain in place. Model-side paging is
not introduced. The same source fix applies to both version-specific databases.

The isolated source76 delta contains those two Python files, the preceding
template-effect fix, and its new definition-domain regression. Native71/Probe71
binaries and SDK71 are unchanged. Local focused integration: **217 tests and 75
subtests passed, zero failures/skips**. Linux source76: **89 tests and 28 subtests
passed, zero failures/skips**. The first Linux invocation used the production
broker venv, which lacks pytest; the corrected invocation adds the existing
multi-empire test-only dependency directory to PYTHONPATH without installing or
changing production packages. The initial local fixture omitted the definition
type because its generic field helper clears non-reference `ref`; the fixture
was corrected to the actual semantic constructor contract. Original failure XML
and Linux failure log remain separate from passing runs.

`owned-subjects75` exposed a test-driver mistake: it attempted to obtain a valid
Country for every Colony in the global database, including objects without a
valid current Country. The strict object resolver rejected that lookup before
validation or submission; save and exact-process exit succeeded. No ownership
check was weakened. `owned-subjects77` instead reads Country 0's actual Native
Colony list and its typed Country-to-Army relation, and independently checks the
owner of each selected member. The world contains 219 Colonies and 2717 Armies;
the current actor has 21 Colonies and 118 Armies.

Eight current owned Colony tuples were Native-negative for
`increase_planetary_ascension_tier`: zero Posts, with no claim that the remaining
Colony domain is illegal. The first owned Army tuple was Native-positive.
`subjects77-post-4235a85de5624da9b559b249395df91a` went through the existing Broker,
one Native Post and matched execution capture. Its original receipt remains
`submission_verified`/`execution_observed`, because the automatic Army effect
query is not implemented. Independent save comparison shows the exact requested
assault Army `50332388`, owned by Country 0, changed health from 360 to 0. The Army
record still exists in the paused save; record removal is not claimed.

There were no Steps or pending unknown requests. Final save:
`runs/owned-subjects77/saves/subjects77-stop-8112bce9/autosave_2389.08.16.sav`, SHA-256
`cccc80105a5120c2fb309f207ba7aec66f9844e07bd48053630c08f9c5971ef4`.
Game4138319/start77611400 and Xvfb4138304/start77611368 exited normally. The two
definition-backed command types then received a separate current-world catalog
recheck in catalog78. It exposed a missed SDK representation: factory-backed
definition parameters use `definition_type`, while semantic constructor
parameters use `ref`. Source76 only selected `ref`, so both queries stopped with
`No unique recovered definition database/domain` before any IsValid or Post.
The instance saved and exited normally; its unchanged save SHA equals catalog73.
Source79 uses the same existing `ref or definition_type` convention as the
binding compiler, with no new compatibility route or guessed type. Tests now
exercise both representations and the real SDK's indirect string-to-definition
normalization. Updated local integration: **219 tests and 75 subtests passed**,
zero failures/skips. The failing catalog78 is not counted as successful live
candidate discovery; the corrected source receives its own new-world recheck.

Catalog80 reached definition extraction but exposed a second contract mismatch:
the immutable domain's provenance is `current_native_definition_database`, while
the existing planner Binding source enum is `current_native_definition`. Passing
the former into the latter correctly failed validation before IsValid or Post.
Source82 uses the existing Binding enum without widening its accepted values.
The new regression traverses CatalogFrontier, constraint planning, Candidate
validation and native binding conversion, rather than testing domain collection
alone. Local focused integration passed **220 tests plus 75 subtests**; Linux
source82 passed **92 tests plus 28 subtests**, with zero failures/skips in both.
Native71, Probe71 and SDK71 did not change.

The separate owned-job driver83 then reached actual Native IsValid. Its first
tuple, Country0/Colony0/job `civilian`, was rejected by the native rule with
`This type of job cannot be set as favorite.` The driver had incorrectly filled
the definition-pointer wire `reference_type` with `CJobType`; the runtime's
canonical wire echo leaves that field empty, and the client correctly rejected
the mismatch (`Constraint-plan state or populated bindings changed`). The SDK
still supplies the semantic definition type. This was a driver serialization
error, not a reason to relax the client identity check or count a rejected job
as an executed action. No Post or Step occurred. The normal saved result SHA is
`ea741cb5cbdc0fd69b309a11bc88b9c9ca0d7eda74eeb1926a5dbf1c29e4c93c`;
Game4181865/start77803784 and Xvfb4181857/start77803674 exited. Driver85 corrects
only that wire field and will obtain fresh memberships in a separate instance.
Catalog84 separately exercises the full source82 discovery path; neither test
is accepted merely because its offline regression passed.

Catalog84 subsequently completed **32 actual IsValid calls**: favorite-job
13 positive/3 negative, bombardment-stance 2 positive/14 negative. There were
zero Posts/Steps. Job positives from the independent definition database were
not established members of their selected Colony, so the existing context gate
correctly rejected registration. Stance registration exposed a separate Watch
integration defect: its broad inference/learning graph hit the response budget
and was used as an actor-admission graph (`incomplete_role_domain:fleet`). The
earlier narrow role closure in the same run completed successfully. Source87
routes positive Watch admission through the existing `registration_context`
adapter already used by generic/catalog acquisition, with a separate scoped
cache. The learning graph remains learning evidence, never execution authority.
Local focused regression: **65 passed, zero failures/skips**, including positive
admission routing and a failing admission context that must still prevent plans
or submission. Native ownership checks and role completeness are unchanged.

Job85 independently completed actual owned-membership acceptance using source82
and Native71. Six current jobs were Native-negative; the seventh, Country0 /
Colony0 / `physicist`, was positive and submitted once through Broker:
`membership85-post-9d12e778d8054427a59287bcc6448cba`. The receipt remains
`submission_verified` / `execution_observed`, with automatic postcondition false.
Independent comparison against the **exact before-Post save**, not just the input
fixture, found only Colony0 changed: `favorite_jobs.specialist` changed from
`bureaucrat` to `physicist`. This establishes the requested saved effect without
rewriting the dispatch receipt. No Steps or pending requests remained. Final save
SHA `176f8e24db56417d267d837c9fb68f9acfb004735828d50d72e05635e2b89214`;
Game13745/start77925607 and Xvfb13739/start77925577 exited normally. The separate
`evidence/job85/independent-save-witness.json` records both exact save identities.

### Source87 Admission And Coordinate Acceptance Follow-up

Catalog88 completed with the new scoped Watch admission. The two Native-positive
stance tuples now resolve their actors and are rejected with `Resolved actor
differs from this invocation Country`, rather than failing on an incomplete
learning graph. This verifies the repaired authority path, not an authorized
stance submission. Job context-membership rejection remains unchanged. There
were zero Posts, zero Steps and no pending requests; both owned processes exited.

The complete Native tools regression first returned 769 passed, two failed and
eight environment skips. Both failures were test fixtures returning a Mock from
`store.recipe()` when the real no-recipe result is `None`. The fixtures now state
that contract explicitly; production behavior and assertions were not weakened.
The corrected run, including SDK recovery tests, returned **927 passed, 8 skipped,
919 subtests**, zero failures. The eight optional cases were then executed with
their actual dependencies: six CWTools/parser/preflight tests passed locally and
two native codec tests (11 subtests) passed on Linux with the existing C++ codec
test binary. Thus all **935 distinct tests** were exercised across the two hosts.
Artifacts are `tools-regression87.xml`, `tools-regression87-fixed.xml`,
`optional-parser-preflight87.xml` locally and `evidence/source87/native-codec.xml`
on R730. Full Ruff still reports 33 existing style findings in the two tools
files; the scoped syntax/undefined-name checks pass. No broad style rewrite was
applied to parallel work.

Coordinate86 found no valid target in its bounded first eight native tuples;
save inspection identifies those fleets as starbases or mining infrastructure,
not mobile military fleets. This is an unsuitable test-subject domain, not
evidence of an ABI failure. Coordinate89 instead selected actual owned military
fleets from its fresh snapshot and obtained a Native-positive semantic route and
native-calculated coordinate. The generic coordinate command also passed fresh
IsValid, but the driver called Broker while already inside the Provider operator
scope. Existing `Nested capability operator` rejection stopped submission.
The driver saved and exited normally, with no Post or Step; final save SHA is
`ea741cb5cbdc0fd69b309a11bc88b9c9ca0d7eda74eeb1926a5dbf1c29e4c93c`.
Game48380/start78104960 and Xvfb48378/start78104929 exited. Driver90 separates
read-only registration scope from Broker's own dispatch scope. It uses a fresh
instance and request identities; neither the production nesting guard nor the
failed run's records are altered.

Coordinate90 reached Broker but was rejected before Post with
`actor_unresolved:current_qualified_role_witness_required`. The isolated driver
had omitted the existing native-positive Recipe observation path. Coordinate92
included that path and exposed the remaining actual integration gap: recovered
coordinate layout metadata was not consumed by Recipe qualification. Its
`target.origin`, `target.x`, `target.y` and `target.visual_height` remained
`field_source_unrecovered`; path inference cannot establish a navigation-point
calculation. Both runs saved and exited with zero Post/Step. Neither failure is
treated as successful execution or repaired by weakening role witnesses.

Source94 adds `native_coordinate_intent.py` to the existing Recipe/Provider
pipeline. Exact SDK coordinate member metadata supplies the structural contract;
the Fleet still requires its qualified current controlled-role domain. Before
generic dispatch, the existing Native semantic movement-point query recomputes
the exact Fleet/destination tuple. Coordinates, system origin, height and random
flag must match that current result, along with build/SDK/world/instance/date.
Only this requested point becomes a finite parameter domain, not a claim of
exhaustive navigation coverage. Destination is an external navigation target,
not a Fleet-owned object. Generic command IsValid, Broker and unknown-outcome
handling remain unchanged. No raw coordinate guesses or model-side paging are
introduced. Native binaries, SDK71 and Probe71 are unchanged.

The same source also extends existing single-definition Recipe qualification
from explicit Country actors to one qualified controlled Fleet/Ship subject.
This consumes the current definition database for bombardment stance parameters;
Colony/job membership joins still require their existing separate proof. It does
not assert that every definition is legal for every Fleet.

Windows execution/tools integration: **1761 passed, 8 environment skips, 1164
subtests**, zero failures. The six parser/preflight cases subsequently passed
with their installed dependencies. Frozen Linux source94: **1757 passed, 7
environment skips, 1159 subtests**, including the two real native codec cases.
Its seven skipped cases are the six Windows parser/preflight cases and a local
exact-SDK-artifact test exercised on Windows. These are separate frozen source
suites, not interchangeable totals. New point/definition witness regression:
**18 passed**. Actual SDK71 metadata compiles complete Recipes for both generic
coordinate commands and the Fleet stance command. Live source94 acceptance is
tracked separately in coordinate95 and stance96; compilation is not a Post.

Coordinate95 now has two matched Broker Posts/Execute receipts, one each for
`fleet_fly_to_coordinates` and `fleet_send_to_location`. Independent pre-Post /
post-save parsing found only Fleet33557255 changed: its order IDs increased
92 -> 93 -> 94 and the new `move_to_system_point_order` contains the exact
Native-computed point (176.93577, 49.5762, system324). There were zero Steps,
so this establishes the requested order effect, not arrival. Original dispatch
receipts remain unchanged. The independent witness is
`evidence/coordinate95/independent-save-witness.json`; final save SHA is
`6f6d52de0559f951941305a6ec5dd9e483b6bae5501468fd283955fc302a4702`.
The exact game/Xvfb identities exited after saving.

Stance96 checked eight of 108 current owned-fleet / different-stance tuples.
All eight returned Native IsValid false; no Post or Step occurred. This does not
establish global illegality or a broken command ABI. The fixture and predicate
are being checked before another targeted acceptance run. Game109444/start
78435347 and Xvfb109422/start78435317 exited after saving.

Source98 fixes three Fleet `ship_class` reads to use existing
`direct_bare_scalar`, rather than finding an earlier nested enemy class in
combat history. The actual same-save audit changes seven owned records:
Fleet1665 military -> starbase; Fleets1724/1811/2046/16778600/16778993
military -> mining station; Fleet16779236 military -> research station.
The owned fleet class totals are military9 ->2, starbase49 ->50,
mining112 ->117, research-station37 ->38. This does not change typed ownership
or force the number of Starbase Manager records to match Fleet counts.
Local state regression: 123 passed, one real multi-empire fixture skip, later
supplied for integrated regression. Linux source98: 122 passed, two fixture
skips; the seven-anomaly save case passed on Windows. Stance99 correctly chose
actual military fleets, but its eight different-stance checks still returned
Native false. It saved/exited with no Post/Step; this is not a stance effect.

Both Astra packages are integrated into the shared backend: B final3 (21 files,
patch SHA f206892bb149bc0233597e364309dc4dbeb275245208a5c637f8fb63557d0949)
and A scope72 (two files, patch SHA
d2dc10d6440221d662b7111eec304f80527b1d84f9834694c00593744bd8d638).
No frontend/Bridge/localization files were overwritten. B's actual 178-day
two-empire run is not relabeled 180 days: stdout broke after day178; all receipts,
final save and failure remain. Its final3 also fixes stale read-grant generation
on Load, with real 4.5.2 lifecycle acceptance and both version CTest 9/9.
A's decloak has actual Post/Execute and independent cloak/cooldown save effect.
Expansion's tested human fixture fails its native human-AI prerequisite; no
cheat flag was enabled. `victory_condition_fulfilled` is CEndGameCommand, whose
predicate does not check victory scores. An arbitrary winner was not submitted.

Main integrated Headless drivers now explicitly claim the actual execution
actor immediately before Broker submission; read-only discovery does not claim.
The first combined test run had four failures because the Galaxy Meeting module
directory was absent from PYTHONPATH. Adding the repository module path fixed
those. A newly required candidate actor field then exposed one incomplete test
fixture; it now supplies the real contract field and asserts the claim. Focused
driver regression passed 63 tests /31 subtests. The original failed XML files
remain separate. Source103 was staged only, never built or launched; corrected
source104 includes that fixture and is the integration build target.

Unified source104 builds passed CTest **9/9 on each version**. Runtime SHA-256:
4.5.4 `94869ca72d7630a2544aa088117c20388342daa92ab3c94aef9e778e17b9043d`;
4.5.2 `c425e7efde63c94db69d9fd334ed4ee0106db0fe7ff1f3066529b98054651c0d`.
Windows combined regression passed **2490 tests /1200 subtests**, two skips
for Linux native-codec executables. Linux's first run failed 12 tests: Node and
Monty were missing from the test PATH, and a history fixture left SQLite writer
connections open. An isolated reproduction established that garbage collection
alone changed the source DB (WAL checkpoint); the read-only import after collection
left its bytes unchanged. The fixture now explicitly closes its three setup
connections without weakening the source-preservation assertion. Its 17 Windows
tests pass. No migration product code or historical database was changed.

Source107 is source104 plus only that test fixture fix. With the existing Node
and Monty runtime paths, Linux combined regression passed **2475 tests /1195
subtests**, zero failures. Twelve skips require Windows-hosted historical fixtures,
the exact local SDK artifact, or CWTools/preflight setup; those cases ran in the
Windows suite. Both Linux native-codec cases passed. Commands, XML, original
failures, source delta and the two build hashes are under
`evidence/integration104` and `evidence/integration107`. No tests were deselected
to obtain this result. Building108 uses these integrated binaries for fresh
disposable acceptance; a build/test pass alone does not establish command effects.

Building108 completed two independently correlated Posts/Execute, zero Steps,
pending empty, with integrated Native104 and SDK/Probe71. Destruction of owned
Building644 in Colony143 saved `killed=yes`, removed its colony cache reference,
and changed the colony's housing/amenities. The downgrade request against base
Building619 in Colony48 killed that record and replaced it with Building50331649
of the **same** `building_colony_shelter` type. This proves replacement, not a
lower-tier conversion. The original receipts remain dispatch-only. Separate
`independent-save-witness.json` and `replacement-records113.json` establish the
exact saved effects. A first audit used the nonexistent singular save section
`building`; audit110 correctly uses the existing parser's `buildings` section.
No command was replayed. Game163944/start78716661 and X163939/start78716628 exited.

Stance-policy109 locates the actual `policy_flags` field: Country0 has
`orbital_bombardment_selective`. This is evidence for why other stances can be
unavailable, not a reason to change policy or force IsValid. MIA112 recovered the
real Return Fleet UI constructor's `EMiaType=1` and obtained Native-positive
validation for an owned military Fleet. Broker then rejected before Post with
`actor_unresolved:current_qualified_role_witness_required`: the test driver had
not retained its positive result through the existing Recipe observation path.
The run saved/exited with zero Post/Step, no unknown operation. MIA117 adds that
normal evidence-learning step without changing the ownership gate.

Building115 subsequently selected the current native-owned higher-tier
`building_capital` in Colony134 using the actual retained definition audit,
then rediscovered/revalidated its full reference in a fresh world. One matched
Post/Execute replaced Building33554974 with Building50331649 of type
`building_colony_shelter`; the colony cache follows the replacement. This is a
real lower-tier conversion, unlike Building108's base-type replacement. There
were zero Steps and no pending request. Independent witness and before/after
saves are in `evidence/building115`; after-save SHA is
`6a81f844d18c785e1436808b51e745cb1213ae988b1110a11204fb23a93cf5f6`.
Game179116/start78799693 and X179110/start78799660 exited after the final save.

MIA117's normal positive-observation path exposed an actual application gap:
`compile_fleet_subject_recipe` and `compile_reference_recipe` handled `ref` but
not the already-supported singleton `reference_array` role source. Its Recipe
remained `field_source_unrecovered:fleets:reference_array`; no Post/Step occurred.
Source118 extends those existing compiler branches, without new Native offsets,
arrays, roles or an execution path. Regression also exposed that witness value
validation did not enforce the declared singleton count; it now rejects empty
and multiple-element forged arrays, while preserving explicit native-enumerated
array contracts. Current control, stale-snapshot and unknown-build checks pass.
Local execution/Headless-driver regression: **921 passed /276 subtests**. Both
red runs are retained (missing compilation, then singleton-length violation).
Frozen source118 replays the exact MIA SDK71 metadata before Linux regression;
Native104/SDK71/Probe71 remain unchanged.

Source118 Linux regression passed **2478 tests /1195 subtests**, with the same
12 environment-dependent skips listed for Source107. MIA120 stopped before any
game launch on a wrapper delimiter assertion; MIA121 corrected that test driver.
MIA121 made exactly one matched Post/Execute for owned Fleet33557255 with the
recovered Return Fleet `EMiaType=1`. Broker returned `submission_verified`;
pending was empty and no Step occurred. Independent save audit123 confirms
`properties.mia=yes`, `mia_type=mia_return_home`, new `return_date=2390.02.27`,
`mia_from` origin579 and removal of the previous follow/movement order. This
establishes the MIA transition, not eventual arrival. Original receipt remains
`postcondition_verified=false`; the independent saved effect is not written over
that receipt. Final save SHA is
`66d7960cba20222134deaa559bbf166de10c000ad94730fc90fc3cca0db3f052`.
Game202171/start78905954 and X202166/start78905922 exited after saving.

Source122 integrates the reviewed six-file multi-empire lifecycle delta atop
Source118: standalone execution claims, close releases, positive generation
retirement and immediate permission/selection revocation. Windows combined
Platform/Harness/Execution/Application regression passed **1460 tests /281
subtests**; its one missing-save environment skip subsequently passed with
`OGAS_REAL_SAVES=.runtime-evidence/starbase-identity-20261113` (1 passed).
Linux broader combined regression passed **2525 tests /1195 subtests**, zero
failures, with the same 12 fixture/CWTools/preflight environment skips. Native
binaries remain the independently tested dual-version Native104 builds.

Final combination review identified that revoked Native control waited behind
a busy model's Harness lock. Source125 moves the release before Harness
configuration, after publishing denied execution permissions. Two new tests
cover a genuinely held Harness lock and two-empire sticky-lock retirement plus
session rebind. This does not add another execution path or reset any process
lock. The agent's Windows/Linux targeted review each passed 77 tests; parent
combined verification and subsequent Headless results are recorded separately.

Parent Source125 combined verification completed: Linux **2527 passed /1195
subtests**, zero failures, 12 skips for the already-listed Windows evidence and
CWTools/preflight fixtures; Windows **2535 passed /1200 subtests**, zero failures,
initially nine environment skips. Supplying the retained two-empire save,
CWTools parser and catalog preflight report passed the affected 86-test suite
(41 subtests), including all seven previously omitted Windows cases. The two
remaining Windows codec tests ran successfully in the Linux combined suite
against Native104's C++ fixture. No test was deselected or weakened. Exact XMLs:
`integration125-windows.xml`, `integration125-environment.xml`, and remote
`evidence/integration125/python.xml`. No Native C++ changes occurred in Source125.

Agent A's reviewed Fix74 eight-file delta now restores dynamic module-global
tokens for the owned-command Writer path and Probe body-token capture. The SDK
was already correct (`token=null`, `kind=module_global`); the error was treating
that placeholder as the runtime token. The builder rechecks the exact token
getter/vtable/global and rejects zero, oversized or changed bindings. The Python
correlator verifies the runtime proof against that same SDK, not a cached token.
Integrated Windows execution/body regression: **959 passed /339 subtests**.
Source130 freezes this delta atop Source125 for both version builds and matching
Probe builds; these are new library paths, never hot replacements.

Independent delivered Track74 evidence establishes one Post and the complete
Writer/Reader/Clone/Execute chain for `token_0_331`, runtime token17269. Saved
Country0 gains Mission285212676 `tracking=yes`, `pinned=no`; Mission records
remain unchanged, no Step, pending empty. The generic receipt remains
dispatch-only and the save audit is separate. Old Pin73 request
`astra-missions73-bda2d174426d41149c6b1b4337822b33` remains pending and is not
replayed or relabeled. Fix74 alone does not establish a new positive Pin receipt.

Scope75 used integrated Native104, Source118 Python and matching Probe74:
`set_expansion_flag` for explicitly authorized nonhuman Country1 made one Post,
changed AI flags35 ->2083 (OR0x800), and saved `ai.dirty_expand_strategy=yes`.
`victory_condition_fulfilled` made one Post and saved root
`victory_condition_fulfilled=yes`, `winner=0`; all Country records were unchanged.
Both have strict receipts, independent saved effects, pending empty, zero Steps
and HumanAI false. This CEndGame test is forced termination of a disposable
session, not natural victory or a successful autonomous campaign. Both owned
process identities exited. Full deliveries reside in the sibling
`ogas-mission-token74-astra-20261115` and `ogas-scope75-astra-20261115` archives.

Ascension124 stopped before Post because its test driver asked `object_country`
for every global CColony, including a carrier with no resolvable Country. The
production ownership check correctly refused that record. Ascension128 instead
uses the existing current `country_colonies(0)` relation and independently checks
each owner against the complete typed domain. All **21 owned colonies** were
tested, all Native IsValid=false, with **zero Posts/Steps**, no unknown outcomes,
and a normal final save/exit. This is complete coverage of that actor's current
colony domain, not global inability or positive ascension execution. No ownership
check, Native predicate or resource condition was weakened to obtain a result.

Source130 integrated builds completed with Native **9/9** and Probe **1/1**
tests for EACH of 4.5.2 and 4.5.4. Linux combined regression passed **2528 tests
/1227 subtests**, zero failures, with the same 12 environment-specific skips
covered by the supplied Windows fixtures above. Evidence is
`evidence/integration130/summary.json` and its build/CTest/Python logs; the local
copy is `.runtime-evidence/native454-full-20261115/server-integration130`.
Exact library SHA-256 values:

- Native454: `d44422c9075bff7024d20932885abfc90d93655d43dc3bb1a36ce7f580462230`.
- Probe454: `f36deb8a16708e524f8b2b27abc07ec115a86ea5b1598e8b032f0f69761eca49`.
- Native452: `b4a40bcc0c7f7e33988b1eb8c5561763619539195559ccad3154f37c8ad8ca5d`.
- Probe452: `0d68f01942c1239b346af5dd39c327fef1ce0202d1f718881621f97682c730a6`.

Retract127 independently submitted `retract_slave_from_market_command` for
Country0/CPopGroup1258291230 through Native104 and the strict Broker correlation.
Request `retract127-66ebe33004544118ba09c1464d0dece8` is
`submission_verified`, pending empty, zero Steps. Independent audit135 found
the baseline and final saved files BYTE-IDENTICAL, SHA
`ea741cb5cbdc0fd69b309a11bc88b9c9ca0d7eda74eeb1926a5dbf1c29e4c93c`.
This establishes dispatch, NOT removal of an existing slave-market listing.
The old catalog63 unknown request was neither replayed nor rewritten. Both
owned process identities exited; see `evidence/retract127/independent-save-witness.json`.

Agent B's real `platform-http12` acceptance passed **31 HTTP requests and 17
independent Native actor-control checkpoints** on Source125/Native104. Countries
0 and 1 shared a single-player world; disable/revoke/empty-grants/selection
removal released the affected country immediately, without disturbing the other.
Explicit later tick reclaimed; session-label replacement, shutdown while the
game remained alive, persisted Platform restart and second shutdown all passed.
Developer GET remained authenticated and read-only. Zero gameplay Posts, Steps
or model calls. Game240618/start79101524 and X240616/start79101493 were saved
and reaped. Archive SHA
`b8027e628189ffe1be8502fb3971231c4ab6d530ffc86c6f4ec034dee490cee2`.
This is not new-world generation rebind or loaded-MP AI passthrough evidence;
those have separate acceptance scope. Source130 was not hot-installed.

Source130/Native130/Probe130 now also have positive real acceptance from A:

- Stance78, request `astra-stance78-59a60044c435432fb4a409c615ebc5da`:
  current controlled Fleet56 of genuine fallen-empire Country11 passed IsValid
  and strict submission correlation. Independent saves show only that fleet's
  `ground_support_stance` changing `indiscriminate` to `selective`; other fleet
  fields, fleets and all countries are unchanged. No policy or HumanAI change.
- Pin77, request `astra-pin77-67148cdd43d146de9d9eb404b3c46a59`:
  dynamic token11165 matched the exact SDK getter/global and complete body.
  Country0's Mission285212676 tracking entry changed to `pinned=true` and
  `tracking=false`; only Country0 changed, all Mission records unchanged.
  Old Pin73's receipt and pending database remain byte-identical.

Each scenario made exactly one Post, zero Steps, and has no new pending request.
The receipts remain `submission_verified` with independent save-effect proof;
they were not rewritten as automatic effect verification. Game255452/start79181325
and Game262853/start79218071, their Xvfb instances, and all 92 recorded A process
identities were confirmed absent. Delivery: sibling
`ogas-stance78-pin77-astra-20261115`, 260 verified files, archive SHA
`d47aec3af6ce43b390c92ae6d4a6fc057dc11616e2d75bfb486d8b92466a5813`.

Ascension137/140 used a separate Source130 world and a real higher-resource
actor16777225, not edited resources. All 16 owned colonies still returned false;
diagnostic140 independently read unity672905.88013, sprawl617, total saved tiers2,
and the current exact-ELF ascension constants. No Posts/Steps, saves and normal
exits confirmed. Subsequent inspection of the ORIGINAL `native_reason` fields
(not the summaries' generic `native_is_valid_false_unclassified`) identifies
the higher-resource actor's actual refusal: `Must control planet to upgrade
Ascension Tier.` Exact-ELF review ties it to the carrier owner/controller compare
before cost evaluation. The low-resource Country0's 21 empty-reason refusals
remain a separate observation. Factory/Populate/Writer/Reader/IsValid all use
the same Colony field at +0x1c; there is no demonstrated constructor/ABI defect.
No Native check is bypassed.

B's `platform-world14` now closes the HTTP new-world-generation rebind case on
Linux **4.5.2**, with Source130 and its matching Native130/Probe130. One actual
Load in Game279399/start79301125 changed generation2 to3 and world identity,
without changing PID/start/Runtime identity. Stale authorization was rejected.
Both old claims retired from fresh positive generation evidence without sending
release into the obsolete world; fresh HTTP configuration/tick reclaimed them,
and HTTP shutdown released them while the process remained alive. Fourteen
HTTP requests, five two-country checkpoints, zero gameplay Posts/Steps/model
calls. Final save SHA
`3588cb7ffe66f70496b1c12e7ccb88ae43bccb416e31d85f30b3e6ba32b3a762`;
both owned process identities exited. Public archive SHA
`ec52e57f44cefdd095dbc06e96c2e462eb6c011a05fdfe2fbfe4dd5425f2b8d5`,
46 verified files, local `ogas-lifecycle-live-http-20261115/WORLD14_REPORT.md`.
The earlier world13 evidence-driver directory collision and its stopped save
remain separate. Loaded-MP original-AI passthrough is still not covered: the
qualified Host/Join fixtures enter from the frontend, while the retained
loaded-world attempt returned `error multiplayer fixture requires frontend`.
This does not invalidate the verified menu Host/Join sticky-lock tests and is
not represented as a successful loaded-world transition.

Ascension144's independent ordinary one-day advance retained the actual
ascension-point modifier209 at raw700000 (seven points); zero Posts. Its earlier
143 test driver failed a correct stale-date identity check after its confirmed
Step because the driver had not refreshed its context date. Both worlds saved
and exited; the old Step was not replayed. Ascension145 then read the actual
Planet carrier virtual entries: owner at interface+0xb0, controller at
interface+0x488, with exact ELF getters at RVA9508576 and RVA9600416. It performed
one non-submitting IsValid check, zero Posts/Steps, and exited normally.

Independent frozen-save fixture81 confirms why all sixteen wealthy Country16777225
colonies failed: each was occupied by another country. For example Colony9 /
Planet148 has owner16777225 but controller1. Country1 instead has 26/26 controlled
owned colonies and unity63847.44672; Colony1 / Planet36 is tier0. These are
observed saved facts, not an inferred affordability or execution permission.
The first fresh Country1 acceptance, ascension146, reached native-positive
validation but its test driver incorrectly required `registration['actor_snapshot']`
for a Colony-only tuple. That optional fleet-context key was absent, so the
driver raised KeyError before any Post and saved/exited normally. The next
fresh acceptance uses the existing recipe learner's own current-snapshot
capture, without changing production validation or replaying an operation.

Ascension149 again passed native validation and learned a fully resolved recipe,
but `dispatch_watch -> actor_claim` failed before Post with
`research_actor_state_unresolved`. Independent audit82 confirms zero Posts, no
receipt, byte-identical before/after saves and both exact process identities
exited. This is an actor-state integration failure, not an ascension predicate
or construction failure; the 67-command table remains 66 matched.

Read-only actor-research151 reproduced the underlying mixed queue on the exact
4.5.4 image. Country1's society array contains two 0x28-byte records: a record
with +0x20=237 and a +0x18 pointer absent from the 679-entry CTechnology database,
then the genuine `tech_doctrine_fleet_size_5` record with +0x20=UINT32_MAX.
Country3 has the corresponding pattern in engineering (+0x20=163 followed by
`tech_supreme_alloy`). Both country/status backlinks match. The existing
`ResearchState` treats every record as CTechnology and rejects the whole state
at the non-technology record. Exact native type-discriminator recovery and the
minimal mixed-queue fix are in progress; no corrupted/unknown record is being
silently discarded to obtain admission. Diagnostic151 made no Posts/Steps and
saved/exited normally.

Source154 integrates the exact four-file mixed-queue repair and the previously
Windows-only template-effect test, without changing SDK, Probe or Headless.
Native research rows now identify a project only from its exact-build technology
singleton, vptr and IsValid signature, plus a non-sentinel country-scoped ID.
Unknown pointers and malformed records still reject; research effect checking
also rejects the previous `null -> empty -> cancelled` false inference.
The dual-version CTest results are 9/9 each, and the complete Linux Python run
is 2553 passed / 1243 subtests / 12 environment skips / zero failures.

- Native154 4.5.4 SHA: `6e2e77be2686aa8c448359e6f79715e984cb6f4b242227764e8dc4c28a6fec12`.
- Native154 4.5.2 SHA: `703a940e7b2462e22b8af8a26f4121b889d0b63c08d478946f842b52252b1137`.
- Independently downloaded `integration154-export.tar.gz` SHA:
  `f6c4d72fd9a785257477cdaa26f20db76207188bf2879ba02427ca6c43106727`.

The real Source154 runs use fresh processes, not hot-installed libraries.

Ascension155 closes the remaining old-baseline command on exact 4.5.4:

- Fresh Game373474/start79760381, X373415/start79760095, Source154/Native154,
  Probe130, SDK71; no existing process was adopted or hot-replaced.
- Country1's live project237 pointer equalled the exact singleton read from
  RVA0x460fe88, with matching vptr/virtual signature. The actor-state response
  retained both project237 and `tech_doctrine_fleet_size_5`, and actor claim
  succeeded through the unchanged identity, permission and multiplayer gates.
- One positive candidate (Colony1 among 26 owned-and-controlled colonies),
  exactly one Post, zero Steps, no pending request. Request
  `ascension155-post-6b0659cde05847ae904eb1220378129b` remains
  `submission_verified` with strict Writer/Reader/Clone/Execute correlation.
- Independent audit156 of saved files proves tier0 -> tier1 and unity
  63847.44672 -> 54514.44672 (debit9333). Only Colony1 and Country1 records
  changed. The audit does not rewrite the receipt tier or count its own zero
  Posts as the gameplay Post count.
- Final save SHA:
  `9b719a8c7933549efc28d9a28cbc8e10680aae06723a5f00c63a6494e8467e4d`.
  Both exact process identities exited after saving. Original failed146/149
  evidence and the old unrelated unknown requests are unchanged.

Evidence: `evidence/ascension155/{summary.json,exited.json,independent-save-witness.json}`
and `increase_planetary_ascension_tier/{mixed-research-state.json,receipt.json}`.
The downloaded acceptance155/integration157 archive independently matches SHA
`960b55ec7afbdbfebd2b59ef64bc8a3f0d32927b145e1b0784c1ac9718a6666d`.
All 1201 Source157 manifest paths exist locally. Final `integration159.json`
checks all of them: 1199 files match byte-for-byte, and only the subsequent
runtime report and unified frontend handoff differ. Product source is identical
to the full tested Source157. The audit also matches each of the 12 skipped
Linux test identities to its successful local supplementary result, rehashes
all 221 final86 delivery files, and recomputes 41 effect / 26 dispatch ledger
counts from individual rows rather than trusting the summary alone.
Source157 changes only the save projection and its tests relative to Source154
(plus documentation). It fixes selecting a technology's date/progress from an
adjacent special-project record, retaining unknown date semantics and missing
values. It does not alter Native execution or the running155 process.
