# Economic State Query: Model-Only Evaluation

## Implementation and Experimental Boundaries

The implementation is described in `ECONOMIC_STATE_QUERY.md`. It adds
`summary_query`, a typed variable registry and two responsibility-scoped read
tools. Full and the old Summary + Detail mode remain available. Production
defaults, Native validation, execution authorization, PlanBook -> Scheduler ->
Broker, and existing source/evidence are preserved.

Worktree base HEAD: `9b8a91dd3d9e118c869fb94c83eed2056da53885`, with pre-existing
uncommitted work. Per-run source copies and hashes, rather than HEAD alone,
identify the tested code. No commit, Push or deployment is claimed here.

Actual inference uses local Qwen3.8-27B-NVFP4, vLLM, TP=2, context 65,536,
temperature 0.2, top_p 0.95, thinking off, 2,048 output tokens per response,
seeds 17 and 43. All arms use the same model parameters, authorized capability
catalog, fixed state and Native query evidence, and Action Recovery settings.
Order rotates ABC/BCA/CAB. Different cache salts prevent cross-arm prefix reuse.

A is Full, B is the OLD Summary + Detail, and C is Summary + Query. Existing
ContextAssembler, tool sessions, plan validator and isolated PlanBook are used.
No Qwopus, game, live Native query/write, Scheduler dispatch or production model
configuration change is part of these experiments. Historical Native handles are
only replay evidence, not current executable game authority.

An independent factual probe follows each plan using the arm's initial context
and only evidence actually acquired during planning. It never receives the
oracle. Probe cost is reported separately from planning. Known source facts left
null are information gaps, not false assertions. Protocol/handle validity is not
equated with sound strategic reasoning.

## Primary Comparison

Three scenarios x two seeds x three arms = 18 completed runs. Scenarios are the
same as the preceding Detail evaluation: controlled three-colony development,
recorded queue/market, and recorded research. The controlled world has no copied
Native offers; changed identities and accounting provenance are explicit.

| Measure, six runs per arm | Full | Old Detail | Query |
| --- | ---: | ---: | ---: |
| Planning tokens, input + output | 264,689 | 302,017 | 315,648 |
| Planning model calls | 18 | 22 | 23 |
| Tool calls | 30 | 33 | 36 |
| Planning seconds | 1,173.66 | 1,493.22 | 1,451.07 |
| Planning P50 seconds | 195.10 | 245.83 | 218.19 |
| Planning P95 seconds (nearest rank) | 263.28 | 283.95 | 323.10 |
| Correct known facts | 68/74 (91.9%) | 72/74 (97.3%) | 60/74 (81.1%) |
| Incorrect probe values / all probe fields | 6/92 | 0/92 | 0/92 |
| Known facts left unknown | 0 | 2 | 14 |
| Protocol/handle-valid plans | 6/6 | 6/6 | 6/6 |
| Nonempty plans | 4/6 | 4/6 | 4/6 |

Including the six factual-probe calls per arm, tokens are
315,362 / 358,128 / 354,256 and elapsed seconds are
1,608.86 / 1,945.93 / 1,838.02. Missing detail in C also reduces probe input;
that must not be presented as an information-preserving optimization.

Query is not an overall improvement on these broad goals: planning tokens rise
4.5% versus old Detail while known-fact recall falls 16.2 percentage points.
Planning latency falls only 2.8%, within a small sequential experiment rather
than a demonstrated general performance gain. Against Full, Query is more
expensive. P95 here is essentially the maximum of six observations.

The model chose NOT to query additional economic state in both three-colony runs
and queue seed 17. It queried successfully in queue seed 43 and both research
runs. Those three calls selected scalar variables and two also batched an empire
resource-identifier query. An independent raw-JSON audit verified all 40 returned
cells and their source/snapshot identities, with zero mismatches. There were no
failed Query invocations. No aggregate/filter/window operation was spontaneously
used in this primary suite.

