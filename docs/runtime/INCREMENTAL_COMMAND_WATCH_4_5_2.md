# Incremental Command Watches (4.5.2)

## Execution Contract

The CoM acceptance controller logically evaluates every SDK Watch on every game
day. It finishes the day's serial Broker work before issuing exactly `step 1`.
No new Registry, native queue, tick hook or capability permission is introduced.
UNE discovery remains independent and shares the public capability store.

The observation cache is not execution authority. Broker invocation still
reconstructs the current candidate, resolves complete references and actor
relationships, and performs current native IsValid before Session Post.
`native_valid` can qualify a source-backed capability without `live_verified`;
Watch parameter discovery alone must not claim a fresh native predicate result.

Within one Watch's frozen native-domain search, one authenticated Session
observation can serve its candidate enumeration. Every candidate is still
constructed and validated natively. Completed validation must report the same
world, country, date and paused fixture; a mismatch is uncertainty, not a rule
rejection. Broker submission retains its separate fresh state and native checks.

## Incremental Observations

`ReadOnlyWorld.discovery_window` owns one read-only memory descriptor for a
frozen observation window. It refreshes process identity, world and readable
mappings at its boundaries. Mapping lookup uses a sorted address index and a
last-region fast path without relaxing size, mapping-hole or boundary checks.
An unchanged freshly read maps text can reuse its parsed index. Process and
world checks still run. Cache pressure evicts cold parsed observations rather
than discarding every shared query; dependency and size budgets remain bounded.

Decorated object, country, definition and script queries record their actual
memory dependencies. A memoized parsed result is reused only after these bytes
are checked in the current window. A changed field, generation, collection,
mapping or unreadable dependency invalidates the result. Failed queries are
not cached as false. Results are copied before being returned to callers.
Every new Watch window clears prior unchanged-byte proofs, even on the same
paused date: another Session dispatch must not leave a stale proof reusable.
Post also invalidates observations. Ordinary Broker checks outside these
windows are always fresh. These are bounded shared observations, not a claim
that an entire paused world is one atomic snapshot.

Verified script content freezes its family indexes and fingerprint once;
mutable offline content does not. Typed preview registration keeps ABI and
relationship checks but does not write generated candidates to SQLite merely
to enumerate them. Missing effect observers remain explicit gaps; they do not
require re-running expensive acceptance construction each day. Other parameter
variants are still examined when one variant lacks an observer.

## Intents and Search

Command types never become permanently complete. Completed and pending
operations are tracked by semantic intent digests, including actor, complete
generation-bearing targets and requested parameters. Different targets remain
eligible. Autonomous boolean acceptance coalesces opposite values for the same
target to avoid daily oscillation; explicit Broker requests retain distinct
boolean goals. A new implicit semantic epoch with identical parameters is not
inferred without a recovered state dependency.

Bounded search cursors advance beyond the first candidate combinations across
days. Current domain changes reset the relevant search, and newly observed
full references are prioritized. In-memory domain membership is never exported
as executable input. Exact-save history contains only intent digests, original
request IDs and bounded non-executable search cursors. Legacy type-only history
is read conservatively because it cannot distinguish old targets.

## Step and Recovery

A step journal is written before each time-control call. Lost replies allow
only bounded read-only confirmation: an exact paused one-day delta confirms
the original step without sending another. Unchanged, unexpected or unreadable
state is not proof that the step was not executed.

Before the next step the controller saves the real post-submission world and
binds an intent checkpoint to its SHA-256. A recoverable read timeout can start
a new isolated owned engine from that exact save. It never claims unsaved days
were recovered. Unknown requests after the save remain suppressed and all old
requests, logs and worlds remain intact. Identity, content and native capability
checks run again. Native exceptions or unsafe lifecycle failures do not become
ordinary automatic retry conditions.

The existing launcher first requests normal termination of the exact old owned
PID. Forced retirement is restricted to checkpoint recovery with a verified
save hash and unchanged process identity. No ptrace permission change, parent
takeover, hot replacement or repeated native injection is used.

## Evidence and Regression Gates

The private evidence root is
`.runtime-evidence/phase2-4.5.2-20261021-01/pipeline-20261021-01/`.
Preserve failed comparisons, not just the fastest result.

