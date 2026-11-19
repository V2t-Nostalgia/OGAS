# First Supervised Gameplay: 2026-10-28

## Authority and Scope

The operator authorized one independent Headless campaign using a previously
verified initial save. The local Qwopus models choose strategy and actions. The
Supervisor diagnoses engineering failures, preserves evidence, and may hold the
game; it does not replace the models' strategic choices. Completion requires a
real terminal game outcome, not a fixed number of controller iterations.

All four API aliases use the same Jackrong/Qwopus3.5-9B-v3-GGUF Q4_K_M weights.
Department prompts and three analytical lenses do not constitute separately
trained experts. No inference service or GPU assignment was changed.

## Saved Baseline

- Local main HEAD: `9b8a91dd3d9e118c869fb94c83eed2056da53885`.
- Full working-source snapshot, Git bundle, binary diff and per-file SHA256 list:
  `.runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/`.
- Remote evidence root:
  `/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/evidence/`.
- The initial deployment's `source-checkpoint/` contains a complete deployed
  source archive and Git history on the data disk, not only in `/tmp`.
- Unrelated frontend and Bridge changes were preserved. No commit, push, tag,
  release, GPU reconfiguration, or shared-workspace overwrite was performed.

The selected original fixture is `fixtures-user-01/headless_test2.sav`,
Commonwealth of Man, 2200.01.01, SHA256
`ac3e2cd6705c731079c7be43c35464669e12b0d5bc2b05ed90be5905750cd473`.
Player identity is obtained from the actual save rather than a worker number.

## Initial Native Run and Engineering Hold

Deployment `/tmp/ogas-supervised-20261028-01` launched an independent game with
Runtime289 (revision45) and Probe88, each loaded once. Exact library mappings and
hashes were inspected. Both HumanAI flags were read as false. The game remained
paused at 2200.01.01 while the leader, department, three proposers and coordinator
made real API calls. Raw request/response records are in `model-calls/`.

The first day exposed two integration defects:

1. The coordinator returned an invalid `action.title` field and invented action
   categories. The strict plan schema rejected the plan before its submission.
2. The inherited deterministic research selector was still active despite the
   model-autonomy requirement. It selected `tech_administrative_ai`, producing a
   verified receipt. This is **not model-directed gameplay evidence**.

The controller held before the first Step. There were no unresolved native
requests in its recorded context. The Supervisor requested the normal STOP
boundary, retained the actual post-research world, and verified both owned
processes exited. No operation was undone or replayed. The continuation save is
`work/sg-01/saves/supervisor-stop-14a95350/autosave_2200.01.01.sav`, SHA256
`86d5aba871cee0c02036af5936a79c18eb4ece58c3b3849b28f43cc8b49fc0e1`.

Independent evidence includes `health-06.json`, `health-07.json`,
`behavior-01.json`, `stop-request-01.json`, the original native receipts, and
`days/00000000/evaluated.json`. These are retained as failures/limitations, not
rewritten into a successful model-run day.

## Corrections

- Expanded separate leader, coordinator, economy, military and diplomacy
  responsibilities in `src/iag/harness/profiles.py`. The expert lenses cover
  feasibility, risk and alternatives without prescribing a strategy.
- Added explicit `research_decision_mode`. The existing deterministic default
  remains available for other users; this Qwopus profile selects `model`, so only
  model-generated ordinary plans choose research.
- Invalid coordinator output receives bounded model-side repair feedback before
  any submission. The executor does not silently rewrite actions or replay game
  calls. Plan actions must be discovered write tools in the department scope.
- A stopped-world continuation retains platform state and historical receipts,
  validates the exact save hash, and cancels only old scheduled handles when the
  native world is rebound. Current offers must be rediscovered.
- Unclassified research-native internal commands are not automatically granted
  player-facing authority. Qualified built-in production tools and explicitly
  classified gameplay contracts remain available. Missing classification is
  recorded as a limitation, not inferred permission.

Local regression `policy-regression-05.xml`: **703 passed and 227 subtests
passed**. Earlier collection-mode failures and the corrected test fixture are
preserved. The same broad server run initially found two failures because the
shared Python environment lacked the declared `pydantic-monty` Harness extra.
The correction uses a dedicated controller environment, leaving the shared
environment and LM Studio untouched. Its separate test result must be checked
before launching the continuation.

The isolated R730 environment subsequently passed all 703 tests. Source02 was
stopped normally before any model call: a static review found that the partial
research census incorrectly excluded compiled production actions, including
`start_research`. Source03 separates the actual compiled descriptor manifest
from research-native classification. It does not introduce a command-name
whitelist or grant unknown internal contracts. The added regression and full
server suite passed **704 tests in 40.32 seconds**.

Source03 resumed the exact Source02 stopped save, SHA256
`c2d07e4dd9b74aeb7501dce417efe5b49dc1eb20928a26d639ba25dccd58ae56`,
at 2026-10-28T18:55:27Z. Its immutable 954-file manifest SHA256 is
`12c448de79a4f463e364d1be6fddf5e44b00c60ae5925c2b0ecd016975edb0258`.
The new controller's initial identity is PID606931/start151549521; subsequent
inspection must read the actual launch and session identities. Runtime and Probe
remain unchanged and are loaded once in the new child. No live module replacement
was used. A technical rebind event asks the model to reassess current tools and
state without supplying a strategic directive. At launch, model-directed native
execution and date advancement in this corrected continuation remained unverified.

Source02/03 archives, all environment-test failures and successes, configuration,
manifests and repair packages are retained under each run's `source-checkpoint/`
on the data disk. `stage-03.json`, `launch-03.json`, `health-12.json` and
`preserve-03.json` link the local supervision record to those originals.

## Source03 Resource Hold

Source03 finished binding at 19:03:29Z with player0 (CoM), both HumanAI flags
false, distinct role prompts, model-only research and compiled `start_research`
available. Actual copied-library mappings matched the session manifest exactly.
The leader and all three proposer instances made real calls. The coordinator's
invented diplomatic actions were rejected before submission and fed back to the
model; subsequent discovery/load calls are preserved, including invalid calls.
The Supervisor did not replace the proposed strategy or supply an action target.

The last coordinator request timed out. The day recorded 20 successful model
responses plus one failed API call, zero submissions, zero pending native
requests and no completed Step. Model assertions, proposals and valid JSON are
not executable or effect-verified evidence. `behavior-03b.json` and
`health-17.json` contain the original observations.

At 19:15:35Z, host audit measured MemAvailable650976KiB (approximately0.62GiB),
memory-pressure full avg60=44.36%, and the controller waiting in
`folio_wait_bit_common`. Even a read-only LM Studio `GET /v1/models` timed out
after15seconds. These observations establish severe host memory pressure and
service unavailability; they do not prove which individual process caused it.
No inference service, GPU allocation or unrelated process was changed.

The Supervisor requested the normal save/stop boundary. Both owned controller
and game exited; the exact stopped save is
`work/sg-03/saves/supervisor-stop-c9f32889/autosave_2200.01.01.sav`, SHA256
`9cee88a6df039446ca81fc0bc725e51ca2050e2130acc5ea9eb6b01d28c9472b`.
`health-18.json` confirms exit and approximately7.03GiB available RAM afterward,
still below the12GiB startup reserve. This is a supervised resource hold, not
game completion, native execution failure or permission to reset the campaign.
Do not enter a restart loop or unload models without authorization. Read-only
supervision can continue; resumption needs sufficient stable host headroom and
a responsive inference API, preserving this save and the original model history.

Final local source03 regression: **704 passed and227 subtests passed**
(`policy-regression-07.xml`). These tests do not establish autonomous gameplay.

## Runtime Discipline and Remaining Limits

The runner composes the existing PlatformService, AgentHarness, PlanBook,
Scheduler, NativePlayService and Broker. It does not implement another strategy,
registry or command queue. All model-driven game changes remain on the native
Broker route. Daily steps are journaled once after the day's submissions settle;
lost confirmations are reconciled through reads, not repeated Steps or Posts.

The initial pacing is one contiguous game day per loop. Model deliberation uses
the existing role cadences, scheduled plans and event machinery. The operator
subsequently allowed Supervisor-controlled pacing, but that is not permission to
skip unresolved effects or fabricate elapsed game time.

The controller deliberately holds on unresolved outcomes, unsafe resources or
engineering failures. This is not yet proof of unattended full-game completion.
Monitor disk growth from native saves and raw capture, memory/swap deltas, model
tool failures, stale offers, accepted/execute/effect distinctions, and actual
date progress. Known model mistakes must remain visible in the raw records.
There is not yet an independently verified terminal-victory detector.

The active supervisor heartbeat checks actual deployment/PID identities and
records meaningful progress or incidents. The old capability-acquisition
heartbeat remains paused. For the latest run, read the highest numbered
`/tmp/ogas-supervised-20261028-*/launch.json` that actually exists; a source-only
stage is not a running deployment. Do not restore old PIDs or restart from the
original fixture after a successful game operation.

## Direct Qwopus Backend Handoff (2026-10-28)

The operator unloaded the LM Studio models and authorized direct management of
four Qwopus backends with the previous model settings. This supersedes the old
prohibition on changing these model processes, not the boundaries for unrelated
processes, native game authority, or campaign continuation. LM Studio itself was
not stopped or reconfigured. The supervisor automation was found **PAUSED** and
must not be silently re-enabled by inference deployment.

The direct deployment manifest is on R730 at:
`/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/inference/qwopus-direct-20261028-01/deployment.json`.
It records exact process start identities, binary/library and model inputs,
command lines, environment, individual logs, health, slot and model responses.
The executable is the installed CUDA12 llama.cpp 2.25.2 `llama-server` (cb295bf),
started directly, without the LM Studio application worker layer.

| Alias | R730 API Base | GPU |
|---|---|---|
| `qwopus3.5-9b-v3` | `http://127.0.0.1:12401/v1` | RTX 3080 |
| `qwopus3.5-9b-v3:2` | `http://127.0.0.1:12402/v1` | RTX 3080 |
| `qwopus3.5-9b-v3:3` | `http://127.0.0.1:12403/v1` | RTX 2080 Ti |
| `qwopus3.5-9b-v3:4` | `http://127.0.0.1:12404/v1` | RTX 2080 Ti |

These are server-loopback URLs, not laptop-loopback URLs. Do not expose the
unauthenticated APIs publicly or assume an SSH forwarding path already exists.
All four processes use the same Q4_K_M GGUF. Each retains 120000 requested context
tokens, four parallel slots, 32 GPU layers, 18 generation/prompt threads, logical
batch 2048, physical batch 512, flash attention and GPU FP16 KV cache. Native
alignment reports 120064 tokens. Unified KV is shared by four slots per process:
this is not four simultaneous independent 120k contexts, and it is not a fixed
30k limit per slot.

Explicit auxiliary-cache controls are new: `--cache-ram 512` MiB per process and
`--ctx-checkpoints 2` per slot. The installed binary defaults were 8192 MiB and 32
checkpoints. These limit optional reuse state, not total process RAM or active
model context. They are not proof that the earlier LM Studio growth was a leak.
GPU allocation, model quantization and user-requested context were not reduced.

Harness integration reuses the existing per-role `ModelEndpoint.base_url`.
`qwopus_platform_profile(..., instance_urls=...)` accepts a complete mapping of
the four aliases; partial maps fail closed instead of falling back to port1234.
The CLI and model-only preflight accept `--instance-urls <mapping.json>`.
`supervised_gameplay.py` accepts the corresponding `model_instance_urls` config
object and validates it before runtime preparation. Role prompts, shared-weight
expert lenses and model-owned strategy are unchanged. The generated profile is
unprivileged (`execution_authorized=false`); model readiness grants no game
authority. The immutable original source03 remains unchanged.

The first direct protocol qualification passed structured function calls and
tool-result consumption on all four aliases through the existing OGAS model
client. Evidence lives under local `supervised-20261028-01/direct-inference-*`
and the remote deployment directory. No game was launched, no Native Post was
sent, and no game day advanced during this backend migration. A future cold
continuation must preserve the exact stopped save and platform history above,
use a newly verified controller source/config with the endpoint map, and recheck
pending receipts, current process identities and resource reserves. Never start
the old source03 config against the unloaded LM Studio aliases as a fallback.

### Routing Regression and Load Evidence

The six-file routing patch is frozen as `direct-routing-patch-02.tar.gz`, SHA256
`0426574e908707cb190e6d60cf3d5d2bb4d94287ba72d115a9bdd722624c4151`.
Remote `routing-source-02` contains 955 hashed inputs, derived from immutable
source03 plus these routing/test files; it is not a running game deployment.
Local `direct-routing-regression-05.xml`: **711 passed, 227 subtests passed**.
Remote `routing-validation-02.json`: **711 passed**, 26.84 seconds, followed by
successful protocol qualification on all four actual endpoints. Ruff and
`git diff --check` passed for the applicable edits. No Git push was performed.

`load-verification-02.json` records three rounds of sixteen concurrent synthetic
requests (four per instance), **48/48 successful responses**, then a successful
36057-input-token request on instance1. That request exceeded a hypothetical30k
slot partition; it does not test full120k capacity or simultaneous120k requests.
After this load, aggregate PSS was5.081GiB and remained effectively unchanged
during45seconds idle. Sampled aggregate peak during the concurrent rounds was
6.580GiB; sampled minimum host MemAvailable was19.379GiB. Sampling is not a
continuous peak bound. The logs show actual auxiliary-cache eviction at the
configured limit.

Following the subsequent protocol requalification, `direct-inference-status-02`
at23:55:06Z recorded a larger retained working set: aggregate PSS approximately
7.10GiB, MemAvailable approximately19.21GiB, all four endpoints healthy/idle and
zero swap in these four processes. The earlier5.081GiB must not be presented as
the final or fixed footprint. Repeated protocol/cache-transition evidence must
be inspected before making stronger stability claims. The historical LM Studio
18.83GiB PSS measurement was taken after different work and is not a controlled
matched-workload comparison or proof of a leak.

Failed and corrected diagnostics remain visible. The first concurrent probe
aborted when a5-second `/slots` read timed out during batching; subsequent health
checks found all four original processes healthy. Its original logs and failure
are preserved; its unrecorded response bodies are not counted among48successes.
The revised probe retains each response and samples `/proc` without making a
busy monitoring endpoint a prerequisite for collecting inference results.

An expanded Platform test scan returned132passed/1skipped/2failed in unrelated
Bridge tests: a disabled Galaxy Meeting feature returned503, and save discovery
found263local saves rather than the fixture's expected1. That result remains in
`direct-routing-regression-01.xml`; those files were not modified for this task.
Two test-collection attempts used the wrong import mode/PYTHONPATH and are kept
as`-02.xml`/`-03.xml`; the corrected documented environment produced`-05.xml`.
The new endpoint tests also caught a Pydantic URL/string conversion error before
deployment, which was fixed and rechecked. No full-repository-green claim is made.

The follow-up `direct-inference-cache-transition-01.json` re-ran three complete
four-endpoint protocol checks (24additional synthetic model responses), without
restarting or clearing the servers. All passed. Aggregate PSS moved from7.097GiB
to7.034/7.035/7.036GiB after the successive rounds, then remained7.036GiB after
45seconds idle at2026-10-28T23:59:00Z. Host MemAvailable was19.185GiB, with memory
PSI averages at zero. This bounded repeat shows a short-term plateau under this
specific workload, not a long-duration or all-context-size leak exclusion.

