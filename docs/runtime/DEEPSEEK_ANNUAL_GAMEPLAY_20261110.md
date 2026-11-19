# Isolated DeepSeek Annual Gameplay

## Scope and Identity

The operator authorized one isolated Headless game, all model roles using
`deepseek-flash` with low reasoning, annual economic planning, and advancement
bounded by existing scheduled work. This experiment is not production and is
not a restart of the historical Qwopus campaign.

- Experiment: `deepseek-annual-20261110-01`.
- Server root: `/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021`.
- Source/config: `controllers/deepseek-annual-20261110-01` below that root.
- Raw evidence: `evidence/deepseek-annual-20261110-01`.
- Work and saves: `work/deepseek-annual-20261110-01`.
- Input: independent copy of the official Source22 stopped save, 2200.11.08,
  SHA256 `53981f6d1f2ed35a5013b94aff01efb1f319b36586332912cde8f536df8cecb1`.
- Launch: 2026-11-11T00:06:22Z (2026-11-10 16:06:22 America/Los_Angeles).
- Controller PID/start: 1370174/33599496; game: 1370353/33600430.
- First target: 2201.11.08, followed by boundary observation, due-work processing
  and normal save/stop. This is a one-year milestone, not game completion.

Economy, military and diplomacy review annually; the leader reviews every four
years. These periods are configuration of this isolated profile. The maximum
native advance is 360 days, bounded by earlier scheduled work. Existing unknown
outcome and pending-effect rules remain. No local model service was started.
All roles and three analytical lenses use the same hosted trained model.

The input save, production configuration, historical receipts and unrelated
services were not modified. Credentials were passed over authenticated SSH
stdin and stored through the existing secret store, not in source/config/logs.

## Observed Native Execution

At 2026-11-11T00:47:51Z, 31 one-day advances had completed. The game was processing
2200.12.09. Seventy model responses completed without an HTTP failure; valid plans
and native execution are established separately below.

| Model-selected operation | Intent | Observed result |
| --- | --- | --- |
| Factory in colony 0, zone 2 | `7e0d31ee15f34615ad2045b35942100a` | Native Post/Execute and queue insertion verified; item 16777219, 400 minerals, initial work 0/360 |
| Society technology `tech_doctrine_fleet_size_1` | `106a674c0a24415ab88a10683c8bdf7e` | Research selection verified, not completed research |
| Fleet 1 movement to system 222 | `bb92e38430fd46afb7b9c95ffed2e46a` | Accepted/dispatched only; automatic arrival verification remains absent |
| Research lab scheduled for 2200.12.01 | `build_research_lab_unity` plan node | Revalidated on the scheduled date and rejected before Post; no uncertain write or forced retry |

The rejected future task triggered the existing model correction path on
2200.12.02. After eleven additional model calls, the economy coordinator returned
a valid empty plan, citing low observed mineral reserves and lack of current
validated construction offers. It did not replay the rejected handle.

A subsequent read-only audit at 01:00:00Z found the original exact-target
revalidation: index103 still referred to colony0/zone1/building_research_lab_1,
`native_is_valid=false`, with native text `Lacking minerals 370`; the Scientific
Method prerequisite was satisfied. `post_invoked=false`, date unchanged and paused.
This establishes an affordability rejection, not candidate reordering or a failed
Post. The top-level generic message had lost the specific reason. Raw evidence:
`work/deepseek-annual-20261110-01/prepare-domain-e050d8a935fb4ce498f9fcd6f02e5ee7/`
`phase2-provider-4b096e6ca57245e38ccbbb3d984b4e9d-completed.json`.

Factory queue verification is not completed-building or marginal-output proof.
The initial historical deterministic research action and separate engineering
fixture Posts are excluded from these three model-directed Posts.

## Defects Exposed and Repairs

### Rule Parse Error Scope

The real rule package contains six parse failures in prose documentation, edicts,
scripted effects and events. The previous source binding invalidated every
definition whenever any package file failed. Consequently building and technology
facts were reported unknown despite successful parsing in their own namespaces.

The local repair scopes definition uncertainty to the relevant definition family
and shared inline-script/variable namespaces. Workforce economic-batch conversion
depends on its defines/variable namespaces and exact engine version. Global parse
errors remain recorded and package status remains degraded. Runtime correspondence,
conditions and unresolved scripted mechanisms are not promoted to known facts.

Changed local files:

- `src/iag/rules/store.py`
- `src/iag/rules/decision_facts.py`
- `src/iag/rules/semantic_facts.py`
- `tests/rules/test_decision_facts.py`
- `tests/rules/test_workforce_units.py`

Focused regression: 132 passed, 1 skipped, 27 subtests; Ruff E9/F passed.
Earlier fixture failures remain preserved. A separate read-only process tested
the repair against the running experiment's actual immutable rule database:
factory, research lab and selected technology changed from unresolved to resolved
definitions, all six source failures remained, correspondence remained unknown,
and the verified defines AST yielded 100 workforce units per resource-template
batch. This is not a population-count divisor.

