# Economic Construction Focus and Rule Evidence

Status: implementation, deterministic verification and real-model replay complete. The final model produces one handle-valid conditional construction proposal at substantially lower cost, with one remaining narrative overstatement. No game or Native write is part of this experiment.

## Scope and Root Causes

The current Harness already passes the scoped Supreme Leader guidance to department planning, separately from the Human directive. The economic brief, experts and coordinator did not share an explicit operational construction mandate or a whole-plan construction ceiling. Expert instructions also asked for a new strategic proposal. This encouraged broad re-analysis instead of implementation of inherited priorities.

The historical construction replay contains no Supreme Leader guidance. Its task asks for legal construction opportunities and a base-versus-actual-cost assessment. The experiment preserves that absence rather than inventing a ten-year plan. Production assembly tests separately verify that stored leader guidance reaches the economic brief, all three experts and the coordinator unchanged.

The legacy conversation campaign strategy has decade planning, but it is a different persistence path from the scoped Platform Harness. This change does not silently import another session's legacy strategy, create a new strategic planner, or change review cadence. Supplied long-term and 3-5-year directions are inherited; absent guidance is disclosed and is not made an artificial prerequisite for using the current Human goal.

The original rule fixture omitted `common/inline_scripts`. Building costs and jobs are frequently declared through parameterized inline scripts, so recording the building file alone lost usable evidence. The extractor also missed bare job modifiers in `triggered_planet_modifier`. Finally, unrelated unresolved mechanisms suppressed otherwise independent, literal upkeep vectors.

The first real-model iteration of this repair exposed a further presentation defect: model-authored result projections retained condition identifiers but dropped their dictionary. The model then repeated the same search. Iteration 07 made conditions readable, but repeating the same building predicate on every job-output branch overflowed the sandbox collector when three queries were combined. Its final plan also incorrectly financed two immediate constructions from future income and described alloy production as relief for a mineral deficit. Both iterations are retained and included in the results, not replaced by successful offline tests or called decision-quality passes.

## Implementation

- `src/iag/harness/contracts.py`: configurable `max_construction_tasks_per_plan`, default 3, range 0-16.
- `src/iag/harness/planner.py`: economy-only implementation mandate, inherited strategy, evidence reuse, justified resource/objective selection, combined budget consideration and a whole-plan ceiling. Existing validation/correction handles an excessive task count; no task is silently removed or substituted. Other roles' strategy prompts are unchanged.
- `src/iag/platform/service.py`: passes the ceiling through the existing Harness configuration path.
- `src/iag/applications/native_tools.py`: construction search description explains that objectives compare the same evidence rather than filling a resource/objective grid.
- `src/iag/rules/store.py`: retains parsed effective-file ASTs in the existing RuleIndex and resolves inline files using that load plan.
- `src/iag/rules/inline_facts.py`: bounded literal inline expansion with caller parameters, source-aware variables, dependency provenance, cycle/depth/node limits and unresolved fallbacks. It does not execute scripts.
- `src/iag/rules/semantic_facts.py`: extracts expanded costs, declared multipliers, resource-block conditions and bare triggered job capacity; retains source and parameter dependencies.
- `src/iag/stellaris/execution/construction_search.py`: separates independent upkeep from unrelated unknowns, exposes conditional cost vectors and job input/output operands, compares like-for-like declared capacity and resource vectors, and renders scoped conditions alongside candidates. It computes objective-equivalence feedback from the same verified set without extra Native calls.
- The v2 presentation groups job capacity and building applicability once per job, preserving all ordered output/input branches and their additional conditions. Complete cost vectors replace duplicated operands; incomplete operands remain visible. Explicit declared input/output channels distinguish resource consumption from production. The entire ungrouped evidence stays in the backend.
- `src/iag/harness/tools.py`: retains complete v1/v2 construction evidence in the existing department handoff and keeps both versions outside the old pagination feedback path.
- `src/iag/harness/economic_query.py` and its existing test file: expose the complete small empire-resource field set from its existing variable registry, both in tool guidance and error feedback. This fixes the observed `production`/`upkeep` field-discovery detour without adding fields or permissions.
- `tests/rules/test_construction_inline.py` and `test_construction_search.py`: focused evidence, configuration, role assembly, ceiling, conditional comparison and projection regressions.

