# Evidence-enriched Summary E2: Native Candidate Evidence

Follow-up: [Research acceptance and context diagnosis](EVIDENCE_ENRICHED_SUMMARY_E2_RESEARCH_ACCEPTANCE_20261106.md)
completes the outstanding single-seed research matrix without repeating completed
samples and corrects the historical research-domain Oracle. The interrupted-run
status and research 4/8 figures below describe the earlier checkpoint, not the
final result. Original experiment records remain preserved.

## Scope and Status

E2 adds presentation evidence to already authorized building and research offers.
It does not create, rank, validate, execute, or alter an offer. Production defaults
remain unchanged. No game, Qwopus instance, or Native write was started for this work.

Deterministic implementation and source audit are complete. The real three-arm
model-only evaluation was interrupted: nine fully paired building samples and
two additional research samples completed. Research acceptance remains incomplete.
The temporary inference service has been stopped and resource release verified.
The measured pilot improves factual availability, but does not demonstrate better
plan reasoning or lower overall cost. This is not full E2 model acceptance.

## Implementation

- `rules/semantic_facts.py` compiles exact effective RuleIndex ASTs into the existing
  E0 DecisionFact contract. It preserves ordered prerequisite expressions,
  conditional scopes, literal resource quantities, base research cost, construction
  duration, and modifier operands. Unsupported expressions remain unresolved.
- RuleIndex retains parser-produced file-local and global variable declarations.
  Only an unambiguous literal declaration is resolved. Same-layer ambiguity,
  expressions, missing variables, and non-finite values do not become numbers.
- `rules/service.py::definition_facts` exposes compilation through the existing
  shared RuleService. No second Registry, parser, or rules database is introduced.
- `execution/candidate_evidence.py` attaches a page-level `candidate_evidence`
  dictionary after authorization and validation. Exact reviewed parameter witness
  mappings support `build_building` / `ordinary_new_building` and
  `start_research` / `research_state`; action-name similarity is not used.
- Each instance references one definition bundle. Facts, metric definitions, and
  source references are shared within the page; `expand_fact` reconstructs E0
  DecisionFact values and content-derived identities for independent auditing.
- `NativePlayService._instance_result` attaches the bundle after the existing gap
  ledger records the original response hash. Stored canonical offers and Broker
  payloads are unchanged. Application tools and NativeHarnessAdapter consume the
  same response path.
- Existing Harness read-evidence handoff retains the attachment for downstream
  coordinators instead of replacing it with a model-authored brief.

## Source and State Semantics

Definition facts mean declarations in the pinned configured source package.
They are not current engine-adjusted charges, staffed job counts, completion ETAs,
or realized empire effects. All supported literals retain `definition_only`
applicability unless their source is in conflict; this stage does not evaluate
conditional activation or promote declarations to observed effects.

The enricher checks agreement between the candidate witness, native validation,
decision frame and SourceSnapshot: world, Runtime instance, date, idle sequence,
Country and stable frame. Optional operator-recorded build, SDK, snapshot and
frame hashes must match when provided. A conflicting native/frame binding
withholds semantic facts without removing the legal offer.

RuleSourceBinding retains game version, package/AST fingerprints, source hashes,
override evidence and parse failures. A known package/version conflict withholds
values from the presentation bundle. Missing correspondence remains explicitly
unknown; matching recorded identity is not proof that the engine loaded it.
No WorldSnapshot/native join is inferred merely from a shared game date.

Platform composition resolves its existing RuleService once per page, so a rules
configuration change cannot leave the Native service holding a closed old index.
Known source/configuration failures return explicit unknown evidence while
preserving the original candidate page.

## Opt-in and Rollback

The trusted NativeBinding `config` accepts `candidate_evidence_enabled: true`.
PlatformService supplies its existing lazy `rules()` factory. Optional
`candidate_evidence_binding` pins `rule_package_fingerprint`, `game_version`,
`native_build`, `native_sdk`, `snapshot_sha256`, and `decision_frame_sha256`.
The latter two hash the exact native offer SourceSnapshot and decision frame,
not the complete WorldSnapshot. Never fill missing pins with guessed identities.

Caller-owned services can instead receive `NativePlayService(...,
evidence_enricher=CandidateEvidenceEnricher(rule_service))`. Both Application and
Harness consumers of that service receive identical attachments. No global rule
search or cross-department tool is added. Disabling the flag/removing the injected
enricher restores the original response; no historical record needs rewriting.

