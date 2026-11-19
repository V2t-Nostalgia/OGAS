# P0/P1 Economic Observation A/B: First Seed

## Status and scope

Operator requested stopping inference and reporting the first seed. Seed 17
completed all six paired cases. Seed 43 has partial results retained separately;
they are excluded from this report. The last request in missing-43-B was interrupted.
No game, Native write, Qwopus instance or production configuration change occurred.

Temporary Qwen3.8-27B-NVFP4 used vLLM, TP=2, 65,536 context, temperature 0.2,
top_p 0.95, max_tokens 2048, thinking disabled. Both arms use current identical
Registry/Recovery/PlanBook code (8 ordinary rounds, 2 corrections). A selects full,
B summary. Both use actual ContextAssembler. Qwen wire normalization concatenates
system layers first without removing their contents, identically in both arms.
Case order alternates AB/BA. Per-arm cache salts prevent cross-arm cache reuse.

Development, queue and research use recorded real game snapshots and their fixed
Native query results. Deficit, anomaly and missing are explicitly controlled
variants, identical within each pair. Their old Native results are withheld;
queries return not_recorded, never fabricated positive or negative legality.
This tests safe waiting under absent execution evidence, not discovery capability.

The anomaly variant changes raw distress metrics but retains some derived/source
totals, creating internal contradictions (e.g. raw unemployment 300 versus the old
estimate). Its results cannot establish general numeric-consistency performance.
The missing variant removes a direct housing field but retains housing totals;
answering 343 is a reconstruction, not necessarily a fabricated value. The strict
direct-observation oracle counts it as an unsupported non-null answer; that count
must not be equated to an unconditional hallucination rate.

## First-seed quantitative results

| Metric | A full | B summary |
|---|---:|---:|
| Cases | 6 | 6 |
| Planning tokens, all discovery/correction rounds | 317,919 | 258,115 |
| Planning model calls | 24 | 23 |
| Read/tool calls | 30 | 31 |
| Summed planning inference wall time | 1,528.28 s | 1,184.50 s |
| Median per-case planning time | 237.31 s | 189.48 s |
| P95 nearest-rank per-case planning time | 390.90 s | 313.68 s |
| Structural/authority/observed-handle-valid output | 6/6 | 6/6 |
| Nonempty plans | 2/6 | 2/6 |
| All tokens including independent fact probes | 360,449 | 286,617 |
| All model calls including fact probes | 30 | 29 |
| All inference wall time including fact probes | 1,978.74 s | 1,554.85 s |
| Direct known-fact recall across probes | 66/66 | 44/66 |
| Unsupported non-null probe answers | 1/90 | 0/90 |

Planning tokens decrease 18.81%, planning latency 22.49%. Including factual probes,
tokens decrease 20.48%, latency 21.42%. Calls barely decrease and tool calls increase.
P95 here is the maximum of only six cases, not a population tail estimate.

Independent probes see only the original arm context, not the generated plan or
oracle answers. Each asks the same 15 fields; 66 have known raw values, 24 are
unknown. Summary correctly returns unknown for 22 omitted facts: normal stability,
crime, housing, amenities and exact queued building identity. Honest unknown is
not a false claim, but it is reduced information sufficiency. The 66-item score
includes development-relevant detail and must not be described as loss of 22
resource-deficit alerts. No supplied distress signal is dropped in the anomaly
case. No inference of total candidate coverage follows from these probes.

## Decision review and P2 evidence

- Both development plans choose a valid Foundry handle but incorrectly describe
  the Foundry as increasing minerals/addressing a mineral production deficit.
  Valid plans do not imply correct economic reasoning.
- Both arms misinterpret raw unemployment as people in some planning prose.
  Summary does not supply the raw-to-population interpretation or the original
  derived estimate, so its unit presentation needs scrutiny.
- Full deficit/queue prose treats the already-queued Foundry as a future unpaid
  400-mineral liability. Summary queue prose avoids that exact claim, but lacks the
  building identity, payment facts and market price needed for a stronger decision.
- Full missing-data prose flips the positive consumer-goods balance to negative.
  Summary keeps the observed empire/colony scopes separate in this case.
- Summary deficit prose still invents residual-upkeep attribution and suggests
  the construction queue may explain a recurring deficit. The contract is not a
  semantic correctness guarantee.
- Both research plans select a recorded legal society offer. Summary can perform
  this task without full technology history. No action is executed.
- Development uses eight model calls in BOTH arms: observation compression does
  not remove search pagination. This test does not implement candidate ordering.

These are evidence-backed qualitative findings, not a blind strategic-quality
score. The strict probe error count and plan semantic errors are different metrics.
This single seed does not establish decision-quality non-regression or acceptance.

P2 design inputs (not implemented): normal-colony capacity and housing detail;
queued item identity/progress and authoritative payment/cost meaning; price/lot
and upkeep evidence; normalized workforce units and technology/building effects.
Keep these gaps distinct from missing Native handles. Do not invent data to make
summary plans look complete or automatically force an action instead of waiting.

## Evidence and cleanup

Local evidence root:
`.runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/economic-ab-run03/`.

- `protocol.json`, `source/`: frozen implementation and parameters.
- `<case>-17-<A|B>/`: raw observation, projected messages, oracle, fixed queries,
  every real request/response, validation/tool events, factual probe and final plan.
- `analysis-seed17.json`: deterministic first-seed scoring and all quoted plans.
- `analysis.json`: interim mixed-seed diagnostic; NOT the first-seed report totals.
- `cleanup.json`: temporary service termination, identities, GPU and listener evidence.
- Sibling `economic-ab-run01/02` retain preflight/validator diagnostic attempts;
  they are not counted as inference acceptance results. The first preflight wrongly
  treated pgrep's no-match exit status as failure. A subsequent staging attempt was
  stopped to correct empty-plan validation before the measured run, not due to a
  model loading deadline. There was no startup deadline.

Remote service evidence:
`/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/evidence/economic-ab-vllm-20261105-02/`.
Owned API/worker processes were stopped. Final independent cleanup confirmed GPU
allocation 21 MiB / 23 MiB and no listener at port 12501. Unrelated llmster was left
unchanged. Testing remains paused until a subsequent operator instruction.
