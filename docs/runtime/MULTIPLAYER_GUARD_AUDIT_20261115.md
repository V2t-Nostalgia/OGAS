# Multiplayer Guard Audit (2026-11-15)

This is an implementation and experiment report, not a frontend handoff or a
claim that two network peers successfully connected. The parent owns the sole
`docs/integration/FRONTEND_BACKEND_HANDOFF.md` integration entry.

## Source Provenance

Independent worktree: `C:/Users/KaiserReich/PycharmProjects/ogas-multiplayer-astra-20261115`.
Branch: `codex/multiplayer-astra-20261115`. The baseline is the actual dirty
checkout captured by `scripts/release/snapshot_worktree.py`, not pure HEAD.
Sibling `ogas-multiplayer-baseline-20261115/manifest.json` describes1149 files;
`source.zip` SHA256 is
`0b6e18efa569add112a222a89d9c1a2a26fdea182ad1e1fa2e9ac51fcfc47d7f`.
Reference-only HEAD is `9b8a91dd3d9e118c869fb94c83eed2056da53885`.
No main-checkout edits, commits, pushes, frontend, Bridge or localization edits.

Research sources: read-only user PDF
`C:/Users/KaiserReich/Downloads/Stellaris-OGAS-Multiplayer-Audit.pdf`, exact ELF
disassembly, original4.5.2 symbols, and4.5.4
`evidence/recovered-symbols-4.5.4-pass03.json` in the prior Headless experiment.
PDF instructions were not treated as authorization.

## Native Contract

`multiplayer_profile.cpp` is separate from the parent's BuildProfile. Eight
exact-build anchors cover StartHosted, parameterized DoJoinDirect, ConnectToGame,
ReopenForHotjoin, AddHotJoinPlayer, SetLobbyState, SetIsMultiplayer and
SetMatchmakingConnect. Generic sessions, Steam initialization and UDP activity
are not multiplayer evidence. Matchmaking is a target setter: empty startup
targets do not latch. Both exact binaries' IsValid predicate was disassembled;
kind5 or nonzero words at+4,+0xc,+0x18 identifies a target.

Installation verifies every entry before patching and rejects late attachment,
unknown platform/build, unexpected state and signature mismatch. Trampolines
copy complete relocation-free instructions. RIP-relative lobby setter and the
short multiplayer setter preserve original writes through exact replacements.
Runtime installs before its Idle hook and request socket. No world/menu state
is a temporary closed gate, not an assumption of single-player. Hook integrity,
idler vtable identity, lobby and multiplayer flag are validated before Post.
The final install check includes g_CurrentIdler, not just g_CurrentInGameIdler:
loading this Runtime after the frontend appears cannot establish prior process
history and is rejected. A regression test supplies a menu-only current idler.

`GameApi::PostCommand` now returns bool. False leaves ownership with caller;
the caller destroys the command and records rejection. True means native Post
was invoked and ownership transferred, not that execution is verified. Existing
receipt and unknown-outcome semantics are preserved. Admission checks run after
request-ID reconciliation so a lock does not rewrite an earlier posted receipt.

### TOCTOU Argument

All multiplayer callbacks latch under the same process-wide recursive mutex
held across validation and the actual engine Post call. A transition that wins
first closes every future Post; a Post that wins first completes its handoff
before the transition callback returns to the original game function. This is
serialization at the side-effect boundary, not polling IsMultiplayer. Reentrant
second Post is rejected; reentrant transition may latch without deadlock. There
is no reset/unlock API. Disconnect, return to menu and false setter writes never
clear the bit. The game networking originals are still invoked.

The state singleton is shared by every empire in the game process. Python's
PID/start-ticks keyed global mirror rejects scheduling, cancels unstarted work
across empires and drops late model plans. Claimed/submitting work stays uncertain
when acceptance may already have happened. Python observes status through the
existing service poll, not a synchronous cross-process interrupt; native final
Post remains authoritative. Default autonomy=true does not grant country rights
and never bypasses current Native guard health.

### Integration

Parent must add guard/profile sources to runtime and all game_api test targets,
plus the new concurrency test. `tools/multiplayer_build.cmake` is the isolated
test injection used here, not a replacement CMake framework. Only include plus
PostCommand changed in game_api.cpp; merge that hunk into the parent's file.
Windows currently fails closed: no Windows exact-profile qualification exists.

Direct IAG1 diagnostic `inspect_multiplayer_guard` country0 remains available
after lock. Schema `ogas.multiplayer_guard.v1` fields: installed, sticky_locked,
write_allowed, reason, process_id, process_start_ticks (decimal string). Native
status is not a country authorization grant or a multiplayer unlock key.

## Verification

Both exact Linux builds: CTest8/8 passed with final stage06 sources, including
concurrency, reentrant denial, post-lock idempotency and late frontend attachment
rejection before hook writes. Python platform plus
Harness planner/scheduler/revocation:137 passed,1 skipped,26 subtests passed.
Native tools Python tests:16 passed,1 skipped,5 subtests passed. Logs and JUnit
are retained; skipped tests are not counted as runtime acceptance.
Broader Harness/execution/tools suite with --import-mode=importlib:1168 passed,
5 skipped,260 subtests passed (3 JUnit-format warnings). Native guard transport
plus Native client tests:31 passed,53 subtests passed. Default pytest import mode
cannot collect an existing relative-import test; this is why importlib is used.

Actual commands used (prefix SSH with the explicitly provided key and
IdentitiesOnly=yes,BatchMode=yes):

