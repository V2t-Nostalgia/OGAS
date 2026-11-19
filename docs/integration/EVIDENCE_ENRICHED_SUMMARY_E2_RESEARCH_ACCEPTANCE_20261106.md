# E2 Research Model-only Acceptance and Context Diagnosis

## Outcome

The outstanding single-seed research matrix is complete. Six new samples were
run; eleven previously complete samples were not repeated. The interrupted
research-cost C sample was recovered from its persisted plan, requests and remote
response without another model call. Its missing factual-probe client latency
remains null. The full pilot now contains 18 samples: six goals, three arms,
seed 17, two archived snapshots. The nine research samples use one snapshot.

E2 improves factual recall, but does not yet demonstrate reliable evidence-grounded
plan reasoning or lower overall cost. Keep it opt-in. Completion of this test
matrix is not a claim that the broader multi-seed promotion criteria passed.

No production source/configuration was changed in this continuation. Changes were
limited to experiment recovery, scoring, context audits and this report. No game,
Qwopus instance, Native write, Scheduler dispatch or Broker submission occurred.
The temporary Qwen service has been stopped and its resources verified released.

## Controlled Setup

- Model: local Qwen3.8-27B-NVFP4, vLLM, tensor parallel 2, context 65,536.
- Same temperature 0.2, top-p 0.95, seed 17, output ceiling 2,048, thinking disabled.
- Same Economy role, capability catalog, Action Recovery, eight ordinary rounds,
  immutable observations, recorded Native pages and isolated PlanBook validation.
- A: Full. B: Evidence Summary. C: Evidence Summary plus E2.
- Costs include all planning/discovery/correction calls. Independent factual
  probes are reported separately. Wall time includes client/transport overhead.
- Harness source hashes and inference argv match the prior run. Removing only
  C's candidate_evidence reproduces the exact A/B pages. Per-case raw observations
  and system prompts match across arms. No production default changed.

Evidence root: `.runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/`.
Retained runs are `e2-model-run03`, `e2-recovered`, and `e2-model-run05`.
`e2-model-run05/acceptance-integrity.json` verifies the 18 unique sample identities,
the six-sample continuation, unchanged baselines, and all 18 planning input-token
totals against the actual remote requests and response usage.

### Scoring Correction

The historical research Oracle incorrectly hardcoded candidate_domain_complete
to false. The actual archived start_research page has domain_complete=true,
native_domain truncation=false, and next_offset=null. No model received Oracle
values; this error affected scoring only. Original input.json files and old scores
remain untouched. The analyzer now records an explicit source-hashed correction.

Consequently, the previously reported research-cost A/B recall of 4/8 was wrong:
both are 5/8. The recovered C answer is 8/8. This is not a new inference result.
Building scores are unchanged. Completeness refers to the recorded query domain,
not all possible commands or every future game state.

## Research Results

Means per sample; three goals per arm: cost, effects and conditions.

| Metric | Full A | Evidence Summary B | Evidence Summary + E2 C |
| --- | ---: | ---: | ---: |
| Planning input tokens | 32,273 | 33,921 | 47,521 |
| Planning output tokens | 883 | 920 | 873 |
| Total planning tokens | 33,156 | 34,841 | 48,394 |
| Planning wall seconds | 280.57 | 377.39 | 335.38 |
| Planning model calls | 2.33 | 2.67 | 2.67 |
| Read-tool calls | 2.00 | 1.67 | 1.67 |
| Contract-valid, nonempty, offered-handle plans | 3/3 | 3/3 | 3/3 |
| Known-fact recall | 15/24 (62.5%) | 15/24 (62.5%) | 24/24 (100%) |
| False assertions for probe-unknown quantities | 0/12 | 0/12 | 0/12 |
| Plans with unsupported/conflicting mechanism rationale | 3/3 | 3/3 | 3/3 |

All nine plans chose the same observed society_1 handle. This establishes neither
optimality nor an execution effect. E2 versus B increases planning tokens by
38.9%; calls are unchanged. Its measured planning wall time is 11.1% lower in this
small subset, so more tokens did NOT uniformly mean more wall time. Runs occurred
at different times, with different model output/correction behavior; this is not
evidence of a stable latency improvement.