- Source64 same frozen-world comparison: 105.3908 s versus 13.1608 s (8.01x),
  253 versus 16 native validation calls, all 351 logically evaluated. It failed
  acceptance because an executable empty-template parameter variant was missed.
  No experimental gameplay Post or Step was sent. The failed report is
  `watch-engine-benchmark-64-failed.json` and the detailed optimized report is
  `watch-engine-benchmark-64-detail.json`.
- The parameter-variant early exit and linear mapping lookup were corrected
  after that failed comparison. Source65's next same-world comparison evaluated
  351 entries in 107.5800 s versus 12.9175 s (8.33x), 253 versus 17 validation
  requests, without missing an executable type. This compared the frozen old
  resolver with shared current dependencies, not two complete old/new installs.
  Nine daily evaluations followed. Mean/P95 daily Watch evaluation was 21.93 /
  42.92 s including actual Post and effect work, but excluding checkpoint save
  and time advance; day5's resolution alone was 9.34 s. Do not use these metrics
  interchangeably with the no-Post comparison or whole-loop wall time.
- Independent `watch-engine-effect-proof-66-01.json` recomputed 11 Command
  effects and re-read capture-prefix/line hashes. Full proof SHA-256 is
  `6272a7e6d7546ac0972f31a264e157b117011bc00da2a021b9a76ed1e47e2724`.
  On tick0 cancellation had no current research. Start research then succeeded;
  tick1 discovered and cancelled that technology, with zero READY-to-Post tick
  delay. Building admission also has actual queue evidence. These are not
  eleven newly recovered types or eleven new global live-type promotions.
- `test_watch_incremental.py`, `test_headless_validation.py` and
  `test_headless_watch.py` cover changed dependencies, same-date dispatch,
  generation changes, fresh Broker checks, mapping boundaries, unknown reads,
  new-target search, per-intent suppression, missed parameter variants,
  lost-step acknowledgement and exact-save recovery.

Report all-351 daily coverage separately from actual expensive resolution,
native calls, current parameter sources, Post and playable evidence. Measure
mean/P95 evaluation time, query hits/invalidations, READY-to-Post tick delay,
step/save costs and resource growth. Short CPU samples are not causal overhead
measurements. A bounded benchmark or 90-day loop is not proof of indefinite
unattended correctness or ordinary Application/LLM gameplay acceptance.

## Renderer Failure and Recovery Boundary

Source65's ninth actual clock step reached the next day, but the subsequent
native status timed out and then returned `runtime_request_active`. Headless
state also stopped responding. Nine clock journals exist, while only eight
complete Watch advance acknowledgements exist. No uncertain gameplay Post was
replayed. Source66 correctly classified the read-timeout/busy sequence and
performed two real exact-save recoveries in fresh owned instances; it was then
stopped at its existing safe STOP boundary. Its final persisted progress is
2300.11.25, SHA-256
`90bc63d74113d7865358b432f2f97c0b449d96a2f8dbdded7fc7e6cf40ec3f56`.
Each recovery restores the recorded pre-step save, not the last unsaved day.

Bounded register/stack samples by the actual game parent, with no memory writes
or permission changes, found the main thread repeatedly at ELF RVAs 0x31b81e0 /
0x31b81e7. Exact-ELF symbol/disassembly evidence identifies
`CShipGraphics::RenderShip`'s `addss/ucomiss/jb` loop, not SDK construction or
IsValid. Stack address candidates are not an unwound backtrace. The first
samples did not capture the floating registers, so NaN/infinity or their source
must not be claimed as established facts.

Source67 reuses the existing Headless `view galaxy` control at owned engine
startup and recovery. Setup confirms galaxy view and unchanged date, pause and
speed; it does not write a guessed graphics field, patch the ELF, change system
display settings or replace a mapped module. This is a mitigation requiring a
real long-run result, not a claim that the underlying renderer is repaired.

Source67 also addresses the measured repeated maps parsing and per-candidate
Session observations. It freezes 378 inputs, archive SHA-256
`9cf5b1b36b11538532592c12d5e471a7535d12525ae1a7fc1920ca852ce1e209`.
Native inputs remain identical to Runtime60/Probe43. Local regression ran 420
tool tests (8 skips), 166 execution tests plus 68 subtests, and 15 launcher tests
(1 skip); scoped Ruff, compile and diff checks passed. Six external fixtures
remain unavailable; the two default-off wire tests retain the earlier explicit
native60 wire evidence because their inputs did not change. Source67's live
same-state benchmark and 90-day acceptance must be read from its actual output.

## Actual Source67 Benchmark

