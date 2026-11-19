# Action Error Recovery: Real Model-only A/B and Evidence-led Follow-up

## Outcome

The real Qwen inference run demonstrates successful bounded recovery, including recovery after the ordinary discovery budget ends. It also exposed inadequate query diagnostics and a plan/prose contradiction. Those findings were addressed only after the initial A/B completed, followed by a full eight-case real-model rerun.

The final implementation passed all eight replay cases at the structural, responsibility and fixed-handle validation level. This is **not** proof of strategic reasoning quality or current-game executability. The market explanation still contains economic misconceptions, described below.

## Reproducible Versions

- A: exact Stage 1 implementation used as B in the preceding Stage 1 comparison, including its system-message ordering fix. Reconstructed files were accepted only after matching the previously recorded SHA256 values: planner `000244966bfa311fa00eb53682205905864dd0cbc5df0e79a1dd58f567e15618`, tools `54c296ca6e9d1cc66a42412da5b48cec8d38d7d8a302e6c1e5adef9c70cc6631`.
- B: Action Error Recovery frozen before this experiment. Planner `883b634528d2a30f4419cc2053e6e4a118d8fd21f59a08957257df320af749f5`, tools `8561894a5f0aab51d85b28ff4fd62fff39a22cd4f4e322f97d3a0104e795a4c0`.
- C: B plus the narrow evidence-led query-feedback and finalizer-instruction corrections. Exact source bytes and hashes are retained in `recovery-ab-run02`.

Frozen A/B files are in `recovery-ab-frozen03`. Earlier reconstruction attempts failed their hash checks before running inference; they were not used as baseline data.

## Method

- Existing Qwen3.8-27B-NVFP4, vLLM 0.29.0, `/opt/venvs/py311/bin/python`, TP=2 across RTX 2080 Ti and RTX 3080, context 65,536, `qwen3_xml` tool calling. No Qwopus was launched.
- Same temporary backend argv/environment as the previous successful test. No model startup deadline. No production model configuration was changed.
- Same role prompts, responsibility-filtered capability catalog, snapshots and recorded Native query pages as the preceding A/B. Frozen snapshots are historical; recorded positive handles are test evidence, not reusable live handles.
- Identical sampling in A/B/C: temperature 0.2, top_p 0.95, seed 17, output maximum 2,048, thinking disabled. This output limit differs from the preceding Stage 1 comparison but is identical across this experiment; its costs should not be conflated with that earlier run.
- A/B order alternates by case. C is a later follow-up on the same running server, not randomized concurrently. Unique per-case/arm cache salts isolate cross-case prefix reuse. Latency includes first-shape compilation and host variation; single-sample differences are not statistical significance claims.
- Real RoleModelInvoker, ModelToolSession, NativeHarnessAdapter and PlanBook preparation are used. ReplayService returns only retained query pages. No Native client/socket, Scheduler dispatch or Broker write exists in the test harness.
- Six **controlled injected** cases: analysis-as-action, final-round analysis-as-action, misspelled plan action, `instance_id="n/a"`, nonexistent direct query name, and missing/misnamed query argument. An injected response is explicitly logged as human-controlled, has zero model tokens, and is not counted as a spontaneous model error. Every subsequent repair request is actual inference.
- The late case starts with the ordinary budget exhausted. A therefore makes zero repair model calls before terminating; this is the measured control-flow defect, not a claim that a real A model was unable to reason about the error.
- Two **non-injected** cases: building and market planning from the previous fixed observations. Their generated errors, queries and final plans are genuinely model-authored.
- No full HIMA ensemble, additional seeds or gameplay effects were tested. Unknown/unrecorded query pages remain explicitly unknown.

## Quantitative Results

| Whole eight-case suite | A: Stage 1 | B: Recovery before follow-up | C: final Recovery |
|---|---:|---:|---:|
| Final schema/authority/fixed-handle-valid plans | 5/8 | 8/8 | 8/8 |
| Total tokens | 863,515 | 529,919 | 509,014 |
| Real model requests | 44 | 33 | 32 |
| Tool calls, including rejected injected query attempts | 41 | 28 | 27 |
| Summed inference-loop wall time | 2,626.80 s | 2,020.64 s | 1,951.53 s |

The final implementation used about 41.1% fewer tokens and 25.7% less wall time than A in this suite. C's total improvement over B does not mean each individual query correction became cheaper.

### Controlled Error Cohort

| Six injected cases | A | B | C |
|---|---:|---:|---:|
| Invalid injected operation/query rejected | 6/6 | 6/6 | 6/6 |
| Valid final repair produced | 5/6 | 6/6 | 6/6 |
| Successful repair given at least one real repair request | 5/5 | 6/6 | 6/6 |
| Total tokens | 596,399 | 251,462 | 299,929 |
| Real model requests | 28 | 17 | 19 |
| Wall time | 1,753.70 s | 1,231.08 s | 1,329.63 s |

Error recognition here means an observable validation/tool rejection, not an inferred internal mental state. Model recovery means its subsequent final output removed the error and passed the fixed validators. The typed analysis/unknown-action feedback and actual replacement queries are retained in raw messages.