Backend migration is complete; campaign resumption was not part of this change.
All four model processes remain running. The supervisor automation remains
PAUSED with its prompt updated to the new endpoint manifest and continuation
boundaries. Local routing changes are preserved, and the verified immutable
server copy and original failure evidence remain available; no signed commit,
shared-main overwrite, game restart, native submission or Step was performed.

## Authorized Campaign Resumption: Source04

The operator explicitly authorized both campaign continuation and recurring
supervision after the direct-backend handoff. Source04 was launched at
2026-10-29T00:18:12Z from the exact source03 stopped save, SHA256
`9cee88a6df039446ca81fc0bc725e51ca2050e2130acc5ea9eb6b01d28c9472b`.
It did not reload the original fixture or repeat the legacy research action.

- Source: `/tmp/ogas-supervised-20261028-04/source`.
- Manifest: 955 inputs, SHA256
  `d622f2de425ac3e228222e29384af0b2722aff3baf3efb9aab541e8d1523b982`.
- Controller: PID1000086 / start153486032.
- Initial game: PID1000192 / start153486629, port52891.
- Run: `ROOT/work/sg-04`; evidence: `ROOT/evidence/supervised-20261028-04`.

These are launch identities, not permanent session assumptions. Runtime289 and
Probe88 are unchanged. Complete per-alias routing uses ports12401-12404, with no
LM Studio1234 fallback. The immutable source adds resource checks before and
after every model call and logs the actual endpoint and resource samples. A
successful response is preserved even if its post-call memory check requests a
hold. Startup requires12GiB MemAvailable; runtime checks retain4GiB and the
evidence disk retains12GiB. These are safety checks, not a claim of bounded peak
memory during a single inference request.

Read-only continuation audit found no pending request in the stopped world's
context and no uncertain Harness intent. The shared research ledger still
contains42 unresolved historical requests from unrelated worlds; they are
preserved, not retried or reclassified. The platform's one verified intent is
the source01 deterministic research action, not evidence of model gameplay.
Source03's21 model requests are paired:20 completed and1 recorded timeout.
The continuation copies platform history and receipts, cancels stale scheduled
executable handles, and requires the models to rediscover current-world tools.

Local `resume-regression-04-01.xml` passed713tests and227subtests. The frozen
server source passed713tests in24.28s. The two-file resume patch SHA256 is
`1bcf7217d0ef91018ad7daf9c9147d98f736b8d565a4245e88955cac86682e76`.
`resume-preflight-04-01.json`, `resume-stage-04-01.json`, and
`resume-launch-04-01.json` preserve preflight, history audit, tests and launch.
Source/config/test archives are under the new output's `source-checkpoint/`.
No unrelated worktree changes were overwritten and no Git push occurred.

The `ogas-supervised-gameplay-supervisor` heartbeat is ACTIVE every15minutes.
The old `ogas-phase-ii` heartbeat remains PAUSED. Supervision must also examine
model behavior, actual game progress, receipts and effects, not merely process
liveness. The models retain strategic control. The initial health19 snapshot
was still loading, with no model call, failure or confirmed game step; subsequent
health/evidence supersedes it. Do not claim resumed gameplay completion from
this launch record alone.

### Source04 Binding and Initial Model Activity

At00:26:32Z, `ready.json` bound the preserved CoM player (`country_id=0`,
`EMPIRE_DESIGN_humans2`) to world99940678240320 / Runtime135503395150176.
HumanAI enabled/forced are both false. The actual role profile routes leader and
coordinator to12401, economy to12402, military to12403, and diplomacy to12404;
the three shared-weight analytical lenses retain their original role separation.
`continuation.json` confirms timeline3, preserved history/receipts, invalidated
old scheduled handles and no replay of old requests.

At00:29:26Z, `resume-monitor-04-02.json` records8started model calls,7completed,
0failed, no Supervisor failure and no new Harness intent. The leader used tool
discovery and native capability/instance queries before returning its own
strategic directive; diplomacy then entered its own discovery loop. Supervisor
did not choose or edit the directive. This is genuine model activity in the
loaded campaign, not yet evidence of a new successful Native Post or completed
Step. Raw messages, responses and queries remain in the experiment directories.

That snapshot has13.08GiB MemAvailable, approximately6.47GiB game PSS and6.66GiB
aggregate model PSS. These six owned processes have zero VmSwap. Host swap is
nearly full and did change during loading; memory PSI full avg60=0.04%, so the
historical swap total alone is not evidence of a current severe stall. Continue
tracking growth and PSI under actual model workload rather than extrapolating
from this early snapshot. `startup-passive-watch-01.json` preserves the loading
resource series, including its transient pressure instead of hiding it.

### Direct Parallel Inference Timeout and Source05

Source04 subsequently exposed a transport deadline mismatch, not a proven
memory failure. Three HIMA expert calls timed out at the configured180seconds.
Their server logs show ongoing decoding at approximately7-17tokens/second in
the overlapping workload and client cancellation with1847/2000/2718tokens
generated, below the existing4096-token limit. The requests contained roughly
50kcharacters of messages. `resume-inference-diagnostic-04-01.json` preserves
request sizes and raw server log tails. Do not substitute the earlier isolated
66.7tok/s observation for this parallel workload or claim a definitive cause
for the throughput difference without further measurement.

All16 source04 model requests are paired:13completed,3failed. The incomplete
ensemble caused the existing engineering hold before any game Step. Supervisor
requested normal STOP at00:38:30Z; the controller saved and exited at00:38:32Z.
No new Harness intent or model-directed Post was recorded. All original failure
records remain. The exact new stopped save is:
`ROOT/work/sg-04/saves/supervisor-stop-cb14e1fe/autosave_2200.01.01.sav`, SHA256
`4f1ee97737284f9354f74e4d21eb31ca283c35b61da639bad5368af144c3346f`.

The direct-endpoint profile now allows900seconds per HTTP request, retaining
4096output tokens, zero automatic retries, the same model settings and all
prompts/authority checks. Shared LM Studio profile defaults remain180seconds.
This is a bounded transport accommodation, not strategic intervention, a
generation speed improvement or permission to replay game writes. Local
regression remains713passed/227subtests; frozen Linux regression713passed in23s.

Source05 launched at2026-10-29T00:41:26Z, controller1021905/start153625452, from
that exact stopped save and source04 platform history. Its955-file manifest SHA
is`7049af50f66e6482f3ea314f81dc3ac03ff89a0a7d29afd03883e8e97021bf75`.
Source:`/tmp/ogas-supervised-20261028-05/source`; run:`ROOT/work/sg-05`;
evidence:`ROOT/evidence/supervised-20261028-05`. Only the profile and its regression
test changed from source04; no loaded module or backend was hot-replaced.
The resumption audit again found no current-world unknown request or unresolved
Harness intent;42 unrelated historical requests remain preserved. Source05's
actual model behavior and progression must be checked from its subsequent
records, not inferred from this tested configuration or launch.

At00:51:49Z, health22 and `resume-monitor-05-01.json` verify the actual source05
game1021969/start153626045, world98405777910864 / Runtime136622105004384,
CoM player0 and HumanAI disabled. All five role endpoints and three expert
endpoints report the new900second deadline in the actual ready profile.

At00:55:31Z, `resume-monitor-05-02.json` records11started model calls,
10completed and0failed, with no Supervisor error. All four aliases have actually
responded in this campaign. Expert responses taking188.26seconds and274.15seconds
completed successfully, directly demonstrating that the old180second deadline
would have been insufficient. Another expert call is still in progress; this is
not a claim that the complete planning/execution cycle has finished.

MemAvailable is12.07GiB and current memory PSI averages are zero. The earlier
source05 process sample has6.47GiB game PSS, approximately7.95GiB aggregate model
PSS, and zero VmSwap in these owned processes. Host swap remains nearly full;
continue measuring, do not declare a long-term leak exclusion. The first game
day is still in its decision phase, with no new model-directed Post or confirmed
Step and only the preserved legacy verified intent. Source05 remains running;
the supervisor heartbeat remains ACTIVE every15minutes. Native actions, later
effects and eventual game completion require their own subsequent evidence.

### Output Budget Transport Defect and Source06 (2026-10-29 UTC)

The 00:58 heartbeat found a further engineering defect. Source05's remaining
expert request continued past 15,823 decoded tokens in the actual llama-server
log, although its endpoint configuration declared a 4096-token output budget.
The shared Chat request builder never put that budget on the wire. Earlier
references to "4096 output tokens" described configuration, not an enforced
limit. Raising the HTTP deadline alone did not fix this defect. Source05 ended
with 10 completed model calls and one 900-second timeout, no model-directed
Post, no confirmed Step and no current-world pending native request. The
existing engineering hold prevented game advancement.

Normal STOP was requested at 01:08:19Z; the controller saved and exited at
01:08:26Z. `health25-source05-stop.json` confirms both owned process identities
exited. The new exact stopped save is
`ROOT/work/sg-05/saves/supervisor-stop-234d3751/autosave_2200.01.01.sav`, SHA256
`31335c1c052c4a4b444c011f1fd21bd08e6572f914ad5470b3776d27d79df9d4`.
All failed requests, old saves, contexts and the legacy deterministic research
receipt remain intact; no unknown request or Step was replayed.

Source06 corrects three existing modules, with three regression-test files:
`model_client.py` sends the endpoint output ceiling, validates explicit lower
limits and retains usage/finish metadata; `chat_stream.py` retains the same
metadata for streams; `harness/planner.py` rejects truncated plans and tool
calls before dispatch. At most two bounded, unsubmitted model corrections are
allowed, requesting a concise complete response without choosing its strategy.
Repeated truncation still holds safely. HTTP retries remain zero and the
900-second deadline, four backends, contexts, GPU settings and role prompts
are unchanged. No Native Runtime/Probe/SDK changes were made.

Local regression passed 757 tests and 238 subtests. The expanded frozen-server
regression passed 757 tests in 25.75 seconds. Its first collection attempt lacked
the existing tests' `httpx2` dependency; the failed XML/log remain. Matching
Anthropic 1.8.0 and httpx2 2.13.1 test dependencies were installed into a separate
stage-local test directory, not into the production environment. The production
Python and inference dependencies are unchanged. `git diff --check` passes.
Ruff reports the same seven pre-existing findings in `model_client.py` as HEAD;
there are no new findings in these six changed files, not a clean whole-repo
lint claim.

At 01:17:07Z, a synthetic non-game test used the real request builder and SDK
against all four real endpoints. Each request specified 16 output tokens; every
backend returned exactly 16 completion tokens and `finish_reason=length`, with
raw request, response and normalized metadata preserved. This proves the wire
limit and truncation metadata, not gameplay. Earlier diagnostic attempts with
missing endpoint defaults and a non-JSON URL value are preserved separately;
they were diagnostic errors, not Native failures. See `budget-wire06-04.json`
and remote `source-checkpoint/output-budget-wire-proof.json`.

Source06 launched at 01:17:48Z, controller1055864/start153843654, from the exact
source05 stopped save. Source: `/tmp/ogas-supervised-20261028-06/source`;
run: `ROOT/work/sg-06`; evidence: `ROOT/evidence/supervised-20261028-06`.
Its 955-file manifest SHA256 is
`29329cf6e677bad200d2f4b78891687282e517bb160bce2c09cf4ad15992cc59`.
The six-file patch archive SHA256 is
`0b8e7989c2b06d60cebbbc6fea74d872b7db5a3df662ffea4c1a49466b1fe60a`.
The exact delta, both server test attempts and synthetic wire evidence are
archived with the deployed source. Startup alone is not evidence of completed
planning, model-directed execution or a completed game; follow actual subsequent
ready, model, intent, Step and effect records. Other worktrees/services and all
four inference processes were left untouched.

At 01:27:51Z, `monitor06-first.json` and `health26-source06-first.json` confirm
game1055941/start153844259, world102866335393488 / Runtime126748670929248,
CoM player0 and HumanAI false/false. Continuation timeline5 preserved history
and invalidated old executable handles. Seven model requests have started,
six completed, none failed. The actual completed gameplay responses now retain
finish reasons and usage (67-1318 completion tokens in this snapshot). Leader
and diplomacy used discovery/load tools; the leader returned its own directive.
Its strategic or technology claims are model output, not Supervisor-validated
facts or effects. First-day planning remains unfinished, with no new native
Post, confirmed Step or Harness intent beyond the historical deterministic one.

This snapshot has 11.67GiB MemAvailable, zero memory PSI averages, approximately
6.46GiB game PSS and 8.31GiB aggregate model PSS. All six owned processes have
zero VmSwap; host swap is nearly full. The startup memory/PSI series is preserved
in `await06.json`, including changes rather than a claim of long-term stability.
Source06 is continuing under the ACTIVE 15-minute supervisor heartbeat. The
budget fix has real transport evidence, but full planning, execution and game
completion still require subsequent evidence.

### First Settled Decision Day and Confirmed Step (2026-10-29 UTC)

Source06 completed its first decision day at 01:35:24Z and confirmed one
`step(1)` at 01:35:28Z: 2200.01.01 -> 2200.01.02, days792000 -> 792001.
The existing controller, not the Supervisor, performed this ordered Step after
the decision result contained no errors, submissions or pending native request.
Both recorded clock boundaries are paused. The original Step journal records
`step_retries_allowed=false`, `step_replayed=false`, and no confirmation recovery.
The first decision phase took 569.64 seconds and used 20 model calls. This is
settled planning and game advancement, not evidence of a model-directed Post.

The checkpoint is
`ROOT/work/sg-06/saves/confirmed-day-0-32063603/autosave_2200.01.02.sav`, SHA256
`31e713f162841bda0ad1c004261020751649a11847612e0c14edb2939cce8759`.
Read-only audit `supervisor-first-step-audit-20261029T013925Z.json` independently
read the save bytes, both Step journal records, completed-day evidence and
current-world request ledger. Its SHA256 is
`9c436ee02a6414540e22c18f17634520ac800a3ded7b3ea9da005c796d358734`;
local copy: `first-step-audit06-full01.json`. It made no native calls.

The real planning workload exercised the output guard: one response reached
4096 completion tokens with `finish_reason=length` and was not dispatched.
Existing feedback then led the model to search/load actual tools and return a
complete empty task list. Earlier invented action names were also rejected
before submission. These are bounded corrections of unsubmitted model output,
not replayed game operations or Supervisor-selected strategy. At the 01:39:25Z
audit, all 29 completed responses had recorded usage within the 4096-token
ceiling. The three recorded feedback inputs include plan-schema and truncation
corrections; they are not three game retries.

Day00000001 began at 01:35:32Z. In the 01:36:55Z monitor, the economy role was
using the economy and research capability/instance queries. No new
model-directed Native Post or verified effect is established by these queries.
The current-world request audit is empty; the only verified Harness intent is
still the preserved deterministic source01 research action, not model-driven
evidence. Game completion remains false.

`health27-heartbeat0134.json` and `monitor06-heartbeat0134.json` preserve the
matching source06 identities and resource samples. The latter records 24
started/24 completed/0 failed model calls, no needs-supervisor hold, 13.01GiB
MemAvailable, zero memory PSI averages, approximately 6.47GiB game PSS and
6.94GiB aggregate model PSS. All owned processes have zero VmSwap; host swap
remains nearly full. These are bounded observations, not a leak exclusion or
long-term performance result. No process was stopped, restarted or reconfigured
during this heartbeat. The authorized campaign and 15-minute supervision
continue.

### Coordinator Contract Hold and Source07 (2026-10-29 UTC)