No alternate Registry, scheduler, Provider or recommendation service was added. No inference model or production endpoint configuration changed.

## Evidence and Economic Meaning

The original 118 definition files were checked against the same installed game and remained byte-identical. An additional 627 inline-script files were captured from that installation. The strategic-resource definitions were also captured so the model-only replay does not confuse an absent stockpile entry with an absent resource type. These dependency additions are part of the treatment, not claimed to have been present in the old frozen fixture. Engine load correspondence is not newly proven by this static capture.

The recovered definitions include 400-mineral non-nomadic base-cost branches and 2-energy monthly building upkeep for the recorded basic foundry, factory, farm and precinct offers. Other conditional branches retain their own resource and multiplier. A known base branch is not the final charge.

Job capacity operands, job output operands and job inputs are exposed with their predicates. Raw capacity 200 is not converted into 200 staffed jobs or multiplied into guaranteed empire income. Staffing, unit conversion, dynamic modifiers and unresolved scripts remain unknown. `expected_output_delta` remains null where actual incremental income cannot be established.

Comparisons do not add unlike resources. Conditional comparisons require equal job/output/predicate structures and use componentwise costs/upkeep. Conditional groups are not a global utility ranking. Incomparable candidates and incomplete coverage remain explicit. Models may select a justified conditional investment, or wait for a decision-changing gap, without pretending to know exact future income or a global optimum.

`min_input` compares construction vectors first, then upkeep on equal construction vectors. `balanced` keeps capacity growth as a tradeoff when total job inputs are unproved; it does not treat more capacity as free output. These are deterministic comparisons of declared evidence, not fabricated net-income scores.

## Safety and Experimental Boundary

The existing bounded candidate generation, Native IsValid, authority checks, scope-bound instance handles, PlanBook, Scheduler and Broker remain the execution path. The query still has a finite validation budget. Changing an objective does not resolve an unknown effect or prove wider coverage. No cached Native validity is reused across worlds or snapshots.

The real-model replay uses the historical `e2-model-run03/building_cost-17-A` task, state, capability catalog and recorded Native oracle. Only 96 of 498 original positions have recorded checks, with four recorded positive offers. Retaining four positives is not proof of full live candidate coverage. There is no live Native query, write or game process in this experiment.

Inference settings remain Qwen3.8-27B-NVFP4, TP=2, 65,536 context, temperature 0.2, top-p 0.95, seed 17, output ceiling 2,048 and thinking disabled. Ordinary/correction budgets are unchanged. The treatment adds the implementation policy and effective definition dependencies. It does not alter the task or fabricate upper strategy. This is a coordinator planning replay, not a complete live multi-role campaign.

## Verification

Scoped regression after the query-feedback repair: **342 passed, 1 skipped, 34 subtests passed** (`construction-focus-regression12.xml`). The final ranking-boundary correction then passed **44 focused tests** (`construction-focus-regression13.xml`), overlapping that suite. Checks cover stored leader guidance, lossless job-branch grouping, input/output channels, v1/v2 handoff, scope isolation, short-reference mapping, Native rejection/missing evidence and the task ceiling. Earlier fixture assertion failures and corrected runs are retained. New-file Ruff F/I and scoped diff whitespace checks passed; no whole-repository lint pass is claimed.