| Injected case | A real calls / valid | B real calls / valid | C real calls / valid |
|---|---:|---:|---:|
| `assess_economy` | 7 / yes | 1 / yes | 1 / yes |
| Final-round `assess_economy` | 0 / no | 1 / yes | 1 / yes |
| `build_buidling` | 7 / yes | 1 / yes | 1 / yes |
| `instance_id="n/a"` | 2 / yes | 2 / yes | 2 / yes |
| Direct `inspect_native_instnaces` | 7 / yes | 7 / yes | 7 / yes |
| Query `action` instead of `action_type` | 5 / yes | 5 / yes | 7 / yes |

The parameter case cost increased after follow-up: B 54,254 tokens / 190.47 s versus C 101,518 tokens / 297.34 s. The model followed a different building search path. The diagnostic is more accurate, but no per-case efficiency improvement is claimed.

### Non-injected Cohort

| Two original planning cases | A | B | C |
|---|---:|---:|---:|
| Final structural/fixed-evidence validity | 0/2 | 2/2 | 2/2 |
| Total tokens | 267,116 | 278,457 | 209,085 |
| Real model requests | 16 | 16 | 13 |
| Wall time | 873.11 s | 789.55 s | 621.90 s |

A reproduced the original spontaneous construction and market failures. B's dynamic enum changed the generated plans and avoided those formal errors; this is prevention, not two additional observed recoveries. B's market output nevertheless said "Do not transact now" while encoding a market action due immediately. Thus 2/2 structural validity is not 2/2 unqualified decision acceptance.

## Findings and Minimal Follow-up

1. **Plan action recovery works with a real model.** B/C moved the analysis step out of executable tasks, removed its dependency, and chose a real authorized building action. The typo case selected a registered action rather than relying on an automatic alias. No code rewrote the model's intended action or targets.
2. **Invalid handles require evidence.** All three arms queried `research_strategy__inspect_native_instances` and returned an exact observed research offer. The code did not suggest, fuzzy-match or manufacture a handle.
3. **Query-name feedback was incomplete.** A/B returned only `Tool is unavailable in this responsibility scope` for the misspelled query. The real model recovered from visible schemas, but the feedback did not distinguish a recoverable spelling error. C supplies up to three close authorized read-only names, never foreign-role names or writable callables. The model explicitly selected the correct query; there was no auto-dispatch.
4. **Parameter feedback was misleading.** A/B classified a missing `action_type` as `Action is unavailable in this responsibility scope`. C retains the underlying error for provenance but adds `error_kind=query_arguments`, `missing_parameters=[action_type]`, `unrecognized_parameters=[action]`, and only that authorized query's schema. The model corrected its argument key. This is not evidence of Native illegality.
5. **Waiting prose does not suspend a task.** After observing B's market contradiction, only the shared finalizer protocol was clarified: every task executes when due, priority zero is not suspension, and a wait decision must be `tasks=[]`. C subsequently proposed a single explicit transaction rather than an allegedly disabled task. This is one observed correction, not a semantic verifier or a guarantee against future contradictions.
6. **Economic reasoning remains imperfect.** C still treated an already-queued Foundry as an unpaid future mineral requirement and confused colony profit with country balance. Its affordability claim lacked a quoted price even though the recorded Native predicate was positive. The action/handle was valid in the fixed observation, but its strategic explanation is not independently established. No gameplay-quality or full autonomous-campaign acceptance is claimed.

Production changes after the first A/B are limited to `ModelToolSession.query_error_feedback`, consumption of that feedback in the existing tool-error response path, and finalizer protocol wording. Existing permission checks, local validation, Registry ownership, Native Validation, PlanBook/Scheduler/Broker, idempotency and unknown-result reconciliation are unchanged.

## Regression and Cleanup

- 131 tests and 22 subtests passed across Harness, Native Ports and Native Play (16.23 s); Ruff and scoped diff checks passed.
- New regressions verify authorized read-name suggestions, no writable/foreign disclosure, missing/misnamed argument classification, no automatic retry, and wait protocol preservation without rewriting model output.
- All real inference completed before cleanup. The exact temporary API parent received SIGTERM; API, engine, workers and resource tracker exited without a forced kill. GPU usage returned to 21 MiB / 23 MiB, and port 12501 was released.
- No game launch, Native write, date advancement, Qwopus launch, production model reconfiguration, Git push or unrelated service change occurred.

## Evidence Index

Local root: `.runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/`.

- `recovery-ab-frozen03/manifest.json`: exact A/B source provenance.
- `recovery-ab-run01/`: initial A/B, eight paired cases. Each case stores inputs, fixed queries, injected response separately, raw real requests/responses, tool events, validation events and final result.
- `recovery-ab-run02/`: all eight C follow-up cases with frozen final source and identical sampling/fixtures.
- `recovery-ab-metrics01.json`: cohort totals and per-case results; injection and spontaneous cohorts remain separate.
- `recovery-model-regression01.xml`: regression results.
- `recovery-ab-preflight01.json`, `recovery-ab-launch01.json`, `recovery-ab-status01.json`, `recovery-ab-cleanup01.json`: resource and service lifecycle evidence.
- Runner and analysis: `../executor-20261025-01/recovery_ab_runner.py` and `recovery_ab_analyze.py`.

R730 retains service launch/configuration/log/cleanup evidence at `/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/evidence/recovery-ab-vllm-20261104-01/`.