A later live check at 05:22Z supersedes the earlier in-progress snapshot above.
Source06 had held safely at 01:43:59Z on its second decision day, 2200.01.02:
`coordinator: ValueError: Action 'research' is not a discovered write tool in
the economy department scope`. All 44 model calls completed at the transport
layer; none failed there. No new intent or model-directed Post was accepted, and
no second Step occurred. This was a rejected planning result, not a native crash,
HTTP timeout or observed memory exhaustion. At 05:23:04Z memory PSI averages were
zero, with approximately 12.2GiB MemAvailable.

The archived coordinator conversation shows two structural corrections before
the final unknown action name reached validation. A research capability query
had returned the real `start_research` contract; the model nevertheless retained
the invented `research` operation. Therefore the failure is not explained solely
by missing data. Two engineering interface defects made recovery harder:
`search_tools` concealed writable contracts, and the capability query exposed
semantic game parameters without the Harness's distinct offer-handle argument
contract. Sequential shape errors also exhausted the bounded correction budget
before action-name feedback. Original responses, including unsupported model
claims about research completion, remain unmodified and are not game facts.

Source07 makes six focused Harness/source-test changes. Search now describes
role-scoped writable contracts as `structured_plan_only`, including exact action
names and argument schemas. They cannot be loaded or called as model functions;
the existing read-only resolver and query boundary still reject writes. Native
capability inspection preserves original semantic metadata and additionally
returns the same offer-handle plan schema as the catalog. Planner validation
reports task-shape and invalid-action errors together, with the exact permitted
action names, and checks the task graph before accepting the plan. Expert
formatting guidance distinguishes strategic objectives from executable action
identifiers. No strategy, goal, target, selected offer, permission gate or
execution result is supplied by the Supervisor. Bounded correction limits,
4096-token ceiling, HTTP deadline, model configuration and role profiles are
unchanged. These repairs improve contract exposure; they do not prove the model
will produce a valid plan or execute successfully.

Local regression: 760 tests and 238 subtests passed in 26.30 seconds. Frozen
Linux regression: 760 tests passed in 44.92 seconds. Ruff passed for all six
changed files. Two initial local collection failures (missing importlib mode,
then missing tools-directory PYTHONPATH) are retained in separate XML artifacts;
the successful run used the existing importlib/PYTHONPATH invocation. Linux
tests reused source06's isolated test-only dependency path; no production or
inference dependency was modified.

Normal STOP at 05:27:14Z saved and exited by 05:27:16Z. `health29-source06-stopped.json`
confirms both owned source06 identities exited. The actual stopped save is
`ROOT/work/sg-06/saves/supervisor-stop-f88349ba/autosave_2200.01.02.sav`, SHA256
`31e713f162841bda0ad1c004261020751649a11847612e0c14edb2939cce8759`.
The exact current-world pending audit is empty; all 44 model requests are paired.
The legacy verified deterministic intent and 42 unrelated old-world unknown
requests are preserved, not replayed or counted as new gameplay.

Source07 launched at 05:35:47Z, controller1293231/start155391533, from this exact
day-two save and source06 platform history. Source:
`/tmp/ogas-supervised-20261028-07/source`; run: `ROOT/work/sg-07`; evidence:
`ROOT/evidence/supervised-20261028-07`. Its 955-file manifest SHA256 is
`6a6e366aa67d7d36daeef3fffc01564dc42c8db5825464e2d42ae59d4cd6d2e2`;
six-file patch SHA256 is
`9a9af8498e2a458a334d11548ce311e91e1316babda3a948c989dbabcd5e1836`.
Native Runtime289, Probe88, SDK and the four inference processes are unchanged.
Startup rechecked available memory, all four model endpoints and absence of
another controller/game before creating a fresh parent-owned engine. No loaded
module was replaced. Subsequent ready/model/receipt records, not this launch,
must establish the resumed execution progress.

### Read-Only Query Interface Repair and Source08 (2026-10-29 UTC)

Source07's real model conversations confirmed that plan-only contracts reached
the model. Read-only witness
`ROOT/evidence/supervised-20261028-07/plan-contract-witness-20261029T054717Z.json`
(SHA256 `d1b2d9f75a36649a7d8eed67f746a07e1fcdffaa0a3bc5c0cf7cd9f223ad83dc`)
records 14 matching messages and 39 described action entries. These are message
counts, not distinct playable Command types or successful submissions.

The conversation exposed another concrete interface defect: generated Python
used normal keyword arguments such as `action_type=...`, but the Monty wrapper
accepted only one argument dictionary. A mixed `load_tools` request containing
a plan-only write contract also rejected all requested read tools. Subsequent
queries therefore failed before reaching the provider. Source07 eventually
held at 05:55:32Z with `supreme: tool round limit exceeded` and coordinator
repeated output truncation. All 23 model requests completed at the transport
layer; there were no submissions, new verified effects or confirmed Steps.
The truncation failure is preserved and is not claimed solved by the query fix.
Unsupported model assertions and invented offer handles remain untrusted,
unsubmitted output, not game facts or Supervisor-selected actions.

Source08 changes only `src/iag/harness/tools.py` and its tests relative to the
frozen source07. The existing Monty callback now accepts keyword arguments or
the original dictionary form, rejects duplicate fields, and routes both through
the unchanged loaded/read-only/role/budget/JSON checks. Mixed loads return write
contracts in separate `plan_actions` metadata while loading only read tools.
No write callable is added to the function schema or sandbox. Real Monty tests
exercise both calling conventions, duplicate rejection and denied writes.
Local regression passed 761 tests plus 238 subtests in 28.10 seconds; frozen
Linux regression passed 761 tests in 47.50 seconds. Ruff passed for both files.
These tests do not establish successful model-directed gameplay.

Normal STOP was requested at 05:55:34Z and the controller recorded completion
at 05:55:39Z. The first staging attempt correctly refused to continue while an
old process identity still existed; `stage08-query-interface.json` preserves
that assertion failure. A later independent health read confirms both source07
processes exited, before successful staging. No gate was relaxed and no process
was force-killed. All 23 model requests are paired, current-world native pending
is empty, and the one legacy deterministic verified intent plus 42 unrelated
old-world unknown requests are preserved without replay.

Source08 launched at 06:04:14Z, controller1319860/start155562248. It resumes
`ROOT/work/sg-07/saves/supervisor-stop-ae08fc97/autosave_2200.01.02.sav`, SHA256
`aaa7c316f77f6b39ac0700b53655abb2d52330437e0dd23fa687518a1a1fcbf5`, with source07's
platform history. Source is `/tmp/ogas-supervised-20261028-08/source`; run and
evidence are `ROOT/work/sg-08` and `ROOT/evidence/supervised-20261028-08`.
Its 955-file manifest SHA256 is
`22cd46e3fd52cfd7ab3852dfbb9f06b049501a3336b5645eb8c2ed3def07a2b2`;
two-file patch SHA256 is
`4cf8238ffe9bc471c56ad371cdfcd6fdcfa4ad1b02ef70c97271a044219da599`.
The frozen source/config/launch/regression and patch are archived in source08's
`source-checkpoint`, including deployed-source archive SHA256
`e71c562150b2bb811eacc141f284ab3b8046c3b34a9c54ea7fd0a16757161bc5`.
Runtime289/Probe88, SDK, prompts, all four inference servers and their settings,
HTTP deadline, response ceiling and bounded correction policy remain unchanged.
Startup revalidated process absence, memory reserve and all four endpoints.
Launch alone does not establish ready binding, successful queries or gameplay;
follow subsequent live records.

At 06:10:56Z source08 is actually bound: game1319920/start155562820,
world102628137546400/Runtime131425071282528, CoM0, HumanAI false/false,
continuation timeline7, date2200.01.02. Six model calls had started, five had
completed and none had failed; the leader returned a complete directive and
the next role was running. No current source08 decision day had completed;
no new model-directed Post or Step is established. Only the old deterministic
verified intent remains in the observed Harness ledger.

`query-interface-witness-20261029T061103Z.json`, SHA256
`2713ebbb2df1850780916b0a3bf049e07d8f0511f9c8bde1b93648ffce1b8128`, confirms the
actual model's mixed load succeeded: five read tools loaded while the write
contract remained metadata. A subsequent attempt to query a diplomacy action
through the economy application was correctly rejected by assignment/risk/
authority checks. This is not permission to bypass those checks. Successful
keyword-form Monty use has regression evidence but is not yet witnessed in
this source08 snapshot. The leader's unsupported explanations of game/tool
availability remain model assertions, not verified runtime rules.

`health33-source08-first.json` and `monitor11-source08-first.json` retain the
full identity and resource sample: approximately 12.00GiB MemAvailable,
6.50GiB game PSS, 7.88GiB aggregate model PSS, all owned processes VmSwap0,
memory PSI averages0, and 39.96GiB disk available. Startup sampling briefly
observed PSI avg10=0.05, so this is not a historical zero-pressure claim.
The supervised campaign and 15-minute heartbeat remain active. Subsequent
responses, journals and effects must determine actual gameplay progress.

### Source08 Continuous Steps and Actual Resolver Gaps (2026-10-29 UTC)

Read-only `supervisor-progress-audit-20261029T063223Z.json` (SHA256
`37af326b89cb67725c9fbfed13dbb985fd33d4bbbecc7bf6bb23c8b3ff014325`) independently
verified 25 contiguous source08 `step(1)` completions, 2200.01.02 -> 2200.01.27.
Each completed day has paused before/after boundaries, no reported planning
error or pending native request, and retained original Step journal entries.
The latest checkpoint at that audit is
`ROOT/work/sg-08/saves/confirmed-day-24-484b28f5/autosave_2200.01.27.sav`, SHA256
`310d88cffcc3ecab23ce59a69a75237d7d4f65435feb04f29617032c93bf8bed`, recomputed
from the save bytes. The audit reports no errors or budget-skipped inputs and
makes no native or inference calls. This is a bounded snapshot, not a terminal
game result. Local full copy: `progress08-full0628.json`.

The 06:29:42Z monitor records 34 completed model calls, zero transport failures
and no needs-supervisor hold. The coordinator returned a complete empty plan.
Subsequent daily passes without due roles make zero model calls under the
existing scheduling policy; daily controller evaluation and one-day Steps
continue. No model-directed Post, execution or new verified effect is present;
the only verified Harness intent remains the historical deterministic source01
research action. Current-world native request rows are empty. One later expert
response hit 4096 tokens, was blocked, and obtained a bounded complete correction.

The audit preserves actual model-issued queries and tool responses rather than
inferring availability from the model's explanation. It found these distinct
technical outcomes:

- `build_building`: `resolver_gap/native_preparation_gap`. Sixteen native
  candidates were rejected with explicit gameplay reasons, but the tuple domain
  also reports `domain_incomplete:native_tuple_enumerator`, no continuation, and
  `domain_complete=false`. These 16 rejections do not prove that no building is
  currently legal in the full game domain.
- `market_buy_resource`: `instantiation_gap:recipe_unresolved:`
  `field_source_unrecovered:trade_data.resource:definition_pointer`.
- `move_fleet` and `attack_fleet`: `resolver_gap/invocation_path_unavailable`.
- `inspect_fleet`, `inspect_fleet_template`, and a diplomacy action queried
  through the economy service were outside the Application action authority;
  those rejections are not grounds to relax the authority check.

The model's statements that there are no useful actions or that Galaxy Meeting
activation is a game prerequisite are not established by these responses. The
Supervisor neither supplied that strategy nor replaced it with a preferred
action. Resolver gaps are engineering work, distinct from native rule failures;
they remain open and must be investigated through the existing parameter and
execution services, without fake candidates or manual gameplay substitutions.
This heartbeat changed no running code, native library, model configuration or
game control. The authorized campaign continues from its real progressing state.

`health35-heartbeat0628.json` and `monitor13-heartbeat0628.json` retain the
matching process identities, 11.95GiB MemAvailable, memory PSI averages0 and
approximately 39.92GiB free disk. Host swap remains nearly full; that alone is
not a diagnosis of active OOM. Previous source08 process samples and this audit
remain available for subsequent PSS/RSS and swap-delta comparison.

### Operator Hold and Parameter Repairs (2026-10-30 UTC)

This section supersedes the earlier active-campaign instructions. Source08 was
normally stopped at 2026-10-29T06:38:41Z for parameter repairs. Its exact retained
campaign save is `ROOT/work/sg-08/saves/supervisor-stop-0619c0bb/autosave_2200.03.02.sav`,
SHA256 `8eba2f37764405aff43435ad3c703b6ad4e43099a75fad521eccbd0f45f40143`.
The stopped audit confirms 60 contiguous source08 Steps, 34 paired model calls,
no current-world pending native request, and no model-directed Post. Including
source06, the campaign has 61 confirmed one-day Steps. The legacy deterministic
research intent is not model-driven evidence.

The operator subsequently explicitly instructed the Supervisor to stop all four
owned Qwopus backends, finish engineering repairs, and wait. Their exact PID,
start-time and full command-line identities were checked against the inference
deployment before sending SIGTERM. All four exited; two briefly remained as
non-running zombie records. Ports 12401-12404 were released. GPU usage immediately
afterward was 33 MiB and 301 MiB. No unrelated service was stopped and no inference
configuration was changed. Original deployment and server logs remain intact.
Evidence: `ROOT/inference/qwopus-direct-20261028-01/operator-stop-20261030T002417Z.json`
and local `supervised-20261028-01/operator-stop-models01.json`. Both supervisor
and old Phase II automations are PAUSED. Do not restart inference or resume the
official campaign without a new explicit operator instruction.

Repairs are being validated on isolated copies of the exact stopped save, with
independent parents, worlds, ledgers, output directories and STOP saves. The
engineering scripts cannot call an LLM and do not advance the date. Any selected
fixture transaction is engineering evidence only, never autonomous campaign play.

- Building enumeration now pages the complete definition/colony index using the
  native slot selector instead of stopping at the first 16 entries. An isolated
  scan visited all 498 positions; this alone does not establish a legal building
  or a successful Post. Native rule failures and missing placement remain visible.
- Simple definition-backed recipes use exact SDK Writer/database evidence and
  current native definition keys, not pointers or IDs copied from an old save.
  Actual market buy/sell queries now return native-positive semantic offers.
- Movement enumerates current controlled fleets and their current origin's
  typed hyperlane targets. The exact native selector computes the inline target
  coordinate. Actor controller, full generation refs, point, current IsValid and
  all ordinary authorization/lifecycle checks remain required.
- Native tuple projection preserves signed integers and actual booleans. The
  prior string projection rejected valid movement tuples; its failed artifacts
  remain in preflight02.
- Production queries can use an explicitly advertised native enumerator before
  a historical positive contract exists. Only current native-positive rows are
  registered in the existing Store. An unsupported old Runtime remains unavailable.
- The native-domain submission gate now consumes the same exact-build,
  signature-qualified producer list as discovery, rather than a stale second
  three-command list. It does not enable all SDK commands or bypass IsValid.
- Known recovered scalar values can be paged without claiming the domain is
  exhaustive. Fresh state, recipe, values and definition keys must still match
  the continuation fingerprint; incomplete object authority remains ineligible.
  The current invocation gets new witnesses and new native validation.

Preflight01 was read-only and proved the market sources and building pagination.
Preflight02 stopped on a diagnostic caller-argument mistake and exposed the
scalar tuple bug. Preflight03 returned legal movement offers but correctly
rejected submission before Post at the stale native family gate; it also exposed
the missing market continuation path. Its before/after fleet saves are unchanged
and are not movement-effect evidence. All failures and corrected versions remain.