Each factual probe adds one call. Mean probe tokens are A 13,732, B 12,634,
C 21,554. Mean probe wall time is A 92.62 seconds (3 samples), B 90.62 (3),
C 140.40 (2 measured; the recovered sample's latency is missing). Do not substitute
zero or infer that missing duration from file modification times.

Including probe tokens, totals are A 46,888, B 47,475, C 69,948 per sample.
Probe overhead is not a production planning cost.

### Combined Building and Research Pilot

The complete 18-sample single-seed pilot has mean planning tokens A 95,118,
B 91,180, C 130,702; mean planning wall time 498.16, 656.80, 683.68 seconds.
Known-fact recall is 30/42, 30/42, 42/42 respectively. All arms have 6/6 accepted
nonempty plans, but all six rationales in each arm contain at least one unsupported
or conflicting mechanism assertion under the manual grounding review. E2 versus
B raises planning tokens 43.3% and measured wall time 4.1% overall.

These six goals share two worlds and one seed. They are not six independent world
samples, and the manual rationale audit is not blinded statistical adjudication.
The original broader multi-seed/non-regression proposal remains unestablished.

## Why Token Cost Increased

This diagnosis uses the exact deployed tokenizer on actual persisted wire text,
not a characters-per-token estimate. Chat/template/schema overhead is separate
from standalone content measurements. All measured planning usage totals match
the model server records.

1. **The dictionary is audit-shaped, not compact enough for decisions.** The
   research page's nine facts occupy 8,180 standalone tokens: definition bundles
   2,203, facts 2,362, metric definitions 1,005, sources 1,844, instance bindings
   663, plus envelope/keys. Component token boundaries mean these are not an exact
   additive partition. Binding metadata alone contributes 911 tokens inside the
   definition bundles; unresolved scripts contribute another 492.
2. **Source-specific fields defeat semantic deduplication.** Nine metric-definition
   entries reduce to four semantic definitions when only source_path is removed.
   The source path already has an evidence role; embedding it in metric identity
   prevents sharing otherwise equal definitions. No fields were removed in the
   evaluated production response.
3. **Opaque hashes are expensive.** Replacing only 64-hex digests with consistent
   short aliases in an offline serialization counterfactual reduces this E2
   bundle by 4,606 tokens, from 8,180 to 3,574 (56.3%). This preserves the references
   within that serialized object, but alias resolution and model behavior have
   NOT been implemented/tested. Instance IDs are not part of this counterfactual.
4. **Existing conversation history resends the bundle.** In actual C research
   planning requests, E2 adds 8,184 content tokens for cost and 16,368 each for
   effects/conditions because the same tool evidence is carried into subsequent
   finalization/correction requests. There were no identical E2 bundle copies
   within a single request in this audit. The repetition is across requests and
   pages, not a demonstrated duplicate-insertion bug.
5. **Added facts do not automatically reduce calls.** C and B both average 2.67
   planning calls and 1.67 read-tool calls. C's effects plan misspelled objective
   as objecive, triggering the existing bounded correction. The corrected request
   legitimately retained its evidence. Discarding that evidence to save tokens
   would undermine recovery.

For the earlier building C samples, the direct E2 additions across planning
requests are 60,641, 83,929 and 60,641 content tokens. Thus large page evidence
carried across a multi-page conversation explains much of the growth; an expensive
new backend calculation is not required to explain it. The prior deterministic
backend timing remains separate from this frozen-response experiment.

## Why Grounding Still Fails

The model demonstrably reads E2: C correctly reproduces costs 1000/1500/1000,
command_limit_add=20 and logistic_growth_mult=0.1, and explicitly says declarations
are not currently applied benefits. Nevertheless its selection rationale invents
or overgeneralizes relationships. Factual recall and causal reasoning diverge.

- **Diagnostic/identity confusion.** A calls tech_society_1 "Scientific Method".
  In the actual native_reason, Scientific Method is the satisfied prerequisite
  diagnostic. E2 links the prerequisite to tech_basic_science_lab_1. B's conditions
  plan goes further and says that prerequisite is currently being researched,
  although its own context identifies active physics as tech_administrative_ai.
- **Missing outgoing relationships are filled with prior beliefs.** C's effects
  task asserts "unlock the tier-1 society tech tree". The offered facts include
  incoming prerequisites, not a verified reverse-unlock graph or the claimed
  empire benefit. The captured source has a society_2 prerequisite reference, but
  that does not establish the claimed general tree unlock. A/B similarly invent
  lab unlocks, cost rankings, or a later tier for Genome Mapping.
- **Boolean conditions lose exceptions in prose.** C says Genome Mapping
  "potential requires non-machine empire". The supplied expression is actually
  OR(non-machine, assimilator civic, servitor civic, guided-sapience civic).
  This is a directly evidenced conditional misstatement, not merely a subjective
  strategic preference.
- **Unknown lifecycle rules are asserted anyway.** B/C assert that stopping
  research forfeits progress; the replay returned not_recorded for that query,
  and no progress-retention rule was supplied. No cancellation experiment occurred.
- **Plan validation is intentionally structural/operational.** Existing checks
  verify schemas, grants and returned handles, not arbitrary causal prose in
  objective/strategy_summary. A valid plan cannot be used as a semantic score.

These observations do not prove that presentation alone causes every error or that
a different model would solve them. They establish concrete presentation gaps and
actual unsupported assertions. A new controlled ablation is needed to measure any
proposed remedy. The factual probe's zero unknown-value errors do not negate the
errors in the plan narrative.

## Minimal Next Changes

Recommended order, not changes made in this continuation:

1. **Compact the existing response projection.** Keep full canonical DecisionFact,
   hashes and provenance in the persisted evidence. Use page-scoped short fact,
   source-file and binding aliases in the model view; share metric definitions
   independently of per-fact source paths. Provide the known decision values
   directly, not a requirement to query them individually. Round-trip tests must
   reconstruct the original facts, and executable instance IDs must stay unchanged.
2. **Present facts as candidate-attached comparisons.** Put declared base cost,
   declared operands, explicit contextual unknowns and coverage beside the candidate
   they describe. Label native_reason as a validation diagnostic, never a candidate
   name. When localization is unproven, use the real technology ID rather than
   deriving a name from its prerequisites. This is formatting of existing evidence,
   not a new rule inference or candidate ranking service.
3. **Render supported conditions losslessly and mark missing relationships.**
   Preserve OR/AND and all exceptions in a compact readable tree. Distinguish
   incoming prerequisites from outgoing unlocks; show the latter as unextracted
   until proven. Do not evaluate applicability or invent reverse effects. Large
   unsupported script bodies can remain in raw evidence with a short explicit
   unresolved entry in the default view.
4. **Add a narrow evidence-grounding instruction before adding infrastructure.**
   Ask the model to tie factual cost/effect/prerequisite claims in its existing
   rationale to returned evidence references, and label unsupported beliefs as
   hypotheses rather than game rules. Keep strategic preference and target choice
   autonomous. This is not a guarantee or a generic prose validator; test its
   effect with the same frozen cases before changing defaults.

Do not delete native validation fields, silently rewrite plans, change authority,
increase candidate pruning, introduce RAG or a second model, or remove correction
evidence merely to lower Token totals. Start with presentation-only aliasing and
lossless condition labels; measure quality as well as size before addressing
cross-round evidence compaction or broader rule expansion.

## Evidence and Cleanup

- `e2-model-run05/research-final-score.json`: nine research samples, corrected
  Oracle, per-case plans/probes/costs and explicit latency coverage.
- `e2-model-run05/all-final-score.json`: all 18 unique samples.
- `e2-model-run05/research-rationale-audit.json`: quotes, classifications and
  evidence references for every research plan; building audit remains in run03.
- `e2-model-run05/token-audit02.json`, `token-summary02.json`: read-only exact
  tokenizer attribution. Tokenizer SHA256:
  `06b9509352d2af50381ab2247e083b80d32d5c0aba91c272ca9ff729b6a0e523`.
- `e2-recovered/research_cost-17-C/result.json`: recovery provenance and source
  hashes; the missing probe latency is null. Historical files were not edited.
- `e2-model-run05/acceptance-integrity.json`: frozen-input, no-repeat and raw
  planning-usage checks, including unchanged inference argv and Harness sources.
- `e2-model-run05/cleanup.json`: owned API server PID 621855 and all four child
  processes exited; port 12501 absent. GPU usage returned to 21 MiB on 2080 Ti and
  23 MiB on 3080. Unrelated services were not stopped.

The attempted local tokenizer download was interrupted because SFTP transfer was
slow; its partial file is retained and was NOT used. Token counts were computed
read-only on the server with its complete tokenizer. No model generation was
used for token attribution, recovery, scoring or manual evidence auditing.