This repair is **not deployed into the live controller**. Audit modules run in a
separate process. No hot replacement, game operation or model call was performed
by that audit.

### Pending Movement Verification

The Harness verifier reads the stored Broker receipt; it does not inspect arrival
for this movement action. Its accepted receipt therefore remains pending, and the
existing safe pacing rule selects one-day checks. Department models are not called
each day. The campaign demonstrates cross-date execution and correction, but not
yet the desired large-step efficiency while this accepted movement is pending.
No receipt or safety gate was changed to disguise this limitation.

### Revalidation Feedback

A local, not-yet-deployed repair in `native_domain.py` retains the native candidate
identity on rejected rows and propagates the native reason only when it matches
the requested historical target at that search position. Reordered candidates do
not lend their reasons to another target. A not-started validation remains
unevaluated, not illegal. No new validation, Post, retry or permission bypass is
introduced. Tests cover exact rejection, changed identity, missing identity,
not-started budget and successful current-target preparation.

Focused feedback/NativePlay/provider regression: 56 passed, 22 subtests. The raw
historical rejection and receipt were not edited. The live controller still uses
its frozen source, so this test is not a claim that corrected feedback was consumed
in the running game.

## Test and Evidence Boundaries

Local broad validation: 1081 passed, 2 skipped, 272 subtests, with two previously
known unrelated Bridge failures. Linux broad validation: 1094 passed, 4 skipped;
13 packaging-input failures were repaired and targeted reruns passed. Optional
Galaxy Meeting activation and a .NET SDK development-build test remain unvalidated
in the server environment. The deployed prebuilt parser passed actual Linux parse
validation. These are not claimed as an entirely clean full-suite result.

First-day evaluation took 1236.89 seconds including a cold rule-index build.
The initial scientific/factory/fleet selections came from recorded model plans,
not Supervisor-selected actions. All raw model requests, tool evidence, receipts,
step journals, saves, failed diagnostics and source manifests remain under the
experiment paths above.

Actual game PSS was approximately 6.43 GiB. At 00:47:51Z host available memory was
about 4.49 GiB and memory PSI averages were zero. Historical host swap is nearly
full; game swap was 2476 KiB, controller swap zero, and no OOM kill was observed.
Earlier pressure transients remain in the raw samples. The unrelated 8188/8189
services were untouched.

## Acceptance Status

As of the snapshot above, the one-year target has not been reached. Long-term
economic improvement, completed factory effects and 3-5-year autonomous operation
are not established. The next section will record the actual terminal milestone
or stop evidence, not extrapolate from process liveness.

At 01:00:03Z the game had reached 2201.02.19, with no hold or new model calls since
the correction. The 70 completed calls reported 941,887 input tokens (466,432
cache-hit), 54,072 output tokens, and 995,959 total tokens. Cache hits are a subset
of input, not extra tokens. These are actual API usage, not an estimated dollar
cost or a comparison against a differently configured historical campaign.

## Operator-Requested Pause

The latest operator instruction superseded the one-year run target: apply the
repairs, exit Headless, and wait for a later testing session. No further gameplay
or model-only experiment is authorized by this checkpoint.

Normal save/stop completed 2026-11-11T01:14:00Z. Both controller and game identities
were independently confirmed absent at 01:14:06Z and again at 01:17:19Z. Exact save:

`/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/work/deepseek-annual-20261110-01/saves/supervisor-stop-bbee3afe/autosave_2201.05.11.sav`

SHA256 `8b9fd3186abf93ebb7bfc6630e50cbaf7cab7e9f8fc083ffafacb885902f4d70`.

There was no planning hold or HTTP failure. This is not the one-year milestone,
not a completed game, and not a successfully built laboratory. The actual lab
rejection was valid resource enforcement. The repairs address absent cost evidence
and the loss of its specific native reason; they do not remove affordability rules.

Cold-resume inspection also identified a retained dispatched movement whose old
offer belongs to the prior native instance. `NativeHarnessAdapter.verify` now
recognizes a correctly bound historical dispatch and retains pending-effect status
without dereferencing or replaying the old offer. Same-instance missing offers and
country mismatches still raise; no historical receipt becomes effect-verified.
The original safety pacing gate still sees this pending verification.

Local resume/Native/controller regression: 68 passed, 3 subtests. An earlier
mistyped test path collected no tests; its failure record is retained separately.
The repaired source is applied separately at
`/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/controllers/deepseek-annual-20261110-02/source`.
Nine scoped files differ from the preserved stopped source. Linux targeted
regression passed 145 tests in 43.66 seconds; all 632 manifest files verified.
Manifest SHA256: `9246e1fd38ebd19b5ce94a5e1a7add4d856e92b09cdbc8d77440ae88552c5582a`.
The initial packaging verification failed on Windows path separators in two
evidence-manifest entries; source was unchanged at that failure. A state-checked
continuation normalized those paths, verified every digest, and applied the fixes.
The failure record and original archive remain preserved.