Runtime09e is an immutable new build, not a hot replacement. Native manifest:
`BASE/sources-supervised09e-parameters.json`, SHA256
`c75ff82c93933036f453b03df2297ae863a9af74c8ea866f2844e4e97d78e399`.
Library SHA256 `8cd8e99054cdeb8931579fbea555f8e74c2ffb5e7281c5d6d445c70fc1552399`.
It retains protocol revision46/codec2; Probe88, ELF and SDK are unchanged.
Both Linux and Windows builds passed all seven CTests. Explicit Python/C++ wire
tests passed two tests and eleven subtests using the new Windows fixture.
The expanded Python regression passed 1555 tests and 1127 subtests, with nine
skipped external/default fixtures; skipped checks are not passes. These are not
autonomous gameplay proof. Full-style Ruff still reports existing style issues
in these large modules; the scoped F/E9 correctness check and diff check passed.

At the time this checkpoint was written, the final isolated production-route
verification was still in progress. Follow later preflight results, not this
paragraph, for actual Post/Execute/effect claims. `attack_fleet` has no newly
qualified hostile-target source in this repair and must not inherit movement
eligibility. Do not relabel unknown hostile targets as owned/controlled fleets.

### Repair Verification Complete; Operator Hold (2026-10-30 09:30 UTC)

The priority building, market and controlled-fleet movement discovery/submission
repairs now have real isolated-engine evidence. No model was restarted and the
official campaign was not resumed. Final audit:
`ROOT/evidence/parameter-repairs-final-audit-20261030T093003Z.json`, SHA256
`d73b253d4f544118f21be7d2ac59022353fc45593b427e8153e7c18bf00bb164`.

The strongest combined fixture is `ROOT/evidence/parameters09f-resource02`,
with run directory `ROOT/work/p09f2`. It reused the stopped campaign save in a
separate world, with no LLM calls and no Step. Five real Posts covered four
Command types: movement, one food sale, two mineral purchases, and a building.
Every submission had current native validity, Session acceptance and Execute
correlation with a complete capture window. Reusing each exact offer returned
its original durable receipt rather than issuing another Post. There are no
current-context pending requests; 42 unrelated historical unknowns remain intact.

- Market buy/sell received automatic `effect_verified` receipts. The current
  native currency is `trade`, not a hard-coded energy assumption. Initial
  purchases exhausted the fixture's trade balance; the additional isolated
  resource fixture used a legal sale through the same public Broker.
- Building enumeration found `building_precinct_house` at native index 41,
  beyond the former prefix. The Broker created item 37 in queue 0 for Colony 0,
  Zone 0, with the matching building key and 400 minerals recorded. Before/after
  native saves established the new queued item and automatic effect verification.
  This is order creation, not completion of its 360-day construction.
- Movement was discovered directly by `NativePlayService.available_instances`,
  without a research-only bootstrap or historical movement contract. Fleet 1
  received a `move_to_system_point_order` to system 222 at the exact native-selected
  coordinates. Independent save analysis confirms the order and coordinate fields.
  Its production receipt remains `dispatched` / `execution_observed`: no generic
  automatic movement postcondition was added and no historical receipt was upgraded.
  Arrival and hostile-fleet attack are not claimed.

All successful fixture engines and their Python parents exited after their own
STOP saves. The official save SHA remains
`8eba2f37764405aff43435ad3c703b6ad4e43099a75fad521eccbd0f45f40143` at
2200.03.02. The four inference identities are absent and ports 12401-12404 are
closed. Both automations remain PAUSED. Final available memory was about 16.2 GiB
and free evidence disk about 18.5 GiB; no historical data was deleted.

Final engineering source09g is staged only at
`/tmp/ogas-supervised-parameters-20261030-08/source`; this is NOT a new campaign
launch. Its 956-file manifest SHA is
`148637ce074227d3f9cb9c37448bb048418683c77d73e872581852e276df87a0`.
The last change relative to the real source09f fixture injects effect callbacks
at NativeDomainProvider construction, so building save evidence is no longer
mislabeled `runtime_status`. It changes no predicate, Post, parameter or effect
decision. The prior mislabeled receipt is retained unchanged. This composition
correction passed focused and full regression; it was not hot-loaded into the
fixture or represented as an additional real Post.

Final local regression: 1557 passed, 1127 subtests passed, 9 skipped. Server
source09g: 794 passed. Native09e remains unchanged with seven Linux and seven
Windows CTests passed, plus two explicit wire tests / eleven subtests. Source,
native library, build inputs and server tests are preserved on the data disk at
`ROOT/evidence/parameters09g-source-checkpoint-20261030T092708Z`.
The local evidence summary is `supervised-20261028-01/PARAMETER_REPAIRS_20261030.md`.

Preflight06's long run path failed before game startup at the Unix-socket length
guard. Its interrupted helper left no normal STOP receipt; no game session,
ready record or transaction existed. The failed stop-read diagnostic is retained.
Preflight07 used the shorter independent run path and completed normally. The
first final-audit helper also used the wrong ready-context key (`process_id`
instead of `pid`); its original and corrected audit are both retained. Neither
diagnostic failure was a native command failure.

WAIT FOR THE OPERATOR. Do not restart inference or launch/resume the official
campaign without a new explicit instruction. On a later authorized continuation,
use the official stopped campaign save and retained platform history, not any
engineering fixture's transaction-modified save. Rediscover new-world handles.

### Authorized Repair Deployment and Resume (2026-10-30 07:08 PDT / 14:08 UTC)

The operator explicitly authorized restarting all four Qwopus backends and
resuming official Supervised Gameplay with the repaired tools. This supersedes
the preceding operator hold. The 15-minute supervisor heartbeat is ACTIVE;
the old Phase II automation remains PAUSED. Models alone choose strategy and
targets. No engineering fixture transaction is imported into the campaign.

All four direct backends restarted with their original arguments, GPU UUIDs,
model/binary hashes and settings. New immutable inference deployment:
`ROOT/inference/qwopus-direct-20261030-01/deployment.json`. The 20261028 deployment
and logs remain historical. All four new endpoints passed health, alias,
120064-aligned unified context and four-slot checks. No LM Studio fallback,
model reconfiguration or unrelated process changes occurred. Initial model-load
memory pressure was recorded, not represented as historically zero pressure.

Official source09 launched at 14:08:03Z, controller3629188/start167105066,
source `/tmp/ogas-supervised-20261028-09/source`, run `ROOT/work/sg-09`,
evidence `ROOT/evidence/supervised-20261028-09`. Its 956-file manifest is identical
to tested repair source09g, SHA256
`148637ce074227d3f9cb9c37448bb048418683c77d73e872581852e276df87a0`.
It uses Runtime09e revision46/codec2, SHA256
`8cd8e99054cdeb8931579fbea555f8e74c2ffb5e7281c5d6d445c70fc1552399`,
with unchanged Probe88/ELF/SDK. This is a fresh parent-owned game, not hot loading.
The previous 794-test server regression is reused from the hash-identical source;
no new regression run or new native build is claimed for deployment alone.

The resume input is exactly source08's official stopped 2200.03.02 save, SHA256
`8eba2f37764405aff43435ad3c703b6ad4e43099a75fad521eccbd0f45f40143`,
with source08's platform state and capability ledger. Preflight found 34 paired
model calls, all 60 source08 Step journals paired, no current-world native pending
or uncertain Harness intent, and retained all 42 historical old-world unknowns.
The last read-only day pass was deliberately stopped before its next Step; it is
not a missing Step confirmation. The first staging diagnostic incorrectly assumed
every evaluated day must have a completed Step. Its failed record and original
script are retained; the corrected audit verifies actual Step journals separately
and confirms the final paused, empty-submission read phase. No gate was weakened.

Startup checked three memory samples above 12 GiB and disk above 12 GiB, plus
exact model PID/start/argv and endpoint health. Runtime guards remain 4 GiB RAM
and 12 GiB evidence disk. Follow actual ready, model calls, receipts, Step journals
and newer monitor records: launch alone is not completed planning or new gameplay
success. Old handles are invalidated while strategic memory and receipts persist.
Building, market and movement are discoverable through the existing production
tools; the Supervisor does not select an offer or issue a strategic command.
Hostile-fleet attack and automatic movement effect promotion remain outside the
verified repair scope. Continue collecting raw model/native/effect evidence.

At 14:16:52Z the new game was actually ready at 2200.03.02: game3629791 /
start167109030, world102793296608016, Runtime instance125845733882240, CoM country0,
HumanAI false/false, continuation timeline8. The mapped library hashes match
Runtime09e and Probe88 exactly. The production assignment exposes build_building,
market_buy_resource, market_sell_resource and move_fleet; assignment alone does
not establish currently legal parameters or a Post. The first model call had
started, with no failed response, no current pending request and no new Step/Post
yet. All 42 old-world unknowns remain. Available RAM was approximately 14.99 GiB,
free evidence disk 17.93 GiB. Memory PSI had a small loading transient, retained
in the raw sample. Logs establish normal cold loading (main menu at 370.7 seconds),
not a native hang. Monitor records use the new inference deployment identities.

### Source10 Departmental Re-evaluation Repair (2026-10-30 PDT)

Source09's first leader response completed in 32.91 seconds. It independently
chose no immediate action. Its Galaxy Meeting explanation remains a model
assertion, not an established game prerequisite. However, actual scheduling
showed an engineering defect: the runtime_rebound event refreshed the leader
only, while departments retained their old multi-year no-action cadence from
the pre-repair runtime. This prevented timely reconsideration of repaired tools.

The Supervisor requested normal STOP, completed at 14:21:12Z. Source09 preserved
21 confirmed one-day Steps, reaching 2200.03.23; there was one completed model
call, no model-directed Post and no current-world pending request. The new exact
official save is `ROOT/work/sg-09/saves/supervisor-stop-a68ae3ef/autosave_2200.03.23.sav`,
SHA256 `fe35675e9a25e99317a2b5ec4bd9c7e98c3cd0e3fe4c3da40f370d25a8f9363b`.
Both prior identities exited before staging source10. Do not return to 2200.03.02
or count any fixture transaction as official progress. Campaign confirmed Steps
before source10 total 82; model-directed Posts remain zero at this boundary.

The shared AgentHarness now marks economy, military and diplomacy planning due
once when a newly recorded runtime_rebound event arrives. The existing scheduler
still runs departments normally; no strategy, action, target, model prompt or
long-term interval is changed. Duplicate events do not reset cadence again.
Leader memory, durable receipts and intent history are not rewritten or replayed.
Tests cover all three departments, ordinary subsequent scheduling, duplicate
events and unrelated-event non-invalidation. Only runtime.py and its scheduler
test differ from source09. Local regression passed 796 tests / 253 subtests;
Linux frozen-source regression passed 796 tests. F/E9 lint passed. Initial local
test invocations lacked importlib mode and then the tools PYTHONPATH; both failed
collection XMLs remain alongside the successful run, not hidden or counted passed.
The first staging helper mistyped the pinned save SHA by one character and
correctly refused before staging. Original script/result are retained; corrected
hash verification passed against the actual stopped-save record and bytes.

Source10 is staged at `/tmp/ogas-supervised-20261028-10/source`, with 956-file
manifest SHA256 `d33e36cc088305628b3a85f3a11b6a62b5ea31b3baa33a064bb2e76da5a44397`.
It retains Runtime09e, Probe88, all four running inference instances, original
model settings, current save, ledger and platform history. No new native build
or hot replacement occurred. Follow source10 launch/ready and model records for
activation evidence; staging and regression alone are not live behavior proof.

Source10 launched at 14:27:46Z and reached actual ready at 14:36:05Z on
2200.03.23. Controller3658445/start167223412 owns game3658993/start167225310,
port56027, world108841890475376, Runtime instance130496208193920. CoM country0
has HumanAI false/false; continuation timeline9 preserves strategic history.
Both native mappings match the pinned Runtime09e/Probe88 hashes. The cold load
took 371.7 seconds to the main menu and is not classified as a native hang.

The independent read-only `resume10-cadence-witness01.json` records audit134 at
14:36:10Z: economy, military and diplomacy moved from their former 2201 dates
to 2200.03.23 exactly once, without replaying intents. Leader review completed;
actual diplomacy tool discovery then began through the existing scheduler.
This proves live activation of the scheduling repair, not that all departments
have completed planning or issued an action. At 14:40:47Z there were 15 started,
13 completed and zero failed model calls; all four aliases had responded.
The first source10 day was still in planning, with no new Post, no completed
Step and no current-world pending request. The sole verified Harness intent is
still the historical source01 deterministic research action. All 42 old-world
unknown requests remain intact. Model assertions about Galaxy Meeting or the
benefits of Administrative AI are not established native prerequisites.

At that sample available RAM was 11.98 GiB, game PSS 6.49 GiB, aggregate model
PSS 5.91 GiB, and evidence disk free space 17.21 GiB. All six owned processes
had VmSwap0 and memory PSI averages were zero at this sample; earlier transients
and host swap history remain recorded. Runtime guards remain active. The
15-minute supervisor heartbeat follows source10 and newer actual launches.
Source09 and source10 each have independent `source-checkpoint` archives under
their evidence directories, including tested source, manifests, configuration,
launch records and regression results. Operational diagnostics and failed
attempts are retained separately; no campaign history is overwritten.

### Source11 Action Schema and Unsubmitted Syntax Repair (2026-10-30 PDT)

The 15:01:12Z independent heartbeat found source10 safely held at 2200.03.24
since 14:51:47Z. It completed one additional journaled day, bringing campaign
progress to 83 confirmed one-day Steps. All 46 model calls were paired; no
model-directed Post or current-world pending request occurred. The economy
department and one HIMA expert repeatedly supplied invented action names
(`production_monitoring`, `research_status`, empty text, `monitor`,
`inspect_capabilities`, `query`) to the native instance query. The original
assignment/risk/authority gate rejected every such query before native work.
The expert exhausted its eight tool rounds. Another expert returned malformed
JSON with `finish_reason=stop`; its raw response remains intact. These are
distinct faults, not native rejection of any real building, trade or movement.

Source review confirmed the Application toolbox already generated action enums,
but NativeHarnessAdapter.catalog reused the unbound static INSTANCES schema and
dropped those enums. Source11 shares native_instance_schema between both entry
points, generated only from the current authority-filtered capabilities. An empty
assignment exposes capability/receipt queries but no impossible empty-enum
instance query. NativePlay's original gate now explains exact current assigned
action names and the capability query instead of an uninformative rejection.
It still rejects unknown/revoked names before constructing a native operator.
Assignment is explicitly not current native legality. No action is selected,
defaulted, added to grants or submitted by this repair.

The existing RoleModelInvoker correction budget now also covers syntactically
invalid final JSON from experts without a final-plan validator. It requests the
original response schema and preserves the model's intended assessment; it does
not apply the coordinator's tasks=[] schema to an expert response. The same
maximum two corrections are shared with truncation/plan correction, within the
existing round limit. No invalid response reaches execution. No model settings,
strategic prompts, Builder, Native Runtime, Probe or authorization were changed.

Normal STOP completed at 15:03:10Z. Both source10 identities exited before new
staging. Exact official save:
`ROOT/work/sg-10/saves/supervisor-stop-bb0811e4/autosave_2200.03.24.sav`, SHA256
`205567a8fb8dac83a9bea51a4406c04604a6c4457249ee6769da22fbfe3211b3`.
Source11 preserves its platform history, the single legacy deterministic intent,
all 42 old-world unknowns, all failed responses and the held-day result. The
Supervisor selected no gameplay action and replayed no unknown request or Step.