## Deterministic Evidence

Evidence root:
`.runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/`.

- `e2-definitions.tar.gz`: 118 read-only captured installation files, SHA256
  `6a73cbd2c82e4352b3a02a46c67083e9832748b7d19cc7a078cbd5acec4736e5`.
  Launcher metadata identifies 4.5.2. This is a source subset, not a proof of the
  original engine's complete enabled Mod/load-order package.
- `e2-audit-20261106-03/`: seven actual archived Native pages, four building
  definitions, three technologies, 32 facts. All executable fields and pagination
  compare equal after removing the new attachment. Source hashes and reconstructed
  E0 fact IDs match. CWTools reported zero parse errors for this package.
- `e2-reproducibility-20261106-02.json`: current compiler output matches the frozen
  experimental pages; every known numeric fact independently matches its cited
  raw source line, including variable declarations. Constraint syntax is sourced;
  its runtime truth is not claimed.
- `.runtime-evidence/e2-regression-final02-20261106.xml`: 1008 tests and 272 subtests
  passed, two skips, one deselection. The excluded Bridge save-discovery test was
  first run and failed with 263 saves instead of one, reproducing the pre-existing
  unrelated environment-dependent failure. No Bridge fix was included.
- Focused tests cover deduplication, E0 reconstruction, missing/ambiguous values,
  rule and frame conflicts, unchanged offers, shared Application/Harness behavior,
  Supreme/Military/Diplomacy isolation, evidence handoff, and RuleService rebinding.

Initial audit helper path errors and the initial role-isolation test's incorrect
exception expectation were corrected; they are not evidence of passing tests.

## Model-only Protocol

Qwen3.8-27B-NVFP4, TP=2, 65536 context, temperature 0.2, top-p 0.95,
2048 output tokens, thinking disabled. Same role, capability catalog, action
recovery, immutable observations and recorded Native query pages in all arms:

- A: Full observation.
- B: E1 Evidence Summary.
- C: E1 Evidence Summary plus E2 candidate attachments.

All arms retain the same Model-directed Query tools. Six task goals cover building
cost, jobs, constraints, research cost, effects and prerequisites. These are six
goals over two archived game snapshots, not six independently sampled worlds.
Order rotates ABC/BCA/CAB; per-arm cache salts prevent cross-arm prefix reuse.
The runner originally scheduled five seeds (17, 43, 71, 101, 137). After observing
11-24 minutes per sample, the operational scope was reduced to the complete first
balanced seed block (17): 18 samples, all six goals in all three arms. This change
was recorded before completing that block, not as a statistical early-stopping
rule. Results are a single-seed pilot; stochastic robustness is unmeasured.
The local driver subsequently disappeared during an interrupted wait, after 11
complete samples. A continuation was prepared to skip completed samples, but was
interrupted before authentication; it ran no inference. No completed samples were
rerun. The partial twelfth sample's durable remote factual-probe response was
recovered, but its lost local timing/event summary was not fabricated. It is not
included in paired comparisons. The planned 18-sample block was not completed.

Plans use production Harness/Registry/Recovery and isolated PlanBook validation.
No Scheduler dispatch, Broker submission, game process or Native socket exists in
the experiment. A valid wait plan is distinct from a nonempty offered-handle plan.
An independent post-plan factual probe uses only the arm's context and actual
read results, not the generated plan or oracle answers. Planning and probe costs
are reported separately. Protocol validity alone is not decision quality.

`e2-model-run01` is excluded: the original snapshot session ID did not match the
isolated replay service namespace, hiding all capabilities. Its calls and cleanup
remain retained. The fixture now normalizes only the replay namespace/Country
representation, records original identity, and asserts authorized actions and
instance-query schemas before any model request.

`e2-model-run02` produced no model sample: SSH failed during loading and the
original startup health reader aborted. Cleanup verified no owned live process
and GPU memory returned to 21/23 MiB. Read-only startup recovery was corrected;
launch mutations are not automatically replayed. `e2-model-run03` is the valid run.

## Measured Pilot Results

Only complete ABC pairs enter this table: three building goals, one seed, one
underlying building snapshot, nine model runs. Means are per plan, including all
discovery and correction calls; Token means input plus output. These are real
Qwen calls, not mock results. They do not measure gameplay effects.