At 01:21:14Z the final server audit found no Stellaris or Supervised Gameplay
controller process. Source02 has no launch record and an explicit
`OPERATOR_HOLD.json`. No post-stop model call or game operation occurred. Old
source, receipts and model history remain immutable. Resuming this checkpoint
requires the operator's next instruction.

The final saved observation also records fleet1 idle in system222, independently
consistent with arrival; its automatic receipt remains dispatched, not upgraded.
The factory queue is at183/360 work, not complete. Mineral stock is135.22163.
Laboratory construction remains unperformed. These state observations do not
retroactively change the prior receipt tiers or claim a successful repair gameplay
test. Such a test was explicitly deferred by the operator.

## Explicit Rejection Feedback Follow-Up

Operator requested that refusals such as insufficient minerals explain their
cause to the model. The date-change preparation path already forwards the native
reason. Inspection found that final same-date pre-Post validation still replaced
it with a generic message. That path now checks exact target identity first,
includes the native reason in its error, and retains the complete reason in
`native_rejection` evidence even where the existing short detail field is bounded.
Unknown validity and an unreported cause remain explicit, not inferred from stock.
No rule, permission, idempotency key or retry mechanism was changed.

Regression verifies propagation through Broker normalization, zero submissions
on rejection, rejection identity isolation, missing/unknown reasons, and delivery
of the stored reason to all three economy proposers and the coordinator's correction
context. These are deterministic offline tests, not real model acceptance.
Local:64 passed/25subtests; Linux:64 passed in7.59seconds. The initial malformed
unknown-validity fixture failed contract validation; its original XML remains.

Latest prepared source is now
`ROOT/controllers/deepseek-annual-20261110-03/source`, not Source02.
632files verified; manifest SHA256
`33e05a7a3058f91513d03de4bc0e694cbc61c511330cfad3c330c9835ec81b37`.
At2026-11-11T01:34:42Z no game/controller existed, no model/game operation was
performed, the same2201.05.11save hash matched, and Source03 remained UNLAUNCHED
with an explicit operator hold. Source01/02 and all historical receipts remain
unchanged. No automatic resumption is authorized.

## Authorized Resumption on 2026-11-11

The operator explicitly resumed testing. Source03 launched at09:37:21Z with
controller1915427/start37025345 and game1916243/start37029327. Prelaunch verified
all632source hashes, unchanged native pins, exact2201.05.11stopped save, no game
or controller, and three memory-reserve samples. The model-list check confirmed
deepseek-flash; no local model service was started. The original hold file remains
historical evidence; OPERATOR_RESUME_20261111.json records the new authorization.

Ready state resumed the saved date with HumanAI disabled and retained platform
history. First-cycle planning is not a new Post or a confirmed Step. The previous
rejected laboratory receipt was retained verbatim, not rewritten to add the newly
implemented reason retroactively.

### Query Continuation Presentation Defect

Actual economy requests exposed a separate bug: SemanticPresentation treated the
32-character read-only market continuation as internal metadata and replaced it
with `[internal reference omitted]`. The model explicitly reported the missing
cursor, tried offset11, and received `snapshot_bound_cursor_required`. The native
scope gate behaved correctly. This is an engineering loss of query evidence, not
a gameplay rule or model failure. Source03 context/monitor evidence preserves it.

A two-file offline repair gives returned page cursors scoped P-references, separate
from I-action handles. The backend restores the exact cursor only within that
presentation, preserves its audit mapping, and presents the corresponding query
schema. Native authority, cursor binding, candidate identity and Post logic are
unchanged. Empty pages, repeated rounds, Python query strings, export/reload, old
exports and cross-role/snapshot/session isolation are tested. Model-authored page
shapes do not register new cursors. Construction still has no model pagination.

Local90tests/19subtests and Linux90tests passed; Ruff E9/F passed. Separate Source04
is staged, not hot-loaded:632files, manifest
`01c22e6213653050d1b8fd4c2ab069bb54c794c7b91d402ed4f31b97bd381e5b`.
Patch archive SHA256
`cbad2c4169755a50e016bf297c35fd0396ac7811d4ec29556084a11e6612c2b8`.

At10:16:20Z Supervisor requested normal STOP/save for immutable repair deployment.
At10:18:57Z the old controller had not yet stopped:38paired model responses,
no new intent, Post or Step. Rule indexing and serialized construction queries
were observed doing actual CPU/native work; sleeping parent threads alone are not
a hang diagnosis. A later explicit stopped-save/identity audit is required before
configuring or launching Source04. No signal, game adoption, replay or gate bypass
was used.
