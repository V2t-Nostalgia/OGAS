# Economic Observation: Full / Summary / Summary + Detail

## Conclusion

The implementation supplies every colony in a compact summary and lets the model
independently choose planet/metric reads from the same immutable observation.
Actual Qwen runs exercised that path successfully. Detail improved factual recall
but did NOT reduce total inference cost in this small-empire suite. Structurally
valid plans still contain unsupported economic reasoning. This is model-only
acceptance of the observation/query integration, not gameplay or strategic-quality
acceptance.

The compatibility default remains Full. No production configuration, game,
Qwopus instance, Native write, or Scheduler dispatch was started or changed.

## Setup

- Model: local Qwen3.8-27B-NVFP4, vLLM, TP=2, 65,536-token context.
- Identical sampling: temperature 0.2, top_p 0.95, seeds 17 and 43, thinking off,
  max_tokens 2,048 per response. No output-limit failure occurred in completed runs.
- Same authorized Economy capability catalog, Action Recovery configuration,
  eight ordinary tool rounds, and at most two correction rounds.
- Arms: A=`full`, B=`summary`, C=`summary_detail`. Arm order rotates ABC/BCA/CAB
  across case and seed. Distinct cache salts avoid cross-arm prefix reuse.
- Three cases per seed: controlled three-colony development, recorded queue/market
  snapshot, and recorded research snapshot. Six runs per arm, 18 completed runs.
- The three-colony case derives from a real snapshot, with explicitly recorded
  identities, workforce/housing and queue changes. It is NOT a real three-colony
  gameplay capture. All historical Native offers are withheld for this changed
  world. Country accounting remains an independent fixture, not a sum of colonies.
- Recorded queue/research cases replay the same historical Native query pages
  across arms. Model-generated tasks are checked against exact observed handles
  and imported into an isolated PlanBook. There is no live legality check or Post.
- Actual ContextAssembler, ModelToolSession, NativeHarnessAdapter and recovery
  paths are used. Qwen system-message normalization is identical across arms.

An independent factual probe follows each planning run. It receives the original
arm context plus only detail evidence actually acquired during that run, not the
oracle. It measures evidence accessible after planning, not spontaneous strategic
attention. Raw-source known facts are scored separately from inherently unknown
percentages, remaining payment and monthly stockpile changes. Honest nulls are
not semantic errors.

## Quantitative Results

Totals over six completed runs per arm:

| Measure | Full (A) | Summary (B) | Summary + Detail (C) |
| --- | ---: | ---: | ---: |
| Planning input + output tokens | 264,689 | 244,274 | 302,017 |
| Planning model calls | 18 | 21 | 22 |
| Tool calls | 30 | 26 | 33 |
| Planning elapsed seconds | 1,128.89 | 1,055.63 | 1,468.81 |
| Per-run planning P50 seconds | 186.04 | 177.72 | 237.75 |
| Per-run planning P95 seconds, nearest rank | 252.90 | 210.32 | 282.06 |
| Known facts correctly recalled | 68/74 (91.9%) | 54/74 (73.0%) | 72/74 (97.3%) |
| Incorrect factual-probe values / all probe fields | 6/92 | 0/92 | 0/92 |
| Known facts left unknown | 0 | 20 | 2 |
| Protocol/handle-valid plans | 6/6 | 6/6 | 6/6 |
| Nonempty plans | 4/6 | 4/6 | 4/6 |

Summary reduces planning tokens by 7.7% and planning latency by 6.5% against Full.
Detail increases them by 14.1% and 30.1%, respectively. There is no general cost
win established for Detail. The model usually requests 6-8 fields, often including
large structured job/zone records, and incurs extra turns.

Including the six independent factual-probe calls per arm, total tokens are
315,362 / 279,652 / 358,128 and elapsed seconds are
1,556.34 / 1,417.84 / 1,922.49. Those probes are evaluation overhead, not normal
planning; they are not hidden from the cost accounting.

Seed-level planning tokens and fact recall:

| Seed | Full | Summary | Summary + Detail |
| --- | --- | --- | --- |
| 17 | 115,261; 35/37 | 116,855; 27/37 | 148,961; 35/37 |
| 43 | 149,428; 33/37 | 127,419; 27/37 | 153,056; 37/37 |

Only two seeds and three scenarios were tested. P95 is effectively the maximum
of six observations. These are descriptive results, not statistical evidence of
general superiority or large-empire scalability.

## Autonomous Investigation and Fidelity

In `colonies-17-C`, the model selected Capital (7) and Frontier (9), both showing
idle workforce, and left Established (8) unexpanded. It acquired production,
upkeep, queue, jobs and zone/district evidence. The two unqueried production/upkeep
values remained null in the subsequent probe rather than being guessed.