The seven-file Python/test delta passed 46 focused tests / 12 subtests, then
801 local regression tests / 260 subtests and 801 Linux frozen-source tests.
F/E9 lint and scoped diff checks passed. The initial focused run had two test
fixture errors (Mock.tool_names and dataclasses.replace on a Pydantic authority);
its XML is retained separately, and corrected fixtures passed. Tests cover the
actual Harness load_tools wire enum, Application parity, catalog refresh,
empty grants, current-only rejection feedback, zero native calls on bad names,
and bounded expert syntax correction. These are not live-game success evidence.

Source11 launched at 15:10:05Z, controller3729052/start167477279,
source `/tmp/ogas-supervised-20261028-11/source`, run `ROOT/work/sg-11`,
evidence `ROOT/evidence/supervised-20261028-11`. Its 956-file manifest SHA256 is
`467dc66f85ec87b3a7e1534e0101474eeb216f924938bf1f6ea0540c18fe0bf0`;
patch archive SHA256 `1caae1899e45dd1f079bee4fb17e035190af895b9953dcf11ed567333130a6af`.
Runtime09e/Probe88 and all four inference instances/settings remain unchanged.
Fresh startup checks passed actual memory reserve, disk, model health, aliases,
process start identities and argv. Follow actual source11 ready/model records;
launch alone does not prove schema consumption, planning completion or execution.

At 15:18:27Z source11 actually reached ready on 2200.03.24. The 15:18:34Z audit
verified game3729587/start167479108, port57733, world95790315864640 and Runtime
instance140223121049984. CoM0/HumanAI falsefalse, continuation timeline10 and
all three mapped library hashes match the expected new session. The first
leader call started; no completed source11 day, Post, Step, failure or current
pending request was present. Forty-two historical unknowns remain. Available
RAM was 10.47 GiB, game PSS 6.49 GiB, aggregate model PSS 7.37 GiB, and free
evidence disk 16.57 GiB. Memory PSI averages were zero in this sample. Model1
had 1392 KiB VmSwap; other owned processes had zero, so this is not a blanket
zero-swap or leak-exclusion claim. Observe subsequent real tool schema/correction
consumption before asserting the model behavior has been resolved.

At 15:38:21Z source11 had 35 paired successful responses, 17 completed days and
no failures/current-world pending request. Latest started day: 2200.04.11.
`resume11-schema-witness02.json` now proves actual economy model wire enums for
building/buy/sell and military wire enums including movement. All three ordinary
department reviews completed. Models loaded schemas but chose empty plans;
there was still no model-driven Post, and no witnessed current-instance query.
Do not translate model claims of an optimal equilibrium or Galaxy Meeting
requirements into game rules. The Supervisor did not override those choices.
The coordinator's single truncated response was corrected within the existing
budget; the expert syntax-repair branch has not yet been triggered live.
The detailed independent note is `resume11-live-schema-20261030T153821Z.md`.
RAM available was 10.09 GiB, game PSS 6.49 GiB, models PSS 7.63 GiB, disk free
16.49 GiB; sampled PSI averages0 and model1 VmSwap1388KiB. Keep the campaign
running under existing guards and continue observing actual decisions/evidence.

### Source12 Operator-Authorized Monthly Pacing (2026-10-30 UTC)

The operator explicitly changed routine gameplay/decision granularity to one or
two game months. This supersedes the previous campaign-only step(1) requirement,
not the prohibition on replaying an unknown Post or Step. Inspection found the
old controller ticked daily but ordinary department model reviews were annual,
with four-year leader reviews. Source12 configures monthly diplomacy/economy/
military reviews and bimonthly leader reviews through the existing Harness
configuration. All three due departments may review the same frozen observation
before dispatch, rather than drifting one department per game month. Existing
default cadences outside this campaign remain unchanged. Models still select
their own strategies, plans, targets and no-action decisions.

The controller requests at most 30 game days between routine observations. The
existing persistent review dates, planned task dates and reconciliation work
bound the next advance; due/overdue work or accepted/unresolved plan state
reduces that bound to one day. Existing unknown native outcomes, suspension or
planning errors still prohibit advancing altogether. The native Step journal
continues to require the exact requested date delta and a paused clock, never
retrying an uncertain Step. Each cycle records pacing.json, requested days and
actual confirmation. The historical days/ directory now means decision cycles;
count confirmed game days from Step deltas, not directory counts. This is not
an event hook: previously unknown events inside a native monthly Step become
visible at the next observation; already scheduled tasks are not crossed.

Source11 stopped normally at 15:48:16Z. Its 35 model calls and 74 one-day Steps
were paired, with zero current-world native pending and no model-directed Post.
Campaign confirmed progress through source11 is 157 game days. Exact saved
continuation: ROOT/work/sg-11/saves/supervisor-stop-c8dd3542/
autosave_2200.06.08.sav, SHA256
092ae8cff3247ac767f8e67d52133a7f968c17405f8df3b52c5c9ecab90d628d.
The single deterministic source01 intent and 42 unrelated old-world unknowns
remain intact. No initial fixture reset or unknown operation replay occurred.

Seven Python/test files changed, with no native/SDK, model/GPU or strategic
prompt change. Source11-to-source12 diff is archived and contains only this
pacing/configuration work. Local regression: 810 tests and 260 subtests passed;
Linux frozen-source regression: 810 tests passed. The first local full-suite
attempt omitted the suite's importlib mode and failed collection on an existing
relative import; its XML is retained. The corrected invocation, focused tests,
F/E9 lint and scoped diff check passed. Synthetic tests cover monthly and
bimonthly review boundaries, year rollover, all-department scheduling, scheduled
tasks before month end, reconciliation bounds, Platform config transport and
evaluation-before-Step ordering. These are not native gameplay proof.

Source12 launched at 15:56:49Z, controller3807621/start167757667, source
/tmp/ogas-supervised-20261028-12/source, run ROOT/work/sg-12, evidence
ROOT/evidence/supervised-20261028-12. Its 956-file manifest SHA256 is
f7abe9a4c210c5226fb424cb9227cfe35285bfaf51bb503d4fbf3616226ac611e;
patch archive SHA256 is
7dcc61649bf687f547a5c8c654ea77e6c26de2ede6be10e4ba58cf23ccf4b34f.
The existing Runtime09e/Probe88 and four direct Qwopus instances are unchanged.
Startup resources and model identities/health passed. Follow actual ready,
pacing and Step evidence; launch alone does not establish a completed review
or an actual monthly advance.

At 16:06:18Z source12 was actually ready (ready time16:04:43Z), game3808040/
start167759182/port38785, world96433291900320/Runtime135216097544576,
CoM0/HumanAI falsefalse at2200.06.08. Six model requests had started, three
completed without failure, and three experts were in flight. Independent
monthly-pacing-witness confirms the live profile's 1/1/1-month department and
2-month leader cadence. The completed real leader review set leader_next to
2200.08.08, replacing the historical four-year cadence. First cycle was still
planning, with no new Step/Post; do not yet claim native monthly advancement.
RAM available10.08GiB, disk15.51GiB; memory PSI avg10=0, avg60=0.03 and
avg300=0.01 reflect a small earlier transient rather than a blanket zero claim.
The 15-minute supervisor heartbeat now follows source12 and the operator's
new monthly authorization, preserving all original no-replay/resource guards.

At16:28:17Z the independent pacing witness confirmed the first native monthly
advance. Cycle0 evaluated supreme/diplomacy/economy/military on2200.06.08 with
28 Harness-reported model calls, no errors and no submissions. Evaluation took
1076.15 seconds; this is planning duration, not native Step latency. The models
chose empty plans. At16:22:44Z pacing selected30days, and the original Step
journal step-8fc47ae6b80d4679a1cdb8359ce70fb2 confirms the exact date delta to
2200.07.08, paused afterwards, no uncertainty and no replay. Checkpoint was
saved at16:22:50Z: ROOT/work/sg-12/saves/confirmed-day-0-f0718ae7/
autosave_2200.07.08.sav, SHA256
b5d715f1b9697fd2b730958e123b670d04b06cda570a7729fd99061abc089cb2.
Campaign confirmed progress is now187 game days, not158: source12 has one
30-day Step in addition to157 prior one-day Steps. No model-directed Post has
occurred; the single historical deterministic intent remains separate.

Cycle1 is already evaluating the July observation. Diplomacy has completed
its monthly review and scheduled2200.08.08; economy/military were still in
progress at the16:28 snapshot, with44 requests started/41 completed/0failed.
Current native pending is empty, with all42 historical unknowns retained.
All six actual process identities and mapped native hashes still match.
AvailableRAM9.24GiB, gamePSS6.52GiB, aggregate modelPSS8.28GiB, disk15.49GiB.
Memory PSIavg10=0/avg60=0.01/avg300=0; host swap-page deltas since16:13 were
65in/136out and no OOM kill increase. Model1VmSwap1636KiB/model4VmSwap456KiB,
other owned processes0. These are bounded samples, not leak exclusion.
Evidence: resume12-heartbeat02.json and resume12-pacing-witness05.json;
the independent English note is resume12-first-month-20261030T162817Z.md.

## Source12 Context Diagnosis, 2026-10-30 16:49 UTC

The operator requested direct inspection of the no-submission context. Full
model messages/tool results were frozen at16:39:47Z, then checked against the
actual August8 save and six deployed source hashes. The first two completed
monthly cycles produced no accepted write tasks. One draft of eight read-only
queries masquerading as actions was correctly rejected before submission and
corrected by the model to an empty plan. There was no legal write proposal
rejected by Broker in these cycles.

Confirmed defects: one unscoped compressed summary is overwritten by every
role and recirculated without provenance; models quote June values despite
July/August deltas being present; absent fleet settings.mobile becomes false
and definitive unavailable status; research raw progress/date have ambiguous
units and labels that the models misread as percentage/ETA. One sandbox call
only constructed literal dictionaries (tools_used=[]), yet the expert treated
it as verification. These are context/interface failures, not native success.
Do not treat model-generated equilibrium assertions as operator instructions
or game rules. No production fix or strategic intervention occurred in this
read-only investigation; source12 remains active. Preserve original history.

Evidence and exact call IDs: supervised-20261028-01/
noaction-context-findings-20261030T164950Z.md, noaction-context-audit01.json,
noaction-contexts-20261030T163947Z.tar.gz, noaction-save-witness01.json and
noaction-live-monitor01.json. At16:44:50Z source12 had78started/75completed/
0failed model calls, two completed cycles and August8 planning in progress;
current pending remained empty. Only the original deterministic intent exists.

## Source13 Context Repair and Safe Continuation, 2026-10-30 UTC

The operator authorized repairing the observed context defects and continuing
the same campaign. Source12 was stopped through the normal save/STOP boundary
at 17:01:44Z, after 97 paired model responses and two paired 30-day Steps.
Campaign progress through source12 is 217 confirmed game days. Both old process
identities were confirmed gone before source13 staging. Exact continuation:
ROOT/work/sg-12/saves/supervisor-stop-4e719787/autosave_2200.08.08.sav,
SHA256 9f42b399a41b236e4926d0da29cc5fb5d57f4e1b10487f1468393012a8a640a2.
No original fixture reset, old executable-handle migration or uncertain replay
occurred. All 42 unrelated old-world unknown requests remain preserved.

Late source12 evidence supersedes the earlier all-empty-plan snapshot: at
17:01:40Z the economy model proposed native_research_project_command using
the technology identifier tech_administrative_ai as an instance handle.
Intent 18398f32c11a420a980a7c075fe5036c was rejected_before_post with
"Invalid server-issued instance handle". This is a model-authored invalid
attempt, not a native Post, native rejection or uncertain execution. Its
original request/receipt and correction remain in platform history. The
single source01 verified deterministic intent is still not model-driven.
Official model-directed native Posts remain zero at the source13 launch.

Nine source/test files changed relative to frozen source12:

- ContextAssembler sends the complete current visible observation explicitly,
  with baseline metadata and historical deltas only for comparison. The full
  baseline remains unchanged in persistent storage. Empty error maps no longer
  appear as an error entry.
- Harness summaries are role-scoped, dated and bound to their source world,
  epoch and snapshot. New model summaries are labelled recommendations; the
  unscoped legacy string is retained in storage but no longer presented as
  authoritative context. Original and superseded summaries remain audited.
- Model leader objectives/guidance are separated from the Human Operator's
  directive, including through department, expert and coordinator contexts.
  No strategic target, action or role prompt was supplied by the Supervisor.
- Missing fleet mobility/combat flags are unknown, not false. Save-derived
  callability is explicitly not native IsValid; existing native instance
  queries remain the route to current legality. Legacy writers still fail
  closed and no grant or ownership gate was relaxed.
- Research progress retains its raw saved value and explicit unit. Percentage
  and ETA remain unknown; the saved date is preserved with unverified semantics.
- Sandbox results distinguish model-authored computation without callbacks
  from actual read-only callback use. Success alone does not prove game facts.

Local regression: 866 tests plus 260 subtests passed; frozen Linux source13:
866 tests passed. Initial new-fixture failures, the overly broad fleet station
experiment (reverted without changing unrelated work), and corrected runs are
retained. The same stopped save was also parsed with source12 and source13 in
isolated read-only replay directories. Source13 emitted the exact current
visible state, UNKNOWN for missing mobility, raw research progress 102.8298,
no percentage/ETA and the original queue date. This replay made zero game,
native or model calls; it is not live gameplay evidence.

The previous source12 manifest SHA in this document/heartbeat contained one
extra character. Its actual launch and manifest both verify the 64-character
SHA256 f7abe9a4c210c5226fb424cb9227cfe35285bfaf51b503d4fbf3616226ac611e.
The first source13 staging attempt correctly refused the incorrect recorded
pin before staging; its failure is retained. The source identity gate was not
weakened. Corrected staging verified every baseline and changed file.

Source13 launched at 17:11:16Z, controller3936614/start168204373, source
/tmp/ogas-supervised-20261028-13/source, run ROOT/work/sg-13, evidence
ROOT/evidence/supervised-20261028-13. The 957-file manifest SHA256 is
8fb0fbf4ce25e3fc97ed3d5b9c6502e19303f46578c8e8f41b5da9a90fa07556;
patch archive SHA256
a03c1643c650908064d94efc1281dd5d89b435cdcdac9dedc3ec393cadf85f11.
Runtime09e/Probe88, model endpoints/settings, monthly pacing and all native
authorization/IsValid/no-replay gates are unchanged. Launch alone is not
completed loading, context consumption, planning or a successful submission.
Follow subsequent actual ready/model/receipt/Step evidence.

Evidence: resume13-regression03.xml, resume13-stage01/02.json,
resume13-stop-intent-audit01.json, resume13-observation-replay01/02.json,
resume13-launch01.json and resume13-source-archive01.json in the existing
supervised-20261028-01 local evidence directory. The deployed source-checkpoint
preserves exact sources, configuration, patch, tests and inference deployment.

At17:19:32Z source13 reached actual ready: game3936859/start168205205,
world109338969511632/Runtime131844173736320, CoM0/HumanAI falsefalse,
date2200.08.08/timeline12. Native mapped hashes match. The17:20:41Z witness
confirms the actual model wire uses current_context.v2, explicit current state,
null/UNKNOWN missing fleet mobility, raw research102.8298 and no percentage/ETA.
Legacy unscoped guidance is not fed to the leader; the department receives the
new leader response labelled model_recommendation, separate from Human input.
The leader completed a fresh strategy response and diplomacy began discovery.
This proves repaired context delivery, not strategic correctness or execution.