Model09 source freeze: `.runtime-evidence/construction-focus-20261109-source09.zip` (298 files), SHA-256 `3cf5ea0b6d690ef11c7931feb0749e0c957d89ca4054a7a12ba8e7e93ec2c107`. Earlier freezes remain unchanged. The subsequent ranking-boundary correction changes only production `construction_search.py`; 27 deterministic comparisons prove identical ranking, counts, selection and public projection for the actual frozen offers across all three objectives and limits 1/8/16. Distinct synthetic cost/capacity tradeoffs are covered by regression13, not claimed as real-model samples. See `construction-focus-equivalence09.json`.

The original three-query callback from iteration 07 was replayed through the production Monty sandbox with grouped evidence, using the same 65,536-character collector limit. It now succeeds (`construction-focus-20261109-dry04/dry-replayed-tool-results.json`). No model or Native call was used in that deterministic replay. Serialized JSON byte counts alone are not the collector's runtime allocation measurement; the actual successful sandbox replay is the relevant check.

Raw experiment directories:

- Historical paging: `.runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/e2-model-run03/building_cost-17-A`.
- Previous resource-search baseline: `.runtime-evidence/construction-replay-20261109-model05`.
- Retained unsuccessful iteration: `.runtime-evidence/construction-focus-20261109-model06`.
- Retained oversized-result/bad-budget iteration: `.runtime-evidence/construction-focus-20261109-model07`.
- Retained field-discovery detour: `.runtime-evidence/construction-focus-20261109-model08-resumed`; initial loading records remain in `construction-focus-20261109-model08`.
- Final replay: `.runtime-evidence/construction-focus-20261109-model09`.

The local tool host was interrupted during iteration 08 loading, before its first inference request. Read-only recovery verified the same owned server PID/start/argv, zero prior POST requests, no durable request files and byte-identical production sources against source08. The resumed runner attached to that idle temporary service without restarting it; no inference was replayed. The experiment-only attachment helper and recovery audit are archived separately from the unchanged production freeze.

## Real-Model Results

The same original input file hash is retained in every run. The historical ninth fact-probe request is excluded: this table compares planning requests only. Costs come from actual API usage, not token estimates. Seconds sum inference request elapsed time, excluding model loading and rule initialization. Cache-token counts were not reported by the API and remain unknown; server cache-hit logs are not substituted for API accounting.

| Run | Input tokens | Output tokens | Total | Model requests | Construction queries | Request seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Historical paging A | 141,469 | 1,186 | 142,655 | 8 | 7 pages | 504.27 |
| Previous resource search B | 90,213 | 1,694 | 91,907 | 4 | 21 | 502.23 |
| Iteration 06, retained failure | 213,178 | 2,176 | 215,354 | 8 | 9 | 815.07 |
| Iteration 07, retained failure | 83,386 | 1,896 | 85,282 | 4 | 5 | 526.21 |
| Iteration 08, retained failure | 147,696 | 2,424 | 150,120 | 7 | 3 | 712.63 |
| Final 09 | **45,310** | **812** | **46,122** | **3** | **2** | **243.54** |

Final09 reduces total tokens by **49.82% against the previous resource-search implementation** and **67.67% against historical paging**. The model chooses `minerals/max_output`, then `consumer_goods/balanced`; it does not enumerate a resource/objective matrix or repeat an identical construction query. It makes one additional economic-state query, for three read-only tool calls plus one proposal-only `finalize_plan` call. Cumulative tool-result text retransmitted in model requests falls from 189,676 to 46,394 characters versus the previous resource-search run (historical paging: 160,660).

Raw metrics and all intermediate outcomes are in `.runtime-evidence/construction-focus-20261109-comparison-final02.json`. The preceding derived summaries are retained; their partial failure-feedback callback counters must not be mistaken for complete construction-call counts. Per-query evidence files establish the construction counts in this table.

### Decision Audit