The source67 comparison used the same paused galaxy-view world, date 63679776,
world identity 97556526767600 and input save SHA-256
`90bc63d74113d7865358b432f2f97c0b449d96a2f8dbdded7fc7e6cf40ec3f56`.
Each pass logically evaluated 351 Watches, without gameplay Post or Step:

| Frozen Resolver | Seconds | Native Validations |
|---|---:|---:|
| Source53 resolver and memory code | 264.7958 | 262 |
| Source67 cold observations | 16.3688 | 12 |
| Source67 warm observations | 12.4898 | 12 |

Cold/warm speedups were 16.18x / 21.20x. Neither optimized pass missed an
eligible type observed by the baseline. The frozen old resolver and memory code
used the common current Broker, planner and verified rule knowledge. This is
not a comparison of two whole historic installations, nor proof of equivalence
for every future state. Original failed source64 evidence remains retained.
The local comparison is `watch-engine-benchmark-67-comparison.json` in the
private evidence root.

Source67 then completed 40 daily evaluations and 40 confirmed one-day advances:
14,040 logical Watch checks, 453 validation calls, 92.94% parsed-query hit rate
and 1,328 dependency invalidations. Mean/P95 evaluation was 14.07 / 16.68 s.
Native checkpoint save averaged 3.17 s and the Headless step RPC 0.52 s. The
whole-loop estimate averaged 21.33 s (P95 24.41 s), including evaluation,
checkpoint save and the advance/status receipt interval. That interval uses
immutable receipt file timestamps, not CPU time. Source67 sent and verified
new research-start/cancel intents; inherited completed operations were not
repeated merely to increase the number of effect types.

The previous ninth-step renderer stall did not recur across these 40 steps.
The run instead stopped before its next Post/Step on a Python semantic mapping
gap: a newly active technology was absent from the initial-save area map.
This is not a native exception. Its complete failure and partial-day files
remain intact. The still-responsive paused world was saved at 2301.01.05,
SHA-256 `c1844ef4c5a2042201b05246443baa6b761d4c8b6b80a223e9a439702f049945`.
All prior dispatches were resolved and current-context pending was empty.
The exact-save intent history resumes at tick64; no old Step or Post is replayed.

## Semantic and View Continuation

Source68 adds current native research-list area provenance and verified
effective-script definition areas, rejecting ambiguous or conflicting sources.
A source-backed native-valid candidate whose semantic registration still fails
is recorded as a resolver gap; other candidates and Watches continue. No field
is guessed. Shared definition/build/SDK and fresh native submission gates stay.
Only `headless_validation.py` and its test changed from source67. Source68's
378-input archive SHA-256 is
`0ca13c045e7d28167c07702de9b13f81489618be004a224cb4b73549e3a3a954`.

Source68 stopped before binding a native grant: `view galaxy` replied
`ok view system 133`, and readback also reported the old system. Its clock did
not move. The guard correctly refused to proceed; zero new experimental Posts
or Steps occurred. Read-only settling plus repeating the view target did not
fix it. Exact ELF `LeaveSystem`/`OnLeaveSystem`/`OnNewFocusObject` evidence was
preserved. One existing Headless `hold Right 2f` camera pan followed by
`view galaxy` then worked in the actual frozen instance, with date, game ticks,
pause and speed unchanged. This is visual setup, not a gameplay execution path.

Source69 incorporates this one bounded fallback only after a known frozen
system-view readback. Unknown state, changed date/tick/clock or pre-existing
held input refuses continuation. It uses no clicks, guessed field writes,
binary patches, display configuration changes or repeated runtime loads.
The original exact progress save and intent history remain unchanged. Runtime
and SDK inputs are still identical to native60, Probe to43. Source69's 378-input
archive SHA-256 is
`2006b86272e70852f257342766a04168e1466fb54a5347f92dffed003e646165`.
Its controlled driver resumes at tick64, schedules 90 daily evaluations, then
continues in the same engine if successful and not stopped. Read actual markers
before claiming either acceptance or long-run continuation has passed.

Source69 local regression: 423 tool tests (8 skips), 166 execution tests plus
68 subtests, 15 launcher tests (1 skip), scoped Ruff/compile/diff checks passed.
Six external tool fixtures remain unavailable; unchanged default-off wire tests
retain the earlier explicitly enabled native60 wire evidence. The source68
new-test cursor expectation failure and fix, original view failure and all
diagnostic attempts remain retained alongside successful evidence.