At17:24:52Z 11requests had started/8completed/0failed, three experts/correction
calls in flight. First cycle remained in planning with no new source13 Post or
Step. One expert emitted malformed JSON and entered the existing bounded
unsubmitted-response correction; original output is retained. Invented action
parameters and claims of mandatory Galaxy Meeting remain model assertions,
not game facts. Current pending was empty at17:22:45Z. At that sample available
RAM8.93GiB, gamePSS6.50GiB, modelsPSS8.60GiB, free disk13.95GiB, PSI averages0;
earlier loading transients remain recorded. Model1/4 VmSwap1604/452KiB.
Continue monitoring actual candidate queries/receipts and monthly progress;
do not claim a successful native action from context or API success alone.

Independent note: resume13-context-repair-20261030.md. Full real-context archive
context-audit-20261030T172324Z/contexts.tar.gz SHA256
e688c4434f462149d9d985db38e37f74b0dc1940be71ce514c3eddf2e17ac48f
is preserved on R730 and downloaded locally. The source13 source archive SHA256
is 51cb0cc4c97a58358a57ba9923c45a775b90a6b442f174ffeaf2b8477da4b1222.
The existing15minute heartbeat is ACTIVE and follows source13, retaining all
quiet-on-unchanged and no-replay/resource/identity requirements.

### Source13 First-Cycle Hold (2026-10-30T17:53:49Z)

The first cycle finished evaluation after2051.922356seconds with42completed
model calls, no new Post, no Step, no current-world pending and only the leader
successfully planned. Game remains paused on2200.08.08. The controller entered
needs-supervisor, not a normal STOP; do not treat its live process as progress.
Diplomacy coordinator failed PlanTask nesting after bounded corrections;
economy coordinator then exhausted the output ceiling again. Economy ran via
the old pending-correction path after the ordinary department loop encountered
the diplomacy error; military did not run in this cycle. All42HTTP responses
completed, which is not42valid plans. No original receipt was changed.

Unlike previous cycles, actual market buy/sell and research instance queries
returned current-world native-positive handles. Two experts also queried
market instances. They were not submitted. The building query evaluated only
16 of498 domain candidates and explicitly reported incomplete coverage with
next_offset16; the model generalized first-page capital rejections to all
buildings. The model also invented a research handle from a technology key,
proposed placeholder diplomatic targets through the broad optional Galaxy
Meeting action, and sometimes confused colony profit with national balance.
These are not native rule facts. Two research candidates separately reported
native-positive with a Research area sources disagree mapping gap.

Full raw context archive at source13/context-audit-20261030T175432Z/contexts.tar.gz
is downloaded locally; SHA256
1636f0f57147fd482ecf43b34bb1b43aea09a467fc68e4611bba3d03648b41c4.
Independent diagnosis: resume13-planning-hold-20261030T175349Z.md, with
resume13-supervision08.json and plan-progress01..03.json. At17:53:52Z available
RAM8.18GiB, free disk13.94GiB, PSIaverages0. No observed OOM/native timeout.
Preserve this safe hold and all evidence; repair protocol/semantic exposure
under the existing engineering authorization before a normal safe continuation.
Never bypass the hold, force actions, fabricate handles or replay unknown work.

### Source14 Repair and Continuation (2026-10-31 UTC)

The operator requested bug repair before progression. Source13 normal STOP/save
completed2026-10-30T18:01:36Z; both original identities independently exited.
The exact stopped save is ROOT/work/sg-13/saves/supervisor-stop-e87e6c3f/
autosave_2200.08.08.sav, SHA256
0d33a27a85d86450ce5b053ba296902295b75520361432d2d585824d8de90ee7.
All42 paired model responses, planning failures, rejected and historical
verified intents,42 old-world unknown requests and217 confirmed campaign days
remain. Source13 contributed no Post or Step. No fixture was reset.

Ten-file Python/test delta: canonical model-only finalize_plan proposal output,
compact bounded correction feedback, executor-owned state rejection, actual
offer validation during existing PlanBook preparation, factual paged-query
handoff from departments/experts to coordinator, and healthy initialized
optional-diplomacy writer discovery. No second execution path was introduced.
Native submission still rechecks current authority, identity and IsValid.
Models still choose strategy, targets and whether to wait.

Additionally, exact native evidence showed tech_society_1 and tech_engineering_1
both had positive IsValid responses with a physics prerequisite tooltip.
area_for had incorrectly treated those diagnostic words as the target area.
It now uses structured current native state, bound saved alternatives or
verified script definitions; genuine disagreement still fails closed.
Same exact-save old/new replay reproduced both old failures and both corrected
semantic mappings, with zero new native calls or Posts. Fresh live eligibility
must still be rediscovered.

The first unlaunched finalizer schema failed all four real llama endpoints:
large Pydantic maxLength constraints expanded into rejected grammar repetitions.
Wire schema now retains structural types while local Pydantic enforces string
bounds. All four unchanged aliases then returned the exact nested synthetic
proposal through finalize_plan. This is protocol proof, not gameplay.
Both unlaunched stages and original failures are retained.

Local final regression:1004 passed,1 skipped,287 subtests passed. Linux final:
932 passed. Expanded reverse-analysis tests first failed on missing capstone
and then itanium-demangler; those failures remain. Pinned SDK test dependencies
were installed only into isolated test-deps02, not the supervised environment.
No Runtime/Probe/SDK/model/GPU changes. Eight Harness/Platform files pass Ruff;
the two existing reverse-tool files pass E9/F63/F7/F82 checks without unrelated
formatting cleanup.

Source14 actually launched2026-10-31T03:39:18Z, controller379973/start171972573,
source /tmp/ogas-supervised-20261028-14/source, run ROOT/work/sg-14, evidence
ROOT/evidence/supervised-20261028-14. All958 source files are hash-verified,
manifest SHA256 ef35019abf4c5d014699a6b613bbd6e6aa6262395e8e05f7eb2b4be03c5ed9b4.
Patch03 SHA256 fa010c1aac15256322dbb5e85c1a5194d50e11256307beb3cbbd49be54a4d6dc.
Fresh three-sample resource checks and all model process/argv/health checks
passed. Read subsequent actual ready/session/model/receipt evidence; launch
alone does not prove loading, a valid real plan, a Post or a confirmed Step.
Monthly pacing, no-replay rules and safe resource guards remain unchanged.

Independent record: resume14-repairs-20261030.md. Original failures, final
regressions, exact source diff, original native responses, semantic replay,
four-endpoint protocol evidence and source/config manifests remain archived.

### Source14 Live Query Findings and Source15 (2026-10-31 UTC)

Source14 ready03:47:44Z: game380199/start171974098/port46621,
world100696218438896/Runtime130294557485440, CoM0/HumanAI falsefalse,
date2200.08.08/timeline13. Its42 model responses paired, evaluation893.051174s,
no Post/Step/currentpending. Diplomacy expert repeatedly used an unprefixed
callback; economy coordinator received finalize_plan but returned invented
handles in legacy JSON, correctly rejected. It then queried research, where
full output exceeded Monty's16000-byte output cap. Actual16research offers
across4technologies prove current native-positive parameters existed. Society
and engineering areas were correctly projected after the source14 repair.
Offers and HTTP success are not actual game actions.

Normal STOP requested03:56:47Z, completed04:02:44Z; both old identities exited.
Exact save ROOT/work/sg-14/saves/supervisor-stop-48197f6b/autosave_2200.08.08.sav
SHA256300c5b2a320be4879a700387d76d0a266b38be046c7b25055d9be1ceddf19f1a.
Full42call archive context-audit-20261031T040509Z/contexts.tar.gz SHA256
f341c80820e5c370b3a06a08844e91d5c1ad662e4a4e0805b7bd9367cd4b4216.
All original errors, histories and receipts remain. Campaign remains217days,
zero model-directed nativePosts, plus the excluded deterministic source01 intent.

Source15 changes only tools.py and test_tools.py: explicit exact-name query
templates and error guidance; bounded actual read evidence survives a subsequent
Monty program/output failure. Error remains error; evidence is attempt-local,
hashed, retains partial-domain scope, and is marked truncated if needed.
No automatic retry, guessed aliases, output cap increase, strategy change or
native permission relaxation. Focused18passed, local1008passed/1skip/287subtests,
Linux936passed. Initial new template test failure and unlaunched stage retained.

Source15 launched04:09:43Z, controller408835/start172155135,
source/tmp/ogas-supervised-20261028-15/source, runROOT/work/sg-15,
evidenceROOT/evidence/supervised-20261028-15.958file manifestSHA256
7161d2eb6dbfa97c03a17b6f5d67d41ee3830e4295b1672c930b79f1efd25af0.
Patch02SHAbc1f0769113d69b2dd7dd922231f03d6ddfc4042bcb0e60ff9fd32844951c900.
Model processes/configuration, Runtime09e/Probe88/SDK and monthly pacing unchanged.
Launch passed fresh identity/resource checks but is not readiness or gameplay
proof. See resume15-query-repair-20261031.md and subsequent actual evidence.

Source15 actual ready2026-10-31T04:18:13Z: game409092/start172156873,
port43993, world98280324649568/Runtime126627884808576, CoM0,
HumanAI falsefalse, date2200.08.08/timeline14. Native mapping hashes match.
At04:21:21Z13model calls started/10completed/0failed; exact-name query templates
were present in real tool messages. Political-context query completed; native
query evidence recovery and successful plan finalization are not yet witnessed.
First cycle remains in planning, no new Post or Step, no current pending at the
04:20:19Z monitor. All four aliases had started calls. AvailableRAM6.996GiB,
free disk12.433GiB, PSI averages0 at that monitor; disk reserve12GiB is close.
Preserve guards and all evidence, do not lower reserves or delete history.

At04:27:38Z, source15 had28 calls started/25completed/0failed, all4 aliases
responded. The model directly used research_strategy__inspect_native_instances
for start_research; the next actual request contains4 native-positive offers,
domain_completefalse/next_offset7. Diplomacy completed a corrected empty plan
at04:25:00Z after rejection of invented actions. Its broad GalaxyMeeting claim
is still model opinion, not proof that native diplomacy is unavailable.
No new Post/Step/currentpending at04:28:01Z; first cycle still evaluating.
RAM available6.935GiB, disk12.419GiB, PSI averages0. Independent note:
resume15-live-query-20261031T042738Z.md. Combined source14/15 operational
archive verified111 files at04:24:23Z, SHA256
5378160240a0997b44dabfcef21e86ca45fd653e0dfd75bc6b520eb954761b62;
later audits remain separate append-only records.

### Connectivity Loss and Pending Scope Repair (2026-10-31)

During the04:32:06Z read-only audit SSH reset10054. Local resume15-monitor07.json
retains exit-1 and truncated131072character output. Its partial resource fields
show7240636KiB available, PSI averages0, disk13332770816bytes, but the current
intent/receipt audit was not received. Subsequent bounded SSH/Tailscale/TCP22
and same-host IPv6 checks failed. No STOP/restart/Post/Step was issued. Later
Source15 gameplay status is unknown; do not repeat old no-Post counts as current.

Four-file LOCAL ONLY repair adds department search tags to general native query
entry points and explicit optional-backend scope/unknown observations to
political_context errors. Actual source15 context proved search(diplomacy)
missed those native queries and the model overgeneralized GalaxyMeeting absence.
No action selection, grants or strategy changed. Focused22passed/3subtests;
relevant regression939passed/290subtests, Ruff/diff pass. Expanded Platform run
has2Bridge failures reproduced with unchanged frozen baseline modules, plus
1009passed/1skip; not reported as all-green. Initial import-path failures retained.
Pending patch SHAcd29f78376390eecf6bed61d5ce23abdc114eb7647ae4c93cd75a49dcb345e03.
No Source16 deployment or Linux validation yet. Read the independent English
resume16-discovery-scope-offline-20261031.md before continuation. First reconnect,
reconcile actual state/pending/Steps, then normal safe save/cold handoff, not replay.
The heartbeat was observed PAUSED(updated04:38:06Z); preserve its actual state.

### Source15 Reconciled and Output Budget Repair (2026-10-31)

Connectivity recovered. Independent chain audit at05:43:54Z establishes52 paired
model responses, no Source15 Post/Step, no current-world pending, and a planning
hold since04:49:22Z. Legitimate current research handles reached an expert's
proposal. Three final coordinator responses instead exhausted4096 output tokens
with empty final content and no tool call. This is not a native execution failure.
Source15's first cycle evaluated for1863.721387s; only leader and diplomacy
completed planning. Expert proposals and HTTP completion are not accepted plans.

The operator explicitly authorized increasing output budgets and autonomous
ordinary engineering fixes without repeated approval. The direct four-instance
profile now permits16384 output tokens per role/expert, with a3600second request
deadline covering the measured7-17tokens/s plus prefill. EOS can finish earlier.
Shared-server defaults remain4096/180seconds. No automatic retries, correction
budget, model weights, GPU settings, strategic prompts or native gates changed.
Six-file patch includes the previously pending native discovery/optional-backend
scope repair. Local relevant regression939passed/290subtests, Ruff and scoped
diff checks pass. Earlier two reproduced Bridge failures remain separate and
are not claimed resolved. Patch SHA256
d47ad66c3f8049384470f0c3bdab1fcfb0126c595b02cc189a719adb2b3c6f60.

Normal STOP requested05:51:46Z, completed05:51:49Z. Independent05:52:32Z audit
confirmed both Source15 identities exited. Exact save:
ROOT/work/sg-15/saves/supervisor-stop-74ff703e/autosave_2200.08.08.sav,
SHA25676e7a0c99f49de181073f3f80a75a4949524cc04401d22d0ab4674c6c069266c.
All52 full contexts archived atcontext-audit-20261031T055150Z/contexts.tar.gz,
SHA2565a2087404f1a794ab833c7fa56ca62ebc682af215aac37b7646def0f79fa631d.
The first stop helper mistakenly checked a non-UUID hold filename and failed
before mutation; its evidence is retained, corrected glob passed. Four inference
processes were not stopped. Campaign remains217confirmed days, zero official
model-directed Posts. Follow actual next numeric launch and subsequent live
wire/plan/receipt evidence; staging or unit tests do not prove gameplay.

Source16 staging completed despite a second SSH reset10054 interrupting its
response. A read-only06:03:31Z audit, not a replay of the staging script, verified
all958 source hashes and Linux939tests passed in61.82s. Manifest SHA256
a58b3156d77143c214ed401b543a3d2b19faf708781ca807f52164ac5af1b801.
Source16 remains UNLAUNCHED. All four real aliases accepted the16384-token
synthetic function-call request and returned the expected function/arguments,
71completion tokens each, about4.3-4.9s. These are protocol tests, not gameplay
or proof that the enlarged budget resolves the real coordinator workload.

Prelaunch capacity check refused before creating a game/controller. Actual
data free13324316672bytes, unchanged reserve12884901888bytes; continuation
platform255408274bytes + seed ledger498057216bytes +64MiB minimum overhead
requires13705476242bytes total. Shortfall381159570bytes (~364MiB), before
ongoing campaign growth. OS/tmp free about734MiB; not a safe alternate volume.
No historical data was deleted, no reserve lowered, no model/GPU changes.
A50s bounded read-only storage census was incomplete and found no demonstrated
safe sparse-reclamation opportunity; do not claim the entire disk was audited.
The four models remain available, official game remains stopped at the exact
Source15 save. Heartbeat reactivated at the operator's request; follow current
capacity and receipts, not an assumed Source16 launch. Autonomous continuation
requires sufficient actual capacity for copies and the unchanged reserve, then
the existing model/identity/hash/resource checks. Do not restart into a known
immediate resource hold. Ordinary parameter fixes need no further approval;
destructive evidence cleanup or changing safety requirements is not authorized.

