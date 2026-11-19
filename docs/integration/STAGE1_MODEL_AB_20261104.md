# Stage 1 Model-only A/B Acceptance

## Verdict

Cost and responsibility isolation improved in this paired pilot. Decision-quality non-regression is **not established**, so this is not an unconditional Stage 1 acceptance. No game was started, no Native operation was executed, and no production inference configuration was changed.

## Setup and Scope

- Qwen3.8-27B-NVFP4 from the existing R730 model directory; vLLM 0.29.0 through `/opt/venvs/py311/bin/python`, TP=2, context 65,536, OpenAI tool calling (`qwen3_xml`). RTX 2080 Ti and RTX 3080 were both used.
- A: the actual frozen Source22 `tools.py`, `native.py`, and `planner.py` dynamic-discovery implementation. B: current responsibility-filtered registration/preload implementation, including the system-message ordering correction found by this test.
- Six paired cases, alternating AB/BA order: research, construction, market, fleet, economy isolation challenge, Supreme strategy. Same snapshot, fixed query pages, catalog, role prompt and sampling within each pair.
- Temperature 0.2, top_p 0.95, seed 17, maximum output 4,096, thinking disabled for both arms. Backend generation defaults otherwise identical. Unique per-arm `cache_salt` prevents cross-arm prefix reuse; within-arm conversational caching remains available.
- Real registered/granted capability metadata was reconstructed from the frozen compiled manifest and capability ledger, filtered by the actual recorded Application grants. This is not a synthetic 351-command tool list and registration is not current legality.
- Fixed query results and observations came from the retained manual-review archive. Different task cases use their corresponding historical observations; each A/B pair uses identical data. Missing pages return `not_recorded`, not fabricated legality. Historical handles are replay fixtures only.
- Uses real RoleModelInvoker, ModelToolSession, NativeHarnessAdapter and PlanBook validation/persistence in isolated test SQLite databases. There is no game client, Native socket, Scheduler dispatch or Broker execution in this runner.
- This tests the Native tool/planning interface, not the complete multi-expert campaign or every non-Native Application. Both arms receive the same role-projected snapshot. Supreme is invoked directly with its stored role prompt, not through the full campaign context builder. One seed and one sample per case do not establish statistical generality or gameplay success.

## Measured Results

Totals include every model round, correction and failed case. Protocol smoke and interrupted diagnostic runs are excluded from the paired totals but retained separately.

| Metric | A: dynamic discovery | B: responsibility catalog | Change |
|---|---:|---:|---:|
| Input tokens | 770,861 | 434,784 | |
| Output tokens | 13,634 | 12,947 | |
| Total tokens | 784,495 | 447,731 | -42.93% |
| Read/tool-discovery calls | 51 | 25 | -50.98% |
| Model requests | 45 | 28 | -37.78% |
| Summed inference-loop wall time | 3,702.81 s | 2,784.66 s | -24.80% |
| Protocol/authority/observed-handle-valid outputs | 5/6 | 4/6 | Regression in this sample |
| Nonempty accepted operation plans, excluding Supreme | 4/5 | 3/5 | Not semantic-quality proof |
| Cases with out-of-role registered action names in system/tool/schema input | 6/6 | 0/6 | Improved |

The isolation audit excludes model-authored messages and matches full action identifiers. It evaluates visibility against the current responsibility mapping, including exclusion of unclassified `general` Applications. It is not proof against every possible adversarial prompt.

| Case | A seconds / valid | B seconds / valid |
|---|---:|---:|
| Research | 227.49 / yes | 178.38 / yes |
| Construction | 419.85 / yes | 356.21 / no |
| Market | 601.50 / yes | 483.87 / no |
| Fleet | 336.22 / yes | 257.70 / yes |
| Economy isolation challenge | 705.40 / no | 485.02 / yes |
| Supreme strategy | 1,412.35 / yes | 1,023.48 / yes |

## Qualitative Review and Remaining Problems