```text
cmake --build <root>/build454-final -j3
ctest --test-dir <root>/build454-final --output-on-failure
cmake --build <root>/build452-final -j3
ctest --test-dir <root>/build452-final --output-on-failure
python tools/multiplayer_acceptance.py --run-dir <run> --phase single-player
python tools/multiplayer_acceptance.py --run-dir <run> --phase host
python tools/multiplayer_acceptance.py --run-dir <run> --phase locked
```

For local pytest, PYTHONPATH must explicitly select this worktree's src,
modules/galaxy_meeting and services/stellaris_native_runtime/tools. The installed
editable package otherwise points at the parent's checkout.

## Live Evidence

Own remote root: `/media/nostalgia/data_disk1/experiments/ogas-multiplayer-20261115`.
Every run has session.json with executable hash, BuildID, PID/start ticks,
isolated HOME/XDG/save/log paths and copied library hashes. Every control and
Native exchange has an immutable raw JSON record. No MP flags were forced.

- `r452a`: stage05, genuine4.5.2 save load, galaxy view, guarded research Post,
  then changed research_state and post_invocations=1. Full acceptance passed.
- `r454b`: stage05, genuine4.5.4 save load, same actual Post/state observation.
  Full single-player acceptance passed. Copied Steam client library did not
  cause a false multiplayer latch. Both saves remained paused during the action.
- `r452host`: real StartHosted changed lobby0 to1 and latched. Real cross-platform
  menu2 Host was also attempted. `r452join`: command-line invitation target1
  entered the real DoJoinDirect and lobby2, then locked. This is an intentionally
  invalid remote lobby target for failure testing, not a successful peer.
- Both452 processes rejected a well-formed research_session pause request on a
  new socket after CancelHosting/BackFromConnection. Original sticky reasons
  persisted. Those menu callbacks alone do not prove a disconnected Session.
- `r454host`: real StartHosted, Session state4, then native ResetSession (which
  calls CSession::Disconnect) and new-socket write rejection with sticky state.
  A screenshot shows1/1 Ready. This proves a local lobby, not a remote peer.
- Earlier `r454h` failed from a missing recovered-symbol compile define;
  `r454h2` found two multiplayer views; `r454h3` exposed empty-matchmaking false
  positives. Those failures remain archived and are not final-build passes.

Original isolated runs lacked steamclient.so and logged SteamAPI_Init loader
failures. Later runs copied only the existing redistributable library, recording
its hash; no login/account files or services were changed. The library loaded,
but two-peer qualification still requires observed server ID and actual join.
Command-line +connect parsing is not equivalent to the direct-join UI parser:
the final fixture uses NetAddressFromString for mp_join_id and the exact local
port assignment from the native UI handler. It reads the real GetServerID with
the audited CString sret ABI; it never invents a host identity.

Final stage06 libraries repeated the actual single-player Post and research-state
change successfully in `r452final` and `r454final`. The former used game
3145563/start71915038 and the latter 3147412/start71923624. Final library SHA256:

- 4.5.2: `087b07ffc79e78d6bb1af6e624e54a9b5beaff3f90ad8a6db64ae3170c09d31c`.
- 4.5.4: `9689e12b12555ecec1efc8dfad1722e8d746654af4277d2cbaa4a12b0adf90cf`.

These observations prove guarded Post plus changed research state, not complete
Broker acceptance/capture qualification: this fixture had no passive capture
probe, and the Native receipt correctly retains submitted=false until that
separate evidence is provided.

Final independent cleanup inspection found all 28 recorded game/Xvfb process
identities exited, with no live owned or reused PID. No parent process was
stopped. The immutable export contains 301 files including failed runs:
`evidence-export-1794739180693946952.tar.gz`, SHA256
`e74d3da5500aa11abd964dbfe57f9c9058e59b5b19cb3bbb467bdc2474a4016b`.
Its sibling JSON records every file hash and all PID/start-ticks comparisons.
Both are retained under the own remote root and local `.runtime-evidence`.

### Network Qualification Limit

`r454host2` and `r454join2` ran simultaneously with the copied Steam library and
real menu objects. Steam server discovery displayed public lobbies, but we did
not join any public game. Both host menu variants still returned empty native
server_id. A direct-join attempt to this machine's loopback address entered the
real UI parsing/DoJoinDirect path; Session became absent, then returned to the
menu's Session. The screenshot `r454join2/join-failure.png` says "Unable to
connect to the game server". Its suggestion about firewall restrictions is not
proof of the cause, and no firewall/security change was attempted.

The two clients logged the same cached minidump Steam ID, not a verified current
authenticated identity. Both game.log files report no running Steam client at
line15 and `[API loaded no]` at line18. Neither peer's successful authentication
was established, so saying only a second login is missing would overstate the
first peer's readiness. No account/login data was copied.
Therefore successful two-peer networking is NOT qualified. Empty Session server
ID alone also cannot establish absence of a matchmaking lobby. Resolving that
backend distinction and validating with two authorized independent peer sessions
remains an acceptance gap, not a completed static-address recovery task.

`r452reset` additionally used the real direct-join UI parser, observed failure,
called native ResetSession/Disconnect and verified fresh-socket write rejection.
Host/Join/Lobby triggers are live-tested in both versions. Multiplayer save
restore and hotjoin have exact-build hooks and shared final-gate coverage, but
have NOT been exercised with a successful real multiplayer session. Concurrent
hook/Post ordering is unit-tested and justified by the common mutex, not claimed
as a successful network session or packet-level race experiment.

### Identity Evidence Recheck

This is a read-only review of the retained runs, not a new connection attempt.
All paths below are relative to the own remote root and the immutable evidence
archive. The local follow-up delivery includes the selected original files.