### Operator Maintenance Shutdown (2026-10-31 UTC)

The operator requested closing the game and four models before rebooting and
adding storage. The supervisor heartbeat is PAUSED; do not restart anything
merely because capacity improves. Wait for explicit operator continuation.

Latest actual launch remains Source15; its controller/game were already absent.
The exact2200.08.08 stopped save was re-hashed successfully. Source16 is still
unlaunched. All four owned inference identities matched deployment start ticks
and argv before pidfd SIGTERM. Shutdown completed without forced game termination,
save reset or native operation replay. Independent06:24:50Z verification found
no active Stellaris, supervised controller or llama-server process and no
listeners on12401-12404. GPU usage fell to33MiB and39MiB.

Local evidence: operator-maintenance-stop01.json and
operator-maintenance-verify01.json. Remote independent record:
ROOT/evidence/operator-maintenance-verified-20261031T062450Z.json.
All source/configuration/model deployment descriptions and continuation archives
remain intact. After reboot revalidate mount paths, binaries, source manifests,
save/history, resource capacity and model configuration before authorized resume;
do not assume /tmp deployment files survived or historical PIDs are current.

### Authorized Post-Reboot Guided Resume (2026-10-31 UTC)

The operator completed storage expansion and explicitly authorized restarting
the four models and official campaign, continuing guided command submission.
This supersedes the maintenance hold. The15minute heartbeat is ACTIVE again.
At07:21 the data volume was correctly mounted from/dev/sdb1 with about980GiB
free, and the system volume had about997GiB free. Boot identity is
137cd6f4-be3b-4429-927e-a02263a8fd27. /tmp was cleared; historical PIDs and
temporary source/runtime/venv paths were not treated as valid deployments.

Four direct backends became ready07:23:24Z. New deployment is
ROOT/inference/qwopus-direct-20261031-01/deployment.json, recorded PIDs
23865/24084/24268/24647. Preserve exact start ticks and argv from that manifest.
Weights, GPU placement,120000requested context, four shared slots,32GPU layers,
18threads, batch2048/ubatch512 and cache settings are unchanged. All four real
endpoints passed synthetic function-calling with the16384output-token profile;
each returned71tokens. These protocol checks do not establish gameplay success.

Durable recovery root is ROOT/controllers/supervised-recovery-20261031-01.
Exact Source16 was reconstructed from the retained Source15 archive plus its
six-file patch, then all958 hashes verified. Runtime09e/Probe88 were recovered
by their exact hashes from retained Source15 libraries. The new isolated venv
preserves the existing base packages. Its first regression had8Monty import
failures/938passes because a metadata-only package lacked its platform binary;
installing the exact dependency corrected this. A diagnostic then incorrectly
used an obsolete positional Monty API and failed before tests. The production
pool API probe passed, followed by Linux946tests in50.44s. All failed logs remain.
Local regression946tests+290subtests passed. Separate earlier baseline Bridge
failures are not claimed fixed by this work.

Source17 adds only supervised_gameplay.py and its test relative Source16.
A validated optional operator_directive is persisted through existing
Harness.configure_empire and append-only operator-directive.json. The directive
asks models to inspect current research slots/native-valid alternatives and
try a legal research-selection change, choosing their own slot/technology from
fresh handles, or reporting actual unavailability. The operator authorized this
guidance. No Supervisor-selected target, canned native operation, strategic
rewrite, new registry or scheduler was introduced. Missing directive preserves
existing state. The Source16 direct16384token/3600second profile remains active;
shared-server defaults, zero automatic retries and bounded corrections remain.

Source17 launched07:37:51Z, controller45913/start179385. Numeric stage
/tmp/ogas-supervised-20261028-17 links to the durable recovery root/source17;
run ROOT/work/sg-17, evidence ROOT/evidence/supervised-20261028-17.
958file manifest SHA675c90a612a7054ae7bd85de5982c2f14c4067322b6ab3661a1575673945589e.
It resumes the exact Source15 stopped2200.08.08 save documented above, with
history/ledger retained; Source16 was never launched. Three startup resource
samples, all source/native/save hashes and model identities passed beforelaunch.
Source17 source-checkpoint/source.tar.gz SHA
1c7bc72809786257b215e75631c9798ca504028b7b80e69829c74615922fb5c4 preserves
the complete frozen sources, with config/tests/protocol/failure records alongside.
Launch is not readiness, planning or submission proof. Follow newer actual
ready/session/model/intent/Step evidence. At launch campaign totals remained
217confirmed days and zero official model-directed Posts. Old-world unknown
requests and the historical deterministic research intent remain distinct.

Source17 became ready07:44:52Z: game46190/start180861, port45339,
world101695673971472/Runtime124990496934272, CoM0, HumanAI false/false,
date2200.08.08. Native mapped hashes match. Actual first five model requests
contained the exact operator directive; the model searched, loaded and queried
start_research/stop_research. The start callback produced four native-positive
offers, but Monty's output collector exceeded its16000byte limit. This was NOT
host memory exhaustion or native rejection. Existing completed_read_evidence
retained those actual offers and their partial-domain scope without replay.
The stop_research query returned a current positive offer successfully.
Leader completed a strategy; its assertions about needing to finish Physics
before Society are model opinions, not proven game rules or Supervisor choices.
At07:55:47Z12calls started/10completed/0failed; no new Post/Step/current pending.
At07:57 server logs showed an expert exceeding4096decoded tokens while still
progressing under the new budget; this is not a completed valid plan.

Source18 prepares a four-file output-budget repair: direct Qwopus query output
limit65536 forwarded through PlatformService into existing HarnessConfig.
Shared/default output16000, sandbox memory32MB, callback limits, model limits,
prompts and native authority are unchanged. Tests check live config propagation,
a20000character result, rejection above65536 and unchanged role/authority fields.
Local947tests+290subtests passed34.57s; Linux947passed38.49s; Ruff/diff pass.
Patch SHA3ca3c42fb8b338b3d5a191ff12478542e60618a065789bcea52081423b7f6b19.
958file staged manifest SHA
daf635827286f99c6ee8bdbf10cd0167fc76df909b23cc003738691e830d2104.
Source17 STOP requested07:50:34Z at the existing normal boundary, not by signal;
inflight planning/authorized dispatch may finish before save and exit. Source18
is not launched by this statement. Its config must pin the actual Source17
stopped-save and preserve all resulting receipts after paired/pending/identity
verification. Do not hot-replace Source17 or assume the STOP marker is an exit.

Source17 finished its first cycle08:34:50Z after2994.08seconds, with26paired
model responses and no new Post/Step. Leader and economy brief completed, but
one HIMA expert repeatedly exhausted16384tokens; the ensemble remained incomplete.
The controller held, then honored the existing STOP and saved/exited08:34:54Z.
Subsequent continuation audit independently verified both old identities absent,
zero current-world unknown requests,42historical unknown requests retained and
only the historical verified/rejected intents. Exact next save:
ROOT/work/sg-17/saves/supervisor-stop-59d2f02f/autosave_2200.08.08.sav,
SHA0c1e8bde961259a7c4a69ef1d793ea32d9d4b05c5db69b6d9b7e9ae9d6738307.
Source18 continuation config pins this actual save/history, not Source15 again.
Full26call archive context-audit-20261031T083603Z/contexts.tar.gz has SHA
1f10f140141e570a46d03b8824198c66830fffc0e6cfdb7a617dc0393ce0ee426.

Installed backend help confirms CLI --reasoning-budget support. An initial help
probe lacked CUDA libraries; the next timed out during GPU initialization. The
diagnostic-only CUDA-disabled help succeeded. Both failed probes are retained.
Per-request reasoning_budget and thinking_budget_tokens probes did not demonstrate
enforcement in this installed build, including a zero-budget request that still
exhausted32tokens in reasoning. Do not claim upstream API behavior applies here.

With game/controller stopped and all model slots idle, the four owned backends
were restarted sequentially with only --reasoning-budget4096 added. This reserves
part of the existing16384total output allowance for final plans without changing
weights, GPUs, context, slots, prompts or game authority. Deployment is now
ROOT/inference/qwopus-direct-20261031-02/deployment.json, SHA
b092328979112165a76002232405d19453ca6ae653b98bb7776382e8e0781c23.
PIDs129096/129326/129443/129620, startticks565182/566202/566804/567405.
The first handoff stopped instance1 safely but its plain bind probe hit retained
socket state; independent audit proved oldinstance1 absent/no listener and the
other three exact identities idle. The corrected SO_REUSEADDR probe resumed
without repeating the stop. Failure, audit and corrected deployment are retained.
A model-only replay of an exhausted expert response is required before launching
Source18; it must never execute callbacks or import historical handles/plans.

That replay passed: exact failedexpertrequest9bea0879f23048e3a4140a968761caa13
returned a complete JSON object in119.79seconds with4095reasoning tokens and
4515total output tokens, finish_reason=stop,2114characters of final content.
No callbacks ran and no plan/handle was imported. All four endpoints also passed
synthetic tool protocol checks at90tokens each. Evidence is
ROOT/evidence/supervised-cli-thinking-replay-20261031T084301Z. This proves the
installed CLI bound and final-answer transport, not a successful game decision.
Upstream per-request API research was used only as a test hypothesis:
https://github.com/ggml-org/llama.cpp/discussions/21445 and its referenced
server-common.cpp at0fcb376. Installed behavior, not the upstream claim, determined
the selected CLI mechanism. Original failed request-level probes remain intact.

Source18 launched08:46:51Z, controller133588/start593343, from its tested958file
manifest above. Executedconfig=config-bounded-thinking.json, SHA
121980d01e88b2bc286b0862dd4a47d883b8edb47ab45399f9bb915e4ef8e3f8d.
The prior unlaunched config.json is retained; only inference_deployment changed
between them. Game source18 includes the four-file query output repair, with no
new native binaries. The archive helper initially ran before the controller
created its evidence directory and failed at mkdir without writing any archive;
retain that diagnostic and archive once the directory exists. Launch alone is
not readiness, planning or native submission proof. Follow actual newer records.

Source18 became ready08:50:09Z: game133947/start595836,
world101549333257520/Runtime134574673881472,CoM0/HumanAI falsefalse,
date2200.08.08. Actual ready profile confirms query_max_output_chars65536.
At08:50:39Z2modelcallsstarted/1completed/0failed, nohold/currentpending or new
Post/Step; actual first two requests contain the exact Human directive. The
first response called discovery, not a native action. AvailableRAM20.04GiB,
disk971.26GiB,PSIaverages0; ownedprocessesSwap0 at this sample only. Native mapped
hashes and model identities match. Full source/config/archive succeeded08:50:39Z;
source-checkpoint/source.tar.gz SHA
3bc696fef3d7ebb019be0844c46b6be7761de46119f7640e3d12b7e961992e55.
Tests, replay and actual readiness are separate from valid planning and execution.

At08:52:00Z actual Source18 model context contains successful start_research
query results with4current native-positive handles, domain_complete=false and
next_offset7; the former output-collector failure is absent on these calls.
The model initially queried an unloaded tool, received the exact load_tools
feedback and corrected its query without Supervisor intervention. It then made
two separate read-only requests for the same page; these are not game-operation
replays or progress beyond that page. Six model calls started/fivecompleted,
nohold/currentpending/newPost/Step. Candidate delivery is now witnessed in the
actual repaired query path; accepted plans and actual submissions remain pending.

### Source19 Bounded Finalization Repair (2026-10-31)

The Source18 cycle subsequently held at08:53:45Z after210.552seconds and8paired
model responses, with zero native Posts/Steps/current-world pending requests.
The leader made five successive identical read-only first-page research queries
after discovering/loading the tool. All returned current positive offers, without
output truncation, but the model never produced its final leader response before
the eight-call budget expired. HTTP success and delivered candidates are not a
completed plan. The full eight-call context archive is
ROOT/evidence/supervised-20261028-18/context-audit-20261031T085625Z/contexts.tar.gz,
SHAa9a94fd6b4d9cc217a08158624d3d3119979a7659bcee9f6c0ff00b8374b40216.

Normal STOP was requested08:56:25Z and completed08:56:32Z; the independent
08:59:12Z health audit found both old process identities absent. The continuation
audit retains42old-world unknown requests and the existing verified/rejected
historical intents without replay. Exact stopped save:
ROOT/work/sg-18/saves/supervisor-stop-d4096a85/autosave_2200.08.08.sav,
SHAe9333855fa7698ca1f8552817f2d3e18624a3c6f69d513a1a15e6451af3c59e4.

Source19 changes only planner.py and test_planning_protocol.py relative to frozen
Source18. The existing RoleModelInvoker now reserves the last of its existing
bounded rounds for a final answer. Read-only discovery schemas are withdrawn for
that round; the coordinator may still use its proposal-only finalize_plan schema.
All prior tool evidence remains in context, including partial-domain information.
An attempted extra query fails before callback execution. No response is silently
converted into a plan, no target is supplied, and existing schema, truncation,
authority and maximum-two-correction gates remain. The eight-call limit is not
increased. Strategic prompts, model configuration and native binaries are unchanged.

Focused12tests passed; local full951tests+290subtests passed33.02s, Linux951passed
36.34s, Ruff/scoped diff passed. The initial local full collection omitted the
tools PYTHONPATH and failed with three import errors; its XML is preserved beside
the corrected full run. These tests are not gameplay proof. Source19 is staged
under ROOT/controllers/supervised-recovery-20261031-01/source19, with the usual
/tmp symlink,958file manifest SHA
9b644b897449ad4612394480332b93a6883a919bf83b98a8c684a72588ce9711.
Patch SHA7d1cb832377e1b0470a25d7ca9ee57fc029892998a62999ab0a4e2331633c442.
Model-only finalization replay must not execute callbacks or import its historical
handles/proposal. Staging and regression alone do not establish a new launch.

The actual production-invoker model-only replay passed in52.39seconds with one
complete leader JSON response, zero callbacks/native calls and no plan import.
Its response still contains unsupported strategic/game-rule assertions; successful
JSON is not factual verification. Evidence:
ROOT/evidence/supervised-finalization-replay-20261031T090246Z.

Source19 actually launched09:04:44Z, controller150253/start700692, with the exact
Source18 save above. Executed config.json SHA
fe31a72196d3b636007077433c3210161ea9c629164ee26a91d6a0755f8b8b06.
Ready09:07:39Z: game150340/start701163,world107362734460128/
Runtime136935985428864,CoM0/HumanAI falsefalse,date2200.08.08.
Full source/config/tests/patch/launch archived09:07:47Z under Source19
source-checkpoint; source.tar.gz SHA
67f154ae7f12c4d62cc7104ddfafeccf954899fa21dfe29bcd53b063701aab00.
Four existing inference processes/deployment02 were checked, not restarted.