- Historical A returned one handle-valid foundry task with an unsupported mineral-benefit rationale. Previous B waited after 21 queries with unavailable cost/effect evidence.
- Iteration06 waited despite recovered evidence because conditions were poorly presented. Iteration07 proposed two simultaneous 400-mineral base commitments against 409.47 current minerals and misidentified mineral benefit. Iteration08 correctly limited the proposal to one task, but still claimed alloy production would relieve a mineral deficit, and used extra calls discovering economic query fields. These are not quality passes.
- Final09 proposes **one Factory I**, colony 0 / zone 2, using the returned `consumer_goods/balanced` handle. The original instance is `2102236b3e864ea3a4c2345501b8074f`. PlanBook preparation accepts its structure and recorded evidence mapping; the configured ceiling is three, not a required quantity.
- The proposal distinguishes positive empire balances from negative colony consumer-goods profit, identifies the factory's consumer-goods channel, cites the 400-mineral non-nomadic base branch and 2-energy building upkeep, and limits the commitment against 409.4719 current minerals. It preserves uncertainty about final charge, staffing, triggers and actual income. The branch's live applicability and final charge are not newly proven by this experiment.
- **Residual model error:** the final strategy summary calls consumer goods the *only* observed negative colony channel. The recorded mineral profit is also negative (-9.04658 versus consumer goods -2.11389). The selection rationale is improved, but this narrative overstatement prevents a claim of flawless factual reasoning. The raw plan is preserved without rewriting it.

The two selected resource searches return three of the four historically positive offers. The fourth is the foundry, whose resolved declared output channel is alloys rather than minerals or consumer goods; it is excluded by the chosen target, not marked illegal. The retained offline alloys query still returns it. This is intent filtering, not proof that all 498 positions have been examined or that no unknown better candidate exists. See `.runtime-evidence/construction-focus-decision09.json` for the identity, cost and negative-profit audit.

## Limits and Completion

This is one fixed-seed historical task with test-guided iterations, not an independent multi-seed generalization benchmark or a live HIMA campaign. It demonstrates reduced mechanical discovery, usable rule evidence and a bounded proposal; it does not prove strategic optimality, current final prices, future income or execution effects. No existing strategic history was deleted or rewritten. No production deployment, game launch, Native write, commit or push occurred.

All temporary inference processes were stopped. Independent read-only verification at **2026-11-09 21:48:29 America/Los_Angeles** (2026-11-10 05:48:29 UTC) found no temporary inference workers or listener on port 12501, and all recorded owned parent identities absent. GPU use returned to 14 MiB / 857 MiB; the unrelated service using the latter GPU allocation was left untouched. The first iteration08 cleanup audit captured shutdown still in progress; its second audit confirms completion. See `construction-model09-cleanup-independent.json` under the existing supervised evidence directory.

The next useful validation is independent seeds and additional frozen economies with supplied upper strategy, including thin budgets and conflicting job-input costs. The current known semantic weakness is model overgeneralization of scoped economic facts, not missing construction pagination or an inability to map a returned candidate into a plan.

## Reproduction and Source State

Local branch `main`, HEAD `9b8a91dd3d9e118c869fb94c83eed2056da53885`, with the existing dirty worktree preserved. No new commit was made. The final acceptance archive includes current source, earlier freezes, raw baselines/iterations, rules, tests and the report. The partial delta audit explicitly marks files absent from the selective pre-task source archive; absence there is not represented as a newly created source file.

Use a fresh output and remote deployment directory for a new model-only reproduction, never the recorded run names:

```powershell
$env:PYTHONPATH='src;services/stellaris_native_runtime/tools'
python .runtime-evidence/phase2-4.5.2-20261021-01/executor-20261025-01/construction_model_replay_20261109.py --output .runtime-evidence/construction-focus-new-run --remote-deployment /media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/evidence/construction-ab-new-run --rules-root .runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/construction-definitions-20261109-02 --construction-limit 3
```

The runner prompts for SSH credentials without storing them, starts only the temporary inference server, uses frozen read callbacks, and cleans up its owned model processes in `finally`. Preserve failure outputs and independently confirm cleanup if the local host is interrupted. The interrupted iteration08 was recovered only after proving that no first request had been issued; that special case is not a general inference replay mechanism.