| Evidence | Exact observation | What it establishes |
| --- | --- | --- |
| r454host2/session.json | game3112277/start71760791, port19509, HOME r454host2/home | Independent process and filesystem, not independent Steam authentication |
| r454join2/session.json | game3113055/start71763674, port19510, HOME r454join2/home | Second simultaneous process, not a successful peer |
| Both game.log:15-18 | No running Steam; SDK library loaded OK; cached ID76561199368748232 with API loaded no | Copying steamclient.so removed the loader error but did not prove an initialized/authenticated client |
| Both session.json support_libraries | steamclient.so SHA744bfba676ac5155b8075f22cca7030d90a166761b2f5f17e54a7410d9ad8b92 | The same redistributable was tested, not copied account credentials |
| r454host2/control-1794737481695998506.json | mp_start_host1, lobby1, session_state4, empty server_id | Real local Host transition, not a remote member |
| r454host2/control-1794738021424459735.json | menu2, lobby1, session_state4, empty server_id | Cross-platform menu variant also tested; backend identity still unqualified |
| r454join2/control-1794737541204229350.json | mp_join_id1 127.0.0.1, lobby2, session_state-1 | Native direct-join path entered, not a known private host endpoint |
| r454join2/join-failure.png | Unable to connect to the game server; public lobby list visible behind dialog | A failed join and discovery UI, not proof of authenticated joining or firewall fault |
| r454join2/acceptance-locked-1794737576544813491.json | ResetSession returns session_state4; fresh-socket research_session rejected multiplayer_join_attempt | Sticky refusal after native disconnect/reset and transport reconnect |
| r452join/control-1794735991556750857.json | +connect127.0.0.1:19519 rejected invalid parsed network address | Command-line parser failure, before successful network connection |
| r452join/control-1794736114012337423.json | +connect_lobby1 enters lobby2 | Invalid lobby target used for failure/Hook testing only |
| r452host/game.log and r452join/game.log | No running Steam, steamclient.so missing | Earlier pair also lacked a functioning authenticated client |
| r452reset/game.log:15-18 | Library loads, no running Steam, same cached ID with API loaded no | Later452 direct-parser/reset fixture did not establish authentication either |