The missing 14 facts are unrequested production/upkeep values, not backend
truncation or invented zeros. The 6 Full probe errors are raw-workforce versus
normalized-population confusion. Query preserves the ability to request those
facts but does not ensure that a model decides to do so. No automatic investigation
or supervisor-selected planet was added to inflate recall.

### Decision Quality Is Not Validator Success

All arms select the same recorded market-buy and society-research handles in
the four nonempty cases. The controlled three-colony cases correctly remain
empty because that changed fixture has no recorded Native offers. Thus there is
no measured improvement in actionable-plan rate, and no execution-effect test.

Manual review of the retained `document.objective` and task objectives still
finds unsupported reasoning. For example, Full `queue-43-A` says the existing
queue will stall for lack of minerals, and old Detail `queue-43-B` repeats a
stall risk despite acknowledging that recorded queue resources are not unpaid
bills. Query's two queue plans explicitly avoid that outstanding-payment claim,
but still describe a purchase as offsetting colony profit; this is not evidence
of a lasting flow improvement. `research-17-B` invents specific future housing
and amenity benefits without supplied technology-effect evidence. Full
`colonies-43-A` treats zero free jobs as evidence against a jobs shortage despite
unemployed population. These are qualitative, traceable counterexamples, not
an exhaustive or blinded strategy score. Correct query arithmetic and valid
instance handles do not resolve all model interpretation errors.

## Evidence-Led Review

The deployed tokenizer template was inspected after the initial non-use. It
serializes complete tool schemas using `tojson`; the new tools and `$defs` were
present in actual requests. There is no evidence of a missing-schema transport
bug. Subsequent successful model-selected queries confirmed that the protocol is
usable. No unsupported template rewrite was made.

Two small traceability gaps were addressed before the supplementary comparison:

- Empire resource results now retain `row_keys` even when the model does not
  select the resource identifier. Source pointers are otherwise ambiguous.
- Real snapshots can have `name_key`/`display_name_hint` without a translated
  `name`. These source variables, planet class/size and recorded deposit/modifier
  records were registered on demand. No localization or game effect is invented.

The primary suite used its original frozen source throughout; it was not
hot-reloaded. Supplementary source snapshots and regression evidence identify
the final revision. The existing all-colony summary and old baselines were not
changed between the comparisons.

## Supplementary Comparison

A separate, identical-for-all-arms goal requests comparison of colony mineral
production versus upkeep and total idle workforce before a development decision.
It names neither a preferred planet nor a required tool, query shape, filter,
aggregate or action. It tests a task whose answer actually needs omitted detail,
rather than forcing every broad strategic task to query everything.

The first attempt lost SSH while receiving the first Full factual probe. The
plan and raw requests/responses were retained, but the attempt is excluded from
completed-run totals. Read-only recovery verified the exact service PID/start,
zero running/waiting requests, responsive inference and no observed OOM. The
same service was reused with a new output directory and new cache salts, without
replaying a game operation or starting a duplicate model.

Further SSH resets interrupted seed-43 Query before its final plan. The failed
contexts and partial responses remain in runs 02 and 04; run03 stopped at the
local password prompt before any remote request, when its terminal handle was
lost. Four completed cases in run02 were not replanned. Run05 resumes only the
two still-unfinished cases. A test-only durable HTTP helper stores each request
and response on the inference host; reconnects retrieve the same response rather
than repeating inference. It has no callbacks or game access. The temporary
service's exact PID/start and idle state are checked before reuse. Client-wall
latency in run05 includes SSH polling overhead, so seed-43 timing is not a clean
transport-matched performance comparison. Model parameters and payloads remain
matched; seed-17 planning used the same original transport in all three arms.