| Metric | Full (A) | Evidence Summary (B) | Evidence Summary + E2 (C) |
| --- | ---: | ---: | ---: |
| Planning tokens | 157,080 | 147,519 | 213,011 |
| Planning wall time, seconds | 715.76 | 936.21 | 1,031.98 |
| Planning model calls | 8.33 | 8.33 | 8.00 |
| Tool calls | 10.00 | 9.33 | 10.33 |
| Accepted nonempty offered-handle plans | 3/3 | 3/3 | 3/3 |
| Known-fact probe recall | 15/18 (83.3%) | 15/18 (83.3%) | 18/18 (100%) |
| Probe assertions for unknown quantities | 0/15 | 0/15 | 0/15 |
| Plans with unsupported/inconsistent rationale | 3/3 | 3/3 | 3/3 |

The independent factual probe adds one model call per sample. Its mean Token and
time costs are A: 24,092 / 148.88 seconds; B: 23,238 / 190.04 seconds; C: 43,461 /
336.12 seconds. Combined planning-plus-probe totals are approximately 181,172,
170,756 and 256,471 tokens respectively. Probe cost is an evaluation cost, not
normal gameplay planning cost.

E2 versus B increases planning tokens by 44.4% and measured planning time by 10.2%.
The larger payload and repeated page reads dominate; the shared dictionaries
deduplicate within a page, not across the entire conversation. This small pilot
does not support latency generalization or stochastic quality claims.

The zero unknown-value errors in the narrow factual probe do NOT mean the plans
were free of mechanism errors. Manual examination of all nine final rationales
found unsupported claims in every arm. Examples include the claim that a foundry
directly produces minerals to repair a mineral deficit, inferred building prices
from other candidates' rejection messages, and exhaustive opportunity conclusions
from incomplete pages. C correctly reported declared upkeep and build time but
still asserted a 191-mineral cost despite explicitly unresolved cost evidence.
This is a source-grounding failure, distinct from structural PlanBook validity.

Evidence is `e2-model-run03/paired-results.json` and
`plan-rationale-audit.json`, with each original request, response, fixed page,
observation, plan and validation record retained in its sample directory.
The additional research-cost A/B samples both produced valid plans and recalled
4/8 known probe facts, but are excluded from the table because C's complete
measurement record is missing. Research-effects and research-conditions model
tests remain outstanding. The recovered C probe is supplementary raw evidence,
not a reconstructed full result.

## Backend Cost and Cleanup

`e2-cost-audit-20261106.json` measures 30 deterministic repeats per frozen page on
the local Windows/Python 3.13 host: source-subset RuleIndex build 9.34 seconds;
cached positive-page enrichment means 1.71-3.97 ms, maximum 5.80 ms. This is
separate from model latency: the model experiment replays frozen query responses.
Representative compact JSON character sizes grow from 7,544 to 17,845 for a
building page and from 13,374 to 31,364 for the research page. The representation
is shared but still too verbose to claim an overall cost optimization.

`e2-model-run03/interruption-cleanup.json` records exact PID/start verification,
SIGTERM of the experiment's API server and exit of all five owned processes.
GPU usage returned to 21 MiB (2080 Ti) and 23 MiB (3080); port 12501 is absent.
Unrelated services were left unchanged. Original source and experiment helpers
are retained in `e2-source-and-experiment.zip` (SHA256
`154e44764bc425fac161b422a77402b8cc2d4229455de4fb5aacaf154ed14244`).
No production defaults, game process, Qwopus service or Native write was involved.

## Unresolved Mechanisms

The captured four buildings use parameterized inline scripts for costs and job
effects. These are retained as unresolved expressions, not converted into guessed
prices or jobs. Technology swaps, dynamic scripts and engine modifiers similarly
remain explicit. Declared upkeep, base time, research cost and supported modifier
operands are available, but final charge, staffed output, net benefit and actual
job capacity remain unknown. This does not remove a Native-positive offer.

Further work should be evidence-led: bounded inline/reference expansion with
scope-aware variable provenance, verified workforce units and job-resource
semantics, then contextual calculations with complete read sets. Neither a new
model nor RAG is required by this implementation.

Before enabling E2 by default, finish the missing research comparisons and test
additional seeds/snapshots. Next optimize repeated evidence transmission using
the existing read-evidence/context mechanism, without removing qualifiers or
source traceability. Expand inline definitions only with proven scope and source
provenance. The present results do not justify silently turning unresolved costs
or job effects into values, rewriting model strategies, or changing execution
gates to make the acceptance numbers look better.