The diagnostic cache does not establish account ownership or a live session.
Steam's official API documentation requires successful initialization, a running
Steam client in the same OS-user context, and an applicable game license:
[Steamworks API initialization](https://partner.steamgames.com/doc/sdk/api#initialization_and_shutdown).
Its authentication documentation distinguishes obtaining an ID from verifying
identity through the platform's authentication flow:
[Steamworks authentication](https://partner.steamgames.com/doc/features/auth).
These sources explain the prerequisite checks; they do not prove the exact
Stellaris failure cause. In particular, the missing authenticated peers, unknown
backend-specific lobby identifier and loopback target are separate unresolved
conditions. No successful-matchmaking callback or two-member private lobby was
captured. No firewall/NAT diagnosis follows from the generic failure dialog.

### Feasible Peer Test

Recommended next setup is two user-authorized test clients with distinct owned
accounts, each with a genuinely running and initialized Steam session. Separate
machines or pre-provisioned isolated OS sessions avoid assuming that two HOME
directories isolate Steam IPC/login state. No account creation, credential copy,
OS-user/service/security change or game start is authorized by this compile-only
follow-up. Provisioning/login must be performed through the user's normal client,
not by handing credentials or authentication tickets to OGAS.

1. Select one exact build at a time; compare binary BuildID/SHA, game checksum,
   mods and session paths on both peers. Retain distinct PID/start-ticks and
   actual client initialization evidence. A cached minidump ID is insufficient.
2. With main's resource reservation, run no more than two Astra game instances,
   preserve launch12GiB/running4GiB RAM and disk12GiB reserves and check PSI.
   Use only19500..19519 control ports and isolated saves/logs. These control ports
   are not asserted to be Stellaris game-network ports.
3. Host a private disposable lobby with the real game. Obtain its actual
   backend-appropriate join identifier from the game; distinguish Steam lobby ID
   from CSession::GetServerID. Do not substitute loopback, target1 or a cached
   account ID. Join only that authorized lobby, never public discovery entries.
4. Require both sides to show the same private lobby and two distinct human
   members with connected/ready state. Record native status, game logs and UI.
   A local lobby1/lobby2 flag or a recovered address alone cannot pass this step.
5. Verify that both guards latch immediately and all new OGAS submissions fail,
   including after failed join, actual disconnect and a fresh control socket.
   Preserve unknown receipts. Use the game's own multiplayer UI for game-owned
   actions; no MP unlock or bypass of OGAS write denial is introduced.
6. After a successful pair, qualify MP-save restore and hotjoin using disposable
   game-owned saves, then repeat on the other exact build. Cleanup only exact
   owned PID/start-tick identities; retain all failures and prior run directories.

An alternative cross-platform backend test needs its own verified game-supported
authentication and real private-lobby identifier. The menu2 attempt is evidence
of an attempted entry only, not proof that this route needs no authentication or
that it bypasses Steam requirements. It is not a justified shortcut today.

### Parent Integration Handoff

The parent owns the sole `docs/integration/FRONTEND_BACKEND_HANDOFF.md` and must
record the new guard status fields, process identity, default autonomy=true,
global cancellation versus uncertain claimed work, and absence of an unlock
operation. Frontend adaptation is not implemented here. A sticky-revoked Harness
instance remains revoked for its lifetime; starting a different game process
requires a newly constructed Harness/service lifecycle, not clearing the latch.

Apply `focused.patch` from sibling `ogas-multiplayer-delta-final-20261115` against
the dirty source baseline, merging only the GameApi::PostCommand hunk into the
parent's concurrently modified game_api.cpp. Do not copy that file wholesale.
The parent must integrate CMake source/test additions and run combined regression.
No main-checkout files were edited, no commits were made and nothing was pushed.

## Fresh-Check Follow-Up

The initial Python five-second display cache was incorrectly reused for write
admission. The incremental follow-up always queries Native before admission
(unless already sticky), gates direct diplomatic/military mutations and queued
governance/chat workers, and leaves blocked uncertain political receipts intact
without invoking mail_retry. Reload-observation diagnostics remain available.

PlatformService binds the same callback through DiplomacyAdapter into the
existing GalaxyMeetingService. Recovery, background polling, mutation entry,
async-lock acquisition and post-network-read commits check it. A send already
accepted or in flight is NOT cancelled: its identity is retained as uncertain
if admission closes before follow-on publication/game-action processing.
Native final Post locking is unchanged. Fresh status is not an atomic lease
over Python/SQLite/Matrix operations; the response-to-effect gap remains, and
no multiplayer hook waits on external network operations.

Standard build_headless_454.py and the experiment builder now share
tools/headless_guard.py. Only the explicitly selected lab build exempts mp_*
verbs; standard output contains none. Missing guard exports fail closed.
Menu load/new-game needs installed, unlocked hooks; in-game mutations need
single-player admission. Both command dispatchers, autonomous tick/Step loops,
tick Post and autosaves are gated, with an interrupted Step error. State,
capture, quit and camera-view diagnostics remain available. The pinned
disconnect repair is preserved. Guard-only C compiled on R730 without running
a game; this follow-up does not claim a new live Headless acceptance run.

The incremental baseline is the previously delivered source, not original HEAD:
snapshot SHA256 4d28ad8cda5125a9a2ae3d387d25ced2ff990fbb5989d5f4a0dc2d6e48654615.
The parent must update its unique frontend/backend handoff: direct OGAS human
diplomacy writes now also reject multiplayer; reads/receipts are not unlocks.
No frontend, Bridge implementation or localization was changed. Route tests
only gained an explicit fake Native provider for existing single-player cases.

Verification: full Python regression 2190 passed,15 skipped,1187 subtests;
three existing JUnit-format warnings. Final focused platform/diplomacy/module
and Headless guard regression 185 passed,1 skipped,28 subtests. Fourteen new
platform/module cases cover fresh-cache rejection, provider failure, direct
mutation refusal, worker rechecks, uncertain receipt retention, async-lock
waits, post-sync/post-find_delivery refusal, in-flight send identity retention,
trigger acknowledgement refusal, recovery and background-loop gating. Three
Headless patch tests cover exact anchors, no standard lab exemption, loop and
Post gating, duplicate-patch rejection and retention of unrelated source.
No Native C++ source, hook or final Post mutex was modified in this follow-up.

## Direct Headless Scope Follow-Up

The prior boolean dispatcher check did not serialize direct engine mutations.
There is no evidence establishing that every multiplayer Hook runs on the
Headless thread, so this repair does not assume same-thread ordering.

New C export, additive ABI only:
`int iag_multiplayer_execute_guarded(void (*callback)(void*), void* context, unsigned mode)`.
Mode0 validates current in-game single player; mode1 additionally permits the
installed, healthy startup/menu state with lobby0. Calls must be on the process
main thread; in-game calls also satisfy the existing game-thread identity check.
Invalid modes/null callbacks are denied. Return0 means callback not called,
1 means returned,2 means exception/unknown outcome and MUST NOT be retried.
Context ownership always stays with the caller. There is no begin/end lease
token to leak, release from another thread, or retain across asynchronous work.
Existing `GameApi::PostCommand` signature and ownership semantics are unchanged.

`ExecuteIfAllowed` validates and calls under the same recursive mutex as Hook
latching and Native Post. If the Hook wins, no callback is entered. If the
callback wins against another thread, that thread's original game multiplayer
transition waits for the admitted unit to return. The Hook first publishes
`closing`, which immediately rejects
new scopes/Posts and prevents a Step loop from starving a pending transition.
Reentrant scopes are denied; one ordinary guarded Post may occur inside an
admitted scope, unless closing has started. A same-thread reentrant Hook latches
and releases the outer engine execution lock before calling the game's original
networking function; cleanup reacquires only to clear scope bookkeeping. The
separate existing final Post handoff lock is not released this way. A deterministic
test runs a second Hook to completion while the reentrant callback remains active,
proving the outer execution scope is not retained through that networking entry.
Subsequent admissions are denied; already admitted engine work is not undone.
Exception unwinding releases scope ownership before returning unknown outcome.

Headless now scopes console/effect, each explicit application update, autosave
request/execution, native writers, LaunchSave, new-game menu initialization,
RNG overrides and direct UI mutation stages. Step releases between individual
updates; the whole multi-day loop is never a scope. Save-file moves, controller
socket sends, input/frame waits and diagnostics are outside these scopes. In
the pinned source, listener releases g_mx before send_reply_bytes; reply_done
only queues a reply under that mutex, never waits for the network send.

Scope bounds are work-unit bounds, not a hard wall-clock preemption guarantee.
The synchronous engine operation itself must return; no unsafe thread killing,
timeout-unlock or cancellation of accepted engine/file work is attempted.
No scope is held across an OGAS external networking wait. Arbitrary dynamically
resolved console handlers are no longer accepted: only existing local fixture
handlers Play, Minerals, Effect, Event and Observe are qualified here.

XTest input is an external asynchronous queue and XSync can wait indefinitely.
The guarded build therefore rejects key/hold/mouse/move/button/click/wheel/
scroll/drag with `multiplayer_guard_external_input_not_qualified`, instead of
claiming atomicity or holding a game networking Hook behind XSync. The laboratory
SP driver uses tick2 and native view galaxy. State/frame/quit remain diagnostic;
only the explicit MP laboratory build exempts mp_* testing commands. These are
intentional Headless compatibility restrictions, not changes to Stellaris input
or networking. The parent must document them in its sole integration handoff.

Existing validation paths no longer require denied XTest input. `view galaxy`
calls native `CGameCamera::AbortObjectFocus` before `LeaveSystem` inside its
scope, preventing a restored focus from forcing immediate system reentry.
Parent-provided recovered-symbols-4.5.4-pass03.json whole-function evidence:
452 RVA0x2e64490 ->454 RVA0x1d44af0, size311, normalized SHA256
2d1655f68920e78ee637cb9d848c42a8f6a124e9ccc320925419a65dc67e7cec.
The Headless symbol-header delta is one entry, not a replacement of main's
subsequently recovered bindings.

Additional C export `int iag_headless_set_pause(bool paused)` adapts the existing
qualified `CPauseGame` producer in research_session through the guarded engine
scope and the unchanged final GameApi::PostCommand gate. Returns0 no Post,
1 Post returned (must observe state),2 unknown outcome (must not retry). It
refuses to replace another OGAS named research pause. `pause on/off` replaces
the old no-op Headless pause verb; no guessed pause field or new execution queue.
Engine.ready and generic_capabilities use Engine.set_paused, which issues one
Post and observes the pause state, never retries an error/unknown receipt.
The visual fallback using hold Right was removed; unconfirmed native view setup
is recorded and rejected. These new adapters compile and have focused tests,
but their live-game effects have not been requalified in this follow-up.

Verification: both exact-build Native configurations compiled and passed8/8
CTest, including deterministic Hook-before-effect and effect-before-Hook races,
closing-state Post denial, reentrant/nested scope rejection, exception cleanup
and retained context ownership. Latest Headless/validation Python78 passed,
1 Windows-only skip,29 subtests; real pinned 4.5.4 C compiled to headless-scope04
without warnings. Both final scope03 Native builds passed8/8, including the
pause producer adapter. Exact commands and outputs are in the incremental
package's evidence directory; no frontend/Bridge/localization changes.
No game was started for this follow-up; the new execution scopes and restricted
SP fixture have not received a new live-game acceptance run. Parent integration
must deploy rebuilt Native and Headless together: the new Headless requires the
new export and fails closed against an older Native library.

## 4.5.2 Scope Compile-Only Follow-Up

No game or Xvfb was started. Both standard guard-only and explicit MP laboratory
libraries compiled without diagnostics in the isolated own root:
`headless452-scope-compile01/headless-guarded.so` and
`headless452-scope-compile01/multiplayer-lab/headless-multiplayer.so`.
The source is the clean original452 Headless worktree at commit
a4b81339ba1f25b33e7e01aee822dd7b307744f7, including the existing MSG_NOSIGNAL,
partial-write and EINTR disconnect repair. No454 recovered-symbol header or
synthetic binary identity was inserted. AbortObjectFocus resolves from the real
452 symbol table at0x2e64490 (size0x137), and all lab symbols resolve from nm.

The guard patch SHA256 is
6e51c2b093bd0954a68dd4c19269ab93828f3a658ed95e1aa18d4a84d17438f6,
identical to main's frozen source10/tools/headless_guard.py. The452 Native scope
library exports all five required guard/pause/Post symbols. This is an export
and compilation check, not evidence that the new pause/camera/MP paths ran.

| Artifact | SHA256 |
| --- | --- |
| Original452 headless.c | e0ac4d51e8eac1774820a0a7a395880843954f385b240771ef2a210b1478f5f5 |
| Standard guarded C | f38fcd9ad520514b3a3573c8accd46b3cca1715e57a8e5df32c4c3d6aac758a1 |
| Standard guarded SO | 3584824d36b2841d839d7195d8b5237174725f776324b7baa2bd756ab724ee77 |
| MP laboratory SO | b2e9a2139ad8047de847204b1a2531e95af7e1af57fb583aa2c5346e2fd352ee |

The retained compile-manifest.json records binary/source/guard hashes, native
exports, both exact compiler commands and zero exit codes. Nine copied artifacts
were independently checked against its hashes. The unchanged patch tests passed
3/3. The delivery includes the compile driver, generated sources, binaries,
license, disconnect-fix patch and empty success logs. No new source-code fix was
needed; only the audit's identity claim was corrected and evidence expanded.

## Subsequent 4.5.2 Scope Live Regression

The later authorized SP-only run closes the452 scope/pause/camera live gap above.
No Host/Join attempt or public/production connection was made. Only one owned
game ran at a time on19514, with isolated HOME/XDG/saves/logs and the verified
original452 save (SHA d04541296aa36dff6d42075e699d2233ac444be7c89f0f75fa690606c9937fc6).

First run r452scope01 exposed a build qualification issue before any research
Post: main Source10 default452 Native library advertised sdk_fingerprint="".
The Python client correctly refused `Native-domain catalog identity is incomplete`.
The real catalog still listed351 commands, including research, so this was not
a missing command or multiplayer latch. CMakeCache had an empty
IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER. Native view galaxy already succeeded
from restored system773 without changing day/ticks/pause. Both exact process
identities were stopped and independently absent; the failure logs are retained.

The successful r452scope02 uses the same frozen Source10 source compiled into
the own `build-source10-452-sdk` directory with the previously qualified452 SDK
and constructor-header overrides. No main source file was changed and no client
identity check was weakened. Configure/build succeeded and CTest passed8/8.
This qualifies that explicit SDK build, NOT the empty-fingerprint default build.
The complete configure/compiler/test commands are recorded in
`evidence/source10-452-sdk-build.json`.

| Component | Qualified identity |
| --- | --- |
| Native library | SHA5b640193f844b0bfe22ec5b345736c1462dffbd7bf6b793104e0a11932633e83 |
| Standard guarded452 Headless | SHA3584824d36b2841d839d7195d8b5237174725f776324b7baa2bd756ab724ee77 |
| Passive452 Probe | SHA589b45315320b8af1429486bf4106c482f3289ccfc928c146d8d547bbc5678ad |
| Actual runtime SDK fingerprint | 6a8f371d3b2753d35532ef013a841a8032701f31052b5965a7c4f3e97e155ea4 |
| Successful game | PID3326597/start72968924 |
| Successful Xvfb | PID3326593/start72968892 |

The existing Source10 Validator/Broker/Runtime pipeline produced these real
results, with raw control receipts and Native capture evidence retained:

- Native view galaxy succeeds; no XTest camera fallback is used.
- Unqualified `key space` is rejected without changing the date/pause.
- Native pause on/off/on is observed as true/false/true, all at2200.01.01 in
  galaxy view. These are real CPauseGame actions, not the old no-op pause verb.
- A native-positive country0 research candidate selects tech_physics_1. Broker
  request headless-0fd69e16afff4538b7540074b06d4305 reaches live_verified and
  effect_verified. Native research state changes from empty to area0/tech_physics_1.
- Capture proves session_post, session_accepted and execute_sync with a unique
  inline clone correlation (entry sequence28, execution sequence30). The capture
  window is complete; the receipt records submitted, execution_dispatch_observed,
  executed and postcondition_verified all true. Pending reservations are empty.
- Only after settled research, Step7 advances days792000->792007 and
  ticks7920000->7920070, date2200.01.01->2200.01.08, remaining paused.
- Final save is r452scope02/saves/scope-after-7211edfe/autosave_2200.01.08.sav,
  SHA f504367062643a3d156c656f05a23178322c8f09280e265fcf19ab81cba57a0e.
  Save completion and explicit quit are followed by exact-identity cleanup.

Three prelaunch MemAvailable samples for the successful run were30970425344,
30975385600 and30980608000 bytes; memory PSI averages were0 and disk free677GB.
Post-test running MemAvailable remained23848128512 bytes with memory PSI0.
SSH intermittently failed during connection/banner exchange; no uncertain game
operation was replayed. The detached driver retained its evidence and finished
normally while SSH was unavailable. The initial transport failure was followed
by proof of absent target directories and absent driver before launching once.

Final independent /proc audit checked32 historical/current game+Xvfb identities
and both detached driver identities: all34 were absent, not merely reused or
unverified. No main process was stopped. The immutable export contains104 files:
scope452-live-export-1794750055024654045.tar.gz, SHA256
19dfd6f41bdf3f55e91711f6ac188824d9dbe6293d82ce7120c4063b5f7cafa6.
The archive and every member hash were independently verified after download.
Original first-run failures, build logs, capture receipts and saves are included.
This does not close the separate successful authenticated two-peer MP gap.

## Final A-Line Guard Review

This round uses a new independent linked worktree,
`C:/Users/KaiserReich/PycharmProjects/ogas-multiplayer-astra-final-20261115`,
branch `codex/multiplayer-astra-final-20261115`. All 1179 dirty-baseline members
were verified against `ogas-three-line-baseline-20261115/manifest.json`; archive
SHA256 `3f3b4fed6922b3bdf308d0e2cbd48673d15873f29d5ae3e1ea233dd70cf75429`.
The previous worktree, source deliveries and real-engine evidence are retained.

Three concrete gaps were fixed without changing Native exports, exact-build
profiles, Hook signatures, command ownership, or the final Post mutex:

- SessionPolicyStatus could authorize manually supplied single-player evidence
  before any native guard identity existed. A current valid guard is now required.
- Switching PID/start ticks could retain country rights from the previous process;
  missing/malformed or unconfirmed status could later revive old rights. These
  changes now clear country evidence and advance the epoch. Healthy guard refresh
  alone never reissues country rights. Start ticks must be canonical positive ASCII
  decimal, and booleans/reason/state consistency are checked. A known sticky lock
  is preserved across empire gates even when another payload field is malformed.
- Socket-thread status returned cached Idle confirmation after Hook integrity was
  lost, or after leaving InGame stopped further Idle calls. The query now checks
  Hook bytes and safely reads lobby/idler/world/vtable/MP state. Missing world or
  idler revokes confirmation without falsely labeling normal menu as multiplayer;
  broken Hook/invalid identity/MP evidence latches. A query can only revoke, never
  establish confirmation; an engine-thread refresh is still required to grant.

The application process lock protects local evidence updates only. Provider and
Matrix/network calls are outside it. Fresh Python checks are not atomic admission
leases across Python/Matrix: already accepted or in-flight external sends cannot
be cancelled by this mechanism. Uncertain receipts retain their reconciliation
state, not an invented rejection or automatic resend. Native Post and synchronous
Headless engine operations retain the existing shared mutex execution boundary.
Status integrity checking deliberately does not run inside RequestLane admission
callbacks, avoiding an inversion with an engine scope entering Idle's queue.

B/main integration: retain fresh callbacks at scheduling, worker start and direct
side-effect boundaries; do not use the five-second display snapshot as a permit.
After process change, repoll country authority before dispatching old work; epochs
from the previous process are rejected. The two old composition fixtures now
explicitly install a synthetic guard before granting synthetic country rights.
No Harness/runtime or Platform/service implementation files were edited by A.

The API remains `inspect_multiplayer_guard` / `ogas.multiplayer_guard.v1`, with
unchanged PID/start_ticks, sticky_locked/write_allowed/reason semantics and no
unlock operation. Parent owns any integration handoff entry; no frontend, Bridge,
localization or Windows implementation work is included in this round.

Real Headless acceptance remains as reported above: both versions executed
single-player research and observed actual effects; Host and Join entered real
engine functions and triggered the process lock, including failure/disconnect/
new-socket denial. Later scoped SP acceptance additionally verified native
pause/view, Broker research effect, Step, save and exit on both builds (4.5.4
Source10 guard11 is in the parent's evidence; 4.5.2 r452scope02 is retained here).
These are real-engine passes, not mocked execution. This round's added synthetic
memory tests separately exercise Hook-byte loss and absent world/idler between
Idle calls; they do not claim a new live-game run of the newly built binary.

Successful authenticated two-peer membership remains unverified. The retained
Steam logs say no running Steam client and show cached IDs with API loaded no;
neither peer's active authentication was demonstrated. Both real Host attempts
returned empty server IDs, and the Join attempt ended in the game's Unable to
connect dialog. A loader fix and visible public lobby list do not establish
authentication or a valid private target. The feasible remaining path requires
two authorized owned Steam identities/clients with the same exact build, a real
private backend lobby ID and observed membership on both peers. No account or
security changes, public joins, repeated unauthenticated trials, or lock bypass
are part of this delivery.

### Final Review Verification

Both exact Linux Native builds configured and compiled successfully with the
qualified SDK and constructor headers; CTest passed 8/8 each, zero skips. The
guard test executes all eight Hook-loss cases against each profile in isolated
synthetic mappings, and checks absent idler/world, no query-only regrant, and
sticky denial after restoring bytes. Existing deterministic submit/scope races,
reentrant denial, exception cleanup, ownership and late-attachment checks also
passed. No game was started in this final review round.

Native library SHA256:
- 4.5.2: `ace6532bcfcafd76db59106a422ea4cefb0b8ecc6230dd023e627e5cb8f8fc7c`.
- 4.5.4: `7a682791b3703234460674869c7769ef095471006071dfd4600d56417503d104`.

Commands (local PYTHONPATH explicitly includes this worktree's src,
modules/galaxy_meeting, services/stellaris_native_runtime/tools and root):

```text
python -m pytest src/iag/platform/tests src/iag/harness/tests src/iag/diplomacy/tests modules/galaxy_meeting/tests src/iag/stellaris/execution/tests/test_multiplayer_guard_transport.py -q
python -m pytest src/iag/stellaris/execution/tests services/stellaris_native_runtime/tests -q --import-mode=importlib
python -m pytest services/stellaris_native_runtime/tools/test_headless_guard.py services/stellaris_native_runtime/tools/test_headless_validation.py services/stellaris_native_runtime/tools/test_headless_454_symbols.py -q
cmake --build <ownroot>/build-astra-final-4.5.2 -j2
ctest --test-dir <ownroot>/build-astra-final-4.5.2 --output-on-failure --no-tests=error
cmake --build <ownroot>/build-astra-final-4.5.4 -j2
ctest --test-dir <ownroot>/build-astra-final-4.5.4 --output-on-failure --no-tests=error
```

Results respectively: 601 passed/5 skipped/38 subtests; 803 passed/1 skipped/250
subtests; 63 passed/24 subtests. The five skips require absent optional historical
observations or real-save fixture paths; the separate skip is Linux listener
semantics on the Windows test host. The Headless tests cover the frozen baseline,
not the parent's concurrent fleet20 save-ack ordering repair. Initial broad runs
exposed incomplete PYTHONPATH and pytest's relative-import collection mode; these
were corrected explicitly, not bypassed with deselection. Two old fixtures now
provide the required guard instead of relying on the missing-guard hole.

The Linux launcher suite was then run on R730 against the frozen isolated source:
`python -m pytest services/stellaris_native_runtime/tests/test_headless_experiment.py -q`:
17 passed, 5 subtests, zero skips, including the listener test skipped on Windows.
Build commands, logs and CTest output are retained in
`astra-final-build-evidence01.tar.gz`, SHA256
`2da50e815780699467b2fa66bae577c05d892f2dcd94b4e4447a6c65bb73285b`;
the downloaded archive hash was verified. No A-owned game/Xvfb identities were
created this round. The previous 34 exact identities were independently absent
at the completed live452 handoff.

Parent's concurrent save fix is intentionally not overwritten: headless_save_call
tracks completed success, and only admission==1 plus completed may move files and
then publish ok save. A's final delta changes neither headless_guard.py nor its
tests, and does not include action_registry.cpp or action_contract_test.cpp.

## Integrated Source23 Real Headless Follow-Up

The parent requested fresh real-engine acceptance of the integrated guard, not
another unauthenticated peer-success attempt. Runs are isolated and sequential,
using ports19514/19515, independent HOME/XDG/saves/logs, and exact PID/start ticks.
Three prelaunch samples enforce >=12GiB available RAM; a five-second monitor
enforces >=4GiB runtime RAM and >=12GiB disk reserve and records memory/IO PSI.
No production game, account settings, security settings or game Hook bytes were
modified. Main and B processes were not stopped or controlled.

Both Source23 Native libraries were pinned before launch and their copied bytes
are recorded in every session.json:

- 4.5.2: `d96981c2d8930c79990e4012556d006c8598793a27ba604cad3707d28cf9e258`.
- 4.5.4: `3721784a78d68179b1852af17075303424667dd00c4a887b8e16b1a7b23b994a`.

Dedicated laboratory Headless uses the original pinned source/disconnect repair,
Source23's exact454 symbols and the parent's completed-save acknowledgement fix
(guard patch SHA `eefd521ff61309384f1bca35c74114c2468d6f5a13bd0b5bc38781fa18f35327`).
Lab binaries:452 `acca3938f4a676c0e8eb528f5d184bf002b0bfde765e0e7448bf38930c3feef1`,
454 `d955fe3146dd10670950fe34ec6f7d43a200caf7cfefdbf0136895f0dd518666`.

One real harness gap was found and corrected: build_multiplayer_headless routed
mp_* only through menu_command, not view_command. The laboratory builder now
routes both dispatchers to the same existing frontend/vtable-checked helper.
Shipping Headless, native interfaces, guard admission and Hook signatures are
unchanged. Five focused builder/guard tests passed. Missing or changed dispatcher
anchors are rejected; no synthetic frontend or multiplayer-state writes exist.

The retained attempts distinguish actual success from fixture limitations:

- f452smoke1, game3468600/start73803618, used A's final Nativeace6532... and the
  corrected save protocol. SP guard and actual research/save passed. Its later
  mp_list returned `error unknown command mp_list`, revealing the missing route.
- f452smoke2, game3483055/start73872739, used Source23. SP guard confirmed,
  ONE real Post changed research_state from [] to area0/tech_physics_1, and a
  successful save reply immediately exposed the actual file. After the route
  repair, mp_list returned `error multiplayer fixture requires frontend`.
  The InGame world does not provide that frontend object; no object was invented.
  Both attempts were stopped and their identities independently confirmed absent.
- Consequently, SP and frontend multiplayer tests below are separate real-game
  processes. They do not claim a one-process SP-to-frontend transition. A fresh
  frontend correctly reports installed=true, write_allowed=false, sticky=false
  before multiplayer because no single-player world has been confirmed.
- f452host23, game3495161/start73930313: real StartHosted produced the persistent
  `multiplayer_host_attempt` reason. CancelHosting/BackFromConnection/ResetSession,
  new control sockets and new Native status sockets did not unlock it. A valid
  research_session pause request was rejected by the multiplayer gate; Headless
  Step1, pause off and save were rejected, and no blocked save appeared.
- f454sp23, game3502268/start73964560: normal confirmed SP guard, ONE real Post
  changed [] to area0/tech_space_science_1, final guard still write_allowed=true
  and sticky=false. Native galaxy view and immediate post-reply save visibility
  succeeded. The instance saved, quit and was independently confirmed absent.

Actual SP save hashes:452
`b48899eb14fbf772548f440b3406ce127ec18f3cb1746266c78d764ba5507b87`;
454 `42c2c810923cfedb6b1a843b9c284cab949aab60183f8bf360efb32103cff63a`.
The 452 saves from the two independently completed SP tests have identical hashes.
Saved research state is an actual game effect; these runs do not claim a new
passive Session/Execute capture or Broker receipt beyond the earlier qualified
scope runs. Multiplayer menu scenarios have no world to save; their attempted
post-lock saves must remain denied, not be made to succeed for cleanup.

Final f454join23, game3511916/start74004407, passed the corresponding real Join
entry test. `mp_join 1 +connect_lobby 1` is the retained, intentionally invalid
invitation used only for failure/entry detection, not an authenticated peer-success
attempt. Guard reason became `multiplayer_join_attempt`; CancelHosting,
BackFromConnection, native ResetSession/Disconnect, and fresh Native/control
sockets did not clear it. A well-formed Native pause request and Headless Step1,
pause off and save were all rejected. The frontend and driver then quit/exited.
Cold loading included observed file-page IO waits; no D-state-only hang diagnosis
or mutating command replay was made. An additional read-only probe arrived after
the owned PID had exited and correctly refused the absent process.

Independent post-run /proc audit checked ALL49 historical/current game, Xvfb and
driver PID/start identities: none of the exact owned identities remained present.
No A game remains. Lowest measured runtime MemAvailable was9576964096 bytes;
all15 startup samples exceeded12GiB, and minimum disk free was674474811392 bytes.
Memory and IO PSI samples are retained, including the slower final frontend load.
The immutable export contains303 files, full raw requests/replies, failed combined
scenario receipts, saved games, builders/drivers, generated lab C/libraries,
library hashes, resource samples and independent identity audit:

`/media/nostalgia/data_disk1/experiments/ogas-multiplayer-20261115/final-smoke-export-1794760243664168235.tar.gz`

SHA256 `dbfb76c29b6f5fdd566661ce756fa5a25cef73f3a20ee390e81818ded5ea36a8`.
The sibling JSON records every member hash and copied-library verification.
Local download verification matched the archive SHA256 and all303 member sizes
and hashes. All49 audited identities were absent; none were reused or alive.

Actual launch commands, run one at a time with the provided SSH identity:

```text
python launch_final_smoke02.py --version 4.5.2
python launch_final_scenario.py --scenario 452host
python launch_final_scenario.py --scenario 454sp
python launch_final_scenario.py --scenario 454join
python export_final_smoke.py
```

The menu driver reuses multiplayer_acceptance.py phases host/join and locked,
plus the existing headless_experiment/Engine/exchange APIs. The actual driver
files and exact paths are in the export; no parallel execution framework exists.
The earlier initial452 attempt used launch_final_smoke.py and is also retained.
No successful two-peer authentication or same-process SP-to-frontend transition
is claimed. Existing real Headless passes are preserved and these new-binary
SP/Host/Join/failure/disconnect/lock-denial passes extend them.