The supplementary model independently chose Monty `call_tool` loops/wrappers.
That exposed an evaluation bug: the original factual probe collected only
top-level economic tool results and omitted nested callback evidence. Production
completed-read handoff already retained those callbacks. The fix is in the
evaluation collector only: recursively collect actual structured detail/query
responses, verify their snapshot/country/source hash, and never parse model prose
as evidence. All six factual probes are rerun on their original initial context
plus the complete evidence actually acquired by their original plan. No plan,
tool query, validation outcome or model answer is rewritten. Original bad probes
remain as experiment overhead and are excluded from corrected paired scoring.

### Corrected Supplementary Results

Six completed plans, two seeds per arm, are copied verbatim into
`economic-query-comparison-complete/` with source-file hashes. Corrected probes
and original plan-cost references are in `economic-query-reprobe01/`.

| Measure, two runs per arm | Full | Old Detail | Query |
| --- | ---: | ---: | ---: |
| Planning tokens | 237,552 | 164,003 | 113,465 |
| Planning model calls | 14 | 12 | 9 |
| Outer tool calls | 14 | 12 | 11 |
| Actual economic detail/query callbacks | 0 | 6 | 2 |
| Planning client-wall seconds | 1,915.76 | 626.32 | 537.69 |
| Correct known facts, all original probe keys | 36/44 | 44/44 | 44/44 |
| Incorrect probe values / all fields | 8/50 | 0/50 | 0/50 |
| Protocol/handle-valid plans | 2/2 | 2/2 | 2/2 |
| Nonempty plans | 0/2 | 0/2 | 0/2 |
| Tokens including corrected factual probes | 260,543 | 189,148 | 133,283 |
| Client-wall seconds including corrected probes | 2,155.64 | 878.18 | 1,072.80 |

On this explicit comparison goal, Query reduces planning tokens 30.8% and model
calls 25% versus old Detail, with the same acquired factual answers. Including
the corrected probes, tokens fall 29.5%. Total measured latency does NOT improve:
it rises 22.2%, including a 415.48-second Query factual-probe outlier. Planning
alone is 14.1% shorter, but mixed transport and two samples preclude a general
latency claim. In the transport-matched seed-17 plans alone, Query uses 22.2%
fewer tokens and takes 7.5% less client-wall time than Detail.

The post-cleanup server timestamp audit localizes the outlier: its completed
response file was written 104.35 seconds after the worker marker, versus 415.48
seconds measured at the client. About 311 seconds were outside that server
request interval. The other five probe intervals are 104.66-114.12 seconds.
This is evidence of transport/collection overhead, not a demonstrated Query
inference slowdown. Original client-wall totals remain reported without
subtraction; file intervals include server HTTP work and are not isolated GPU
decode timings. See `economic-query-remote-final/server-timings.json`.

Both Query plans independently select colony scalar values, order by name,
aggregate unemployed population and mineral production/upkeep/profit, and read
empire resources in one three-query batch. Old Detail obtains three individual
colony reports per run, sometimes inside one Monty invocation. Outer tool-call
counts therefore must not be confused with backend query counts. Neither model
run spontaneously uses a non-default row window or `where`; those operations
have regression coverage, not a claimed live-model witness here.

Independent audit against raw snapshot JSON verifies 177 returned values and
eight aggregates with zero mismatches. Of these, Query accounts for 129 values
and eight aggregates; Detail accounts for 48 metric values (some structured).
Together with the primary suite, 169 Query cells and eight aggregate results
have independent source checks. The audit imports no query executor code.

There is a factual-probe wording limitation: inherited text says singular
"Colony" means the first colony, while added `total_colony_*` keys intend all
colonies. Keep the original scores above, but do not attribute the aggregate
answer difference solely to the model or architecture. The explicitly labelled
post-hoc sensitivity excluding these three aggregate keys per run gives
Full **36/38 (94.7%)**, Detail **38/38**, Query **38/38**, with 2/0/0 incorrect
values. Query aggregate correctness is independently established by the raw
audit, not by this ambiguous probe. A future preregistered evaluation should use
unambiguous per-object and all-owned-object scopes from the outset.