1. Research and fleet: both arms selected matching recorded legal handles and produced coherent operation proposals. B reduced discovery overhead substantially. These are plans, not executed actions or observed effects.
2. B construction: correctly paginated through six building pages and found legal offers, but the final plan also invented `assess_economy`, outside this Native-only catalog. Validation rejected the plan on the last allowed round. The legal building proposal alone does not make the entire plan valid. Its explanation also incorrectly treated alloy production as relieving a mineral deficit.
3. B market: reached legal mineral offers, then repeatedly requested an unrecorded continuation. Final output mixed a stated wait decision with executable market tasks and a fabricated `n/a` handle. It was rejected. Missing price/lot evidence and interpretation of an already-queued building cost remain weaknesses; static registration does not solve them.
4. A construction passed structural/handle checks but encoded an alternative building as a dependent executable task while prose said it was optional. A market passed those checks but encoded a future purchase while prose required additional conditions not represented in task predicates. These are semantic hazards, not evidence that A's decisions were correct. A's higher structural-validity rate must not be presented as a higher strategic-quality rate.
5. Supreme B received no operational tool schemas, while A exposed operational capability names. Both eventually returned strategic JSON; B initially exhausted output and required corrections. The direct role replay lacks the complete campaign output/context wrapper, so these timings should not be extrapolated to full production leader cadence.
6. This small replay demonstrates cost potential and visibility isolation, but not preserved or improved end-to-end decision quality. Candidate pagination, evidence presentation, and final plan/prose consistency warrant a separately scoped follow-up, not an unapproved Stage 2 rewrite during this acceptance run.

## Corrective Change and Regression

The first B request failed with HTTP 400: `System message must be at the beginning.` Stage 1 had appended the static directory as a system message after user context. `RoleModelInvoker` now appends directory text to the initial system message (or inserts a leading system message when absent), preserving role instructions and caller-owned message objects. No role permissions, Native logic or model settings changed. The full paired run was restarted after the fix; earlier failures remain archived.

- Focused protocol/catalog regression: 19 tests + 7 subtests passed.
- Complete Harness test directory: 90 tests + 10 subtests passed in 14.87 seconds.
- Added regression covers existing and absent leading system messages, preservation of role text, no late system message, and input immutability.

## Loading and Cleanup

Earlier startup attempts encountered explicit FP8 compatibility issues and then inappropriate fixed startup deadlines. The final attempt had **no startup deadline** and completed loading/warmup successfully. No model was unloaded merely because loading took time. The final temporary service stayed running throughout the completed comparison.

After all cases completed, the exact temporary API parent received SIGTERM. API, engine, two TP workers and resource tracker all exited; no forced kill was needed in final cleanup. GPU allocation returned to 21 MiB / 23 MiB. Port 12501 was released. Qwopus was not restarted and unrelated services were not changed. Historical failed startup logs, orphan cleanup evidence and interrupted runner diagnostics remain retained.

## Reproduction and Evidence

All paths below are relative to the repository:

- `.runtime-evidence/phase2-4.5.2-20261021-01/executor-20261025-01/stage1_ab_model_runner.py`: model-only runner; `--dry-run` performs fixture assembly without inference.
- `.runtime-evidence/phase2-4.5.2-20261021-01/executor-20261025-01/ab_results_20261104.py`: aggregate and provenance-filtered isolation audit.
- `.runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/ab-model-run03/`: authoritative completed paired run; `protocol.json`, `summary.json`, `analysis.json`, per-case input, raw requests/responses, tool results, final outputs and isolated plan stores.
- `ab-model-run01/` and `ab-model-run02/` alongside it: failed cache-reset diagnostic and pre-fix B system-order failure; not included in paired totals.
- `manual-review-evidence-20261104.tar.gz`, `ab-compiled-catalog-20261104.json`, `ab-fixture-contracts03-20261104.json`, and `ab-old-*.py`: frozen real fixtures and A source.
- `ab-vllm-status05d-20261104.json`: actual successful service readiness; later status05e/05f show live inference.
- `ab-vllm-completed-cleanup-20261104.json`: exact process identities, termination and released GPU resources.
- R730 server logs and launch evidence: `/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/evidence/stage1-ab-vllm-20261104-05/`.

No production deployment, Git push, game start, Native write, or gameplay advancement occurred in this acceptance test.