At09:09:57Z the actual leader completed its final JSON on its seventh call,
before the reserved eighth round, and diplomacy began. All eight observed
requests carried the new budget notice; the reserved final-only round had not
yet been exercised in gameplay. A current research query returned four native
positive offers with partial-domain continuation. This proves live context/query
delivery and completed leader planning, not final departmental plans or Posts.
Leader claims about Galaxy Meeting and waiting for Physics before Society remain
model opinions, not verified rules. No new Post/Step/current pending at09:09:08Z.
MemAvailable19.23GiB at09:09:06Z; disk970.46GiB. PSIavg10=0/avg60=0.01/avg300=0;
host swap varied during loading, not an observed unsafe pressure incident.

At09:18:00Z Source19 has14started/11completed/0failed model calls, no hold,
no new Post/Step/current pending, and first-cycle departmental planning ongoing.
All four aliases have completed at least one response. Three expert calls are
in flight; slow active inference is not a proved hang. AvailableRAM17.29GiB,
PSIaverages0,disk970.46GiB. The diplomacy brief labelled its domain research and
repeated the leader's proposed sequencing; it also called raw102.8298progress
likely near completion. These are model assertions, not a native prerequisite
or percentage. Role-scoped query/plan gates remain; no research action from the
diplomacy scope was granted or dispatched by this observation. Follow the actual
coordinator validation and subsequent economy decisions, not those assertions.

### Source20 Staged Query Feedback Repair (2026-10-31)

Source19 remains the latest actual launch. A concrete feedback defect was found
in its raw conversation: attempting a plan-only write inside a read-only query
correctly failed, but the error told the model to load the write as if it could
become callable. Source20 resolves names through the existing scoped registry
before issuing load guidance. Writes now receive explicit plan-only guidance;
unknown/out-of-scope names report their actual error. Valid unloaded read tools
retain load guidance. No callback is executed for mixed read/write requests.
Only tools.py and test_tools.py change; permissions, prompts, model configuration,
native binaries, correction budgets and strategic decisions are unchanged.

Focused12tests, local953tests+290subtests34.11s, Linux953tests55.04s and
Ruff/scoped diff passed. Source20 is staged, NOT launched, with no pinned new
continuation save/config. Its958file manifest SHA is
74d275d6211482793d32b64b0f475290a83492d376a1a472f4404754025070f6;
patchSHA90d038d4202268b73dc9ee6debf9b90734815f7fb54ff1be254a2ebe760682df.
Full staged source/tests/delta are preserved under
ROOT/evidence/supervised-query-feedback20-staged-20261031T092846Z,
source.tar.gz SHA41f300a257c0846188cd7d911cf29c1f1385760e34d62d77021c1d3f991b2c68.

At09:32:30Z actual Source19 has26started/25completed/0failed model calls,
nohold/newPost/Step/currentpending, with economy coordination in progress.
Four current positive research handles reached the economy brief, experts and
coordinator. Two experts proposed a research action but omitted its handle.
The coordinator's first proposal also invented a wait action with self-dependency.
Existing validation rejected it before submission and requested a bounded
correction. Candidate/proposal presence is not an accepted plan or native Post.
Its unsupported prerequisite/completion claims remain model opinions.
Full raw snapshot09:34:24Z is archived under Source19/context-audit with SHA
17bca2ea38c0374a139fa0526a71f7a9e8e883aaaf605bee9fb16f609cf3fad6.
See resume20-query-feedback-staged-20261031.md and resume19-plan-feedback01.json.
The active game has not been stopped or patched for this offline repair.

### Source22 Approved Leader Prompt Trial and Final Hold

This entry supersedes Source19/20 as the latest actual campaign status. Source21
was also staged only. After the operator accepted the English Supreme Leader
prompt and authorized a live trial, Source22 launched2026-10-31T11:12:42Z and
became ready11:20:10Z. Its958file manifest SHA is
6ab86810fdc94fa338fd6d866d822af5979b551d30afccd1da9953f86391180d.
It preserves the approved five-file prompt/test delta and the earlier staged
query-feedback/context-priority repairs. Runtime09e, Probe88, SDK and four Qwopus
configuration remain unchanged. Local965tests+290subtests and Linux965tests
passed; these do not establish gameplay success.

Source19 had already achieved one genuine model-directed start_research Post:
intent22f2f9607c6a4d368328494efc1556f6 selected tech_engineering_1 at10:32:37Z.
Fresh validation, native Post, Session execution and changed research selection
were observed, not completed research. Its stopped2200.10.08save SHA
d071db33fa6c8b852aa4c7a7dc17a3df9f1511ad2d226d1de8239de01d1f67eb
was the exact Source22 input. Source01 deterministic research remains excluded.

Actual Source22 wire proves the new leader boundaries reached the model. The
model nevertheless selected named technologies and asserted Physics-before-
Society sequencing. Thus prompt delivery passed but behavioral compliance did
not. No history was erased or silently rewritten. First cycle completed planning
and one confirmed30dayStep to2200.11.08 with zero submissions. Second cycle
held2026-10-31T12:36:12Z after the coordinator repeatedly supplied raw technology/
area parameters instead of a current instance_id. Actual positive Society offers
and their exact handles reached that coordinator. The shared correction budget
and native gates were retained. Totals:87pairedmodelresponses,zeroHTTPfailures,
zeroSource22Posts,oneStep; campaign307confirmedadvancedgamedays,one historical
model-directed Post fromSource19. No completed-game claim.

Supervision was interrupted and the scheduler remained PAUSED; the held interval
was not continuously monitored. Read-only audits on2026-11-04 confirmed matching
parent314471/start1468482 andgame314889/start1470017, unchanged hold and no current
pending. The apparent73728>65536MemoryError was independently reproduced as the
Monty print collector's output cap with32MBsandboxmemory, not serverOOM. It did
not prevent later successful candidate evidence from reaching the coordinator.

NormalSTOP08:13:16Z completed08:13:21Z; independent08:15:35Z audit confirms both
processes absent, zero current pending and42preservedoldworldunknownrequests.
Latest exact stopped save:
ROOT/work/sg-22/saves/supervisor-stop-798d4333/autosave_2200.11.08.sav
SHA53981f6d1f2ed35a5013b94aff01efb1f319b36586332912cde8f536df8cecb1.
Four deployment02models retain their checked identities/configuration. No new
model request, gameplay Post, replay, prompt revision or new launch occurred in
the November4diagnosis. Both gameplay automations remainPAUSED.

Full87callarchive: Source22/context-audit-20261104T080908Z/contexts.tar.gz,
SHAfb1ec8cf059c731c8ab7e8504542ef4bb741fb4f83c5e5087e9de743e10afbc2,
also downloaded locally. Detailed English result and remaining work:
resume22-leader-prompt-trial-20261104.md. Retain all rejected proposals and exact
save/history; do not restart unchanged failed planning or manufacture a handle.

## 2026-11-04 Supervisor Manual Diagnostic

Operator authorized Codex to play directly and audit. This is explicitly NOT
Qwopus autonomous evidence. Frozen Source22 resumed the above exact save into
ROOT/work/supervisor-play-20261104-01, with evidence under
ROOT/evidence/supervisor-play-20261104-01. Existing role-scoped query tools,
PlanBook, Scheduler and Broker submitted four Supervisor-selected operations:
Society genome mapping, a foundry queue item, a mineral purchase and science
fleet movement. First three have automatic effect-verified receipts. Fleet 1
actually arrived from system125 to222, but its automatic receipt remains accepted,
not verified. No receipt was rewritten to conceal that gap.

Steps1+30+30 confirmed61 days, ending2201.01.09 paused. No model calls or unknown
native operation replay. Building firstpage had no offers but incomplete domain;
foundry was found at offset80. Physics did not prevent Society selection or
concurrent progress. Empty visible hyperlane lists are filtered, not proof of
no native movement candidates. See supervisor-manual-play-20261104.md locally.

Final exact save: ROOT/work/supervisor-play-20261104-01/saves/
supervisor-stop-9acfceb9/autosave_2201.01.09.sav
SHA6708cee3aa5753f3c545e4f584c796a1bbd7b6d7bfcfc5d97b2fd6e55d88d883.
Save succeeded before a manual-wrapper cleanup error: NativePlayProvider has no
close method. Parent exited; exact owned game/Xvfb were subsequently verified
and retired with pidfd SIGTERM, confirmed09:06:59Z. Failure and recovery retained
in controller-stopped.json and manual01-cleanup-20261104.json. Do not describe
the wrapper's exit as clean. Four models/configs unchanged; automations remain
paused. Production code was not modified in this bounded diagnostic.

## 2026-11-10 Isolated DeepSeek Annual Campaign

Operator authorized one independent Headless instance with all roles using
DeepSeek Flash / low reasoning. New campaign: `deepseek-annual-20261110-01`.
This is an independent clone, not a continuation of old executable handles.
Input is the official Source22 stopped save at 2200.11.08, SHA
53981f6d1f2ed35a5013b94aff01efb1f319b36586332912cde8f536df8cecb1.
The manual diagnostic save was not used. Production and old evidence remain intact.

Durable controller/source/config: ROOT/controllers/deepseek-annual-20261110-01.
Work: ROOT/work/deepseek-annual-20261110-01.
Evidence: ROOT/evidence/deepseek-annual-20261110-01.
Launch: 2026-11-10 16:06:22 America/Los_Angeles (2026-11-11T00:06:22Z).
Controller1370174/start33599496; game1370353/start33600430.
Follow actual launch/session identities, not the historical Source22 processes.

Economy/military/diplomacy review annually; leader reviews every four years.
The existing Scheduler bounds native advancement by the next task/review date,
with a maximum360 game days. Pending reconciliation and unknown outcomes retain
their existing gates. First finite milestone is2201.11.08; reaching it requires
an observation and processing due work, followed by the normal save/stop path.
No game-completion claim follows from this milestone.

All five roles and three analytical lenses use the same hosted model, not distinct
trained experts. Existing prompts, role isolation, Native validation and Broker
remain. DeepSeek reasoning content is retained across tool turns. The controller
now connects its existing Platform RuleService to construction search/E2 evidence.
Credentials enter over SSH stdin, are removed from launch environment before the
game starts, and use the existing secret store; they are absent from config/logs.
No Qwopus or local inference service is launched.

The operator approved one approximately7GiB game despite an unrelated8188 service's
memory use. Only this experiment uses9GiB startup /2GiB runtime reserves; defaults
remain12/4GiB. Do not stop or modify that unrelated service. Three prelaunch samples
had about11.1GiB available; monitor real memory/PSI/swap rather than infer safety
from that estimate. Disk reserve remains12GiB.

Validation: local broad run1081passed/2skipped/272subtests, with two already-known
unrelated Bridge failures preserved. Linux broad run1094passed/4skipped;13 missing
packaging inputs were repaired and targeted reruns passed. Two environment-only
cases remain unvalidated on Linux: optional Galaxy Meeting activation and a.NET
SDK development-build test. The deployed prebuilt CWTools parser passed an actual
Linux parse. Controller/profile targeted tests passed. Real DeepSeek production
client tool protocol:2calls/909tokens/one synthetic read-only query; not gameplay.
Original failures and corrected runs are retained, not reported as a clean full run.

At00:07:10Z the game was still loading, with no model calls, plans, Posts or Steps.
Both identities matched. This is launch evidence only. Local evidence prefix:
`.runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/deepseek-campaign-*`.
Automations remain paused; supervision is performed in the active engineering task.

### 2026-11-10 Operator Pause After DeepSeek Repairs

Latest operator direction: apply the laboratory-related repairs, exit Headless,
and wait several hours for a later testing instruction. Do not resume automatically.
The one-year target is superseded by this explicit pause.

Normal stop completed2026-11-11T01:14:00Z. Exact controller1370174/start33599496
and game1370353/start33600430 independently confirmed absent. Save:
ROOT/work/deepseek-annual-20261110-01/saves/supervisor-stop-bbee3afe/
autosave_2201.05.11.sav; SHA8b9fd3186abf93ebb7bfc6630e50cbaf7cab7e9f8fc083ffafacb885902f4d70.

Actual model-directed Posts: factory queue insertion effect verified, Society
research selection verified, fleet movement dispatched only. Laboratory scheduled
for2200.12.01 was rejected BEFORE Post: original native reason Lacking minerals370,
Scientific Method satisfied, exact same target identity. Model correction chose
to wait.70completed model calls/0HTTPfailures,995959total tokens including941887input
(466432cache-hit) and54072output. No one-year or completed-laboratory claim.

Repairs: scope rule parse failures to relevant namespaces (unrelated event/prose
failures had hidden valid building costs); propagate exact-target native rejection
reasons; retain prior-instance dispatched receipts as pending without stale-handle
replay on cold resume. Local targeted regressions132pass+1skip+27subtests,
56pass+22subtests,68pass+3subtests. Failures and corrected runs retained. No hot
replacement was performed. See DEEPSEEK_ANNUAL_GAMEPLAY_20261110.md and experiment
evidence for boundaries. Next source is staged separately; no new game is authorized
until the operator returns. No local model service was started by this experiment.

Repair staging completed: ROOT/controllers/deepseek-annual-20261110-02/source,
9 scoped files applied,632 source hashes verified, Linux145tests passed43.66s.
ManifestSHA9246e1fd38ebd19b5ce94a5e1a7add4d856e92b09cdbc8d77440ae88552c5582a.
Final01:21:14Z audit: no Stellaris/controller processes; Source02 UNLAUNCHED and
OPERATOR_HOLD.json requires a new operator instruction. Its config retains exact
Source01 stopped save and platform continuation. No new gameplay/model call after
stop. First manifest audit failed on Windows evidence-path separators; failure
preserved, normalized audit passed before any source deployment or test.
Saved state: factory183/360 work, minerals135.22163, fleet1 idle in system222;
movement automatic receipt remains dispatched. Laboratory remains unbuilt.

Rejection-feedback follow-up (still PAUSED): same-date pre-Post validation now
preserves exact-target native reasons as well as the earlier date-reprepare path.
Full reason survives the short detail limit in native_rejection evidence; offline
test proves stored correction reaches economy experts and coordinator. Local64pass
+25subtests/Linux64pass, no game/model calls. Next prepared source is now
ROOT/controllers/deepseek-annual-20261110-03/source, UNLAUNCHED;632files verified,
manifest33e05a7a3058f91513d03de4bc0e694cbc61c511330cfad3c330c9835ec81b37.
Final01:34:42Z no-game/controller audit and same saved2201.05.11hash are recorded in
Source03/OPERATOR_HOLD.json. User must explicitly resume; do not launch merely
because the next source has passed offline tests.

### 2026-11-11 Explicit Resume and Cursor Repair

Operator authorized continuing tests. Source03 actually launched09:37:21Z:
controller1915427/start37025345, game1916243/start37029327/port49713, exact
2201.05.11save8b9fd3186abf93ebb7bfc6630e50cbaf7cab7e9f8fc083ffafacb885902f4d70.
All632source hashes/native pins verified, no old game, hosted DeepSeek only.
First planning cycle exposed redacted market continuation tokens. Native gate
correctly rejected offset11 without its cursor. Two-file semantic-presentation
repair adds scoped P-query references (not executable I-handles); local90tests+
19subtests/Linux90pass. Source04 staged manifest
01c22e6213653050d1b8fd4c2ab069bb54c794c7b91d402ed4f31b97bd381e5b, NOT launched.
Normal STOP requested10:16:20Z to deploy;10:18:57Z still finishing planning/query
work,38paired responses/no new Post/Step/intent. Do not launch04 before confirmed
save and both exact old identities exit. See annual report and newest resume03
evidence. Do not mistake this staging for the active source or claim first-year
completion. Source03 failures and old laboratory receipt remain unchanged.