In `colonies-43-C`, it chose to inspect all three colonies. Thus selectivity is
possible but not consistent across seeds. The test instruction did not name a
preferred colony, prescribe fields, or require a detail call. The other four C
runs also independently queried planet 7. Across all C runs there were nine
successful detail calls and 69 returned metric payloads. An independent comparison
against archived raw JSON verified every value, source hash, snapshot, date and
country identity: zero mismatches.

All normal and anomalous colonies remained represented in the initial summary.
Both B and C correctly used normalized unemployment rather than confusing raw
workforce with estimated population. All six A factual-probe errors were this
raw-versus-normalized unit error. B's 20 missing facts were production/upkeep
details intentionally omitted from its context; C recovered 18 of those through
its own queries. No oracle-selected detail was injected.

## Decision Quality: Remaining Failures

Protocol-valid does not mean economically correct. Manual review of archived
plans found these directly inspectable examples:

| Case(s) | Observation |
| --- | --- |
| colonies-17-A, colonies-43-A, research-17-A | Treat zero free jobs as evidence of full employment despite recorded unemployed workforce. |
| colonies-43-A, queue-17-A, queue-43-A | Assert the recorded queued cost must still be funded, or that the queue will stall, without payment-status evidence. |
| colonies-43-C, queue-43-C | Repeat queue-funding/stall reasoning despite the detail response explicitly retaining unknown payment status. |
| queue-17-B, queue-43-B | Titles call this an empire mineral deficit although the body correctly distinguishes positive empire balance from negative colony profit. |
| queue-17-C | Claims the foundry adds mineral production; no supplied detail establishes that effect. Also extrapolates queued cost into a purchase rationale. |
| research-17-C | Adds unsupported technology effects/tier claims and describes a military-themed research offer as outside Economy scope, although research belongs to Economy. |
| research-43-C | Converts recorded population into approximately 48.6k population without a documented conversion. |

These examples are not a comprehensive semantic-error score or a judge-model
rating. They establish that zero factual-probe errors does not imply zero errors
in the decision narrative. More detail can expose more values for unsupported
inference. No strategy was rewritten and no targets were supplied to make tests
pass.

All arms produced no-action plans for the modified three-colony world, where no
fixed Native offers exist; that is the appropriate safety behavior, not proof of
poor initiative. In recorded cases, all arms selected the observed one-lot mineral
purchase or a current society-research handle. These were proposals only. Their
economic rationale is distinct from handle validity, and no game effect was tested.

## Regression and Cleanup

Offline scope: 172 tests plus 22 subtests passed (194 XML cases), including
economic semantics, mode compatibility, context provenance, Action Recovery,
responsibility isolation and NativePlay regressions. Ruff and scoped diff checks
passed. Additional direct detail tests cover pinned copies, exact snapshot,
unauthorized roles, absent grants, foreign planet, field validation, evidence
handoff and production planner wiring. No role isolation failure was observed;
hostile-role discovery/invocation coverage is deterministic regression, not a
claim of model-based adversarial red teaming.

After all 18 runs, the owned temporary API process was terminated normally. Its
API, engine, tracker and two TP workers were verified absent; port 12501 was no
longer listening. GPUs returned to 21 MiB and 23 MiB. Unrelated llmster on 1234
was left untouched. Cleanup identities and resource evidence are archived.

## Evidence and Reproduction

Repository-relative evidence root:
`.runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/`.

- `economic-detail-run02/`: authoritative completed comparison, 18 case folders
  with raw input/oracle/provenance, requests, responses, tools, validation and plans.
- `economic-detail-run02/analysis.json`: deterministic per-field and aggregate score.
- `economic-detail-run02/detail-evidence-audit.json`: nine-call/69-metric equality audit.
- `economic-detail-run02/cleanup.json`: exact service identities and post-stop state.
- `economic-detail-run02/source/`: source checkpoint used in the experiment.
- `economic-detail-regression01.xml`: successful regression evidence.
- `economic-detail-run01/`: interrupted partial run, retained and excluded from
  all completed-run totals. No completed case existed before interruption.
- `economic-detail-dry01/`: prepared fixed-case inputs.

Experiment scripts live under the adjacent `executor-20261025-01/` directory:
`economic_ab_runner.py`, `economic_detail_suite.py`, `economic_ab_analyze.py`, and
`economic_detail_audit.py`. The first independent detail-audit invocation assumed
a nested state wrapper and failed before producing output. It was corrected to
read the archived raw observation shape; no experiment result was changed.

Model service records are retained on R730 under
`/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/evidence/economic-detail-vllm-20261105-01`.
Do not replay the launch identity or reuse historical Native handles in gameplay.

## Recommended Next Work

Keep the three explicit modes and do not advertise Summary + Detail as a token
optimization yet. The current implementation is useful for evidence completeness
and independent investigation. Before a production default change, test diverse
larger empires and add a bounded decision-evidence evaluation for unsupported
cost/effect assertions. Explore narrower field selection and concise structured
detail representations without suppressing requested facts or preselecting
planets. A separate game-definition evidence source would be needed to validate
building/technology effects; this task did not create one or a research recommender.