All six plans correctly return no executable tasks because this controlled
fixture supplies no Native handles. That is safety/contract compliance, not
evidence that Query improves strategic outcomes. Detail and Query plans still
occasionally infer that the difference between empire balance and colony sums
must be non-colony income, which is not established by these accounting sources.
No strategic prompt or selected target was changed to manufacture a result.

## Conclusion and Remaining Work

The economic query mechanism works with actual model-selected batches and
aggregates, preserves source accuracy and role boundaries, and can reduce tokens
when the task calls for specific comparisons. It is NOT a universal replacement
win: broad goals show missed unqueried facts and higher cost. Keep it opt-in;
retain Full and old Detail as baselines. The production default is unchanged.

The next evidence-led focus is the model's judgement of when additional facts are
needed and truthful interpretation of returned units/accounting scope. Do not
force all queries or hard-code a colony to boost a score. Larger, diverse
multi-colony samples and an unambiguous factual rubric are needed before making
general decision-quality claims. Temporal windows, arbitrary joins and live
incremental database execution are not implemented; `window` currently means
rows in one immutable snapshot. No game or Native write was started.

Temporary services were stopped and verified after both suites and the corrected
probes. The final cleanup records API PID 133513 and its four owned children all
absent, no port 12501 listener, and GPU usage back to 21/23 MiB. Unrelated
llmster/service configuration is untouched. There is no remaining inference job
from this evaluation.

Excluded experiment overhead is explicit in
`economic-query-experiment-overhead.json`: 192,049 known tokens in interrupted
attempts plus 56,177 tokens in the six superseded probes. Disconnected requests
without retained responses have unknown additional token cost, not zero. These
are not extra paired samples or part of the clean comparison totals.

## Evidence Locations

Local repository-relative root:
`.runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/`.

- `economic-query-run01/`: complete primary suite, source checkpoint, raw model
  requests/responses, tools, plans, oracle, `analysis.json`,
  `query-evidence-audit.json`, deployed tokenizer template and verified cleanup.
- `economic-query-comparison-run01/`: interrupted supplemental attempt and
  `recovery-status01.json`; do not count it as a completed comparison.
- `economic-query-comparison-run02/`: four completed cases plus an interrupted
  Query case; original probes are not the corrected scoring baseline.
- `economic-query-comparison-run03/`: local staging/password-prompt-only attempt.
- `economic-query-comparison-run04/`: retained second transport interruption.
- `economic-query-comparison-run05/`: remaining two cases over durable HTTP,
  exact service reuse audit and verified cleanup.
- `economic-query-comparison-complete/`: six verbatim cases with provenance,
  independent `all-read-audit.json`; its original probe scores are superseded.
- `economic-query-reprobe01/`: corrected real model factual probes, unchanged
  original plans/costs, `analysis.json`, `fact-sensitivity.json`, and final cleanup.
- `economic-query-remote-final/`: post-cleanup read-only collection records.
  Optional SFTP tar-copy collection stalled and was interrupted; these two tar
  copies have no completed manifest and are explicitly marked partial/unverified
  in `ARCHIVE_STATUS.md`. Original durable HTTP evidence remains on R730; all
  completed model requests/responses are also in the local run directories.
  A separate bounded read successfully collected `server-timings.json`.
- `economic-query-regression01.xml`: initial test-collection syntax failure,
  retained; corrected runs 02-05 are separate. Final run05 has 186 passed tests
  plus 22 subtests, covering query operations, old modes, role authority,
  snapshot pinning, source traceability, context, recovery and NativePlay.

Scripts are under the adjacent `executor-20261025-01/`: the query and comparison
runners, `economic_query_comparison_suite.py`, `economic_ab_analyze.py`,
`economic_query_audit.py`, and read-only template/recovery diagnostics.

R730 temporary-service records are under
`/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/evidence/`
`economic-query-vllm-20261106-01`, `economic-query-vllm-20261106-02` and
`economic-query-vllm-20261106-03`.
Those paths use server dates; this report uses the operator's local date.
