# Population, Job Capacity and Resource Batches

## Finding and Correction to the Previous Audit

The supplied evidence had a genuine semantic defect, not merely a weak model.
`colony_metrics` divided saved unemployed population and free workforce by100.
The detail/query registry repeated that conversion and described active job records
as100 workforce units per pop. Meanwhile candidate presentation called job resource
operands "per-job" and provided capacity200 without its economic batch divisor.
These are incompatible units. DeepSeek inferred two jobs from200 and used that
in an upkeep calculation. Its dimensional interpretation was wrong, but the
resulting12-mineral reference number can be derived correctly for a different reason.

The previous audit's criticism of the phrase "4857 pops" was itself too strong:
4857 is the current-game population count, not48.57 pops. The historical report and
raw plan remain untouched; this report supersedes that unit interpretation.

### Direct Evidence

Read-only inspection of the installed4.5.2 ELF found:

- `CPopJob::UpdateEconomicResources` at0x1ea67d0 loads
  `NDefines::NPop::POP_BULK_UNIT_SIZE`, scales workforce and adds economic templates.
- `CPopJob::CalcAmountMultiplier` at0x1ea6ac0 divides its amount by the same define.
- `common/defines/00_defines.txt` declares `NPop.POP_BULK_UNIT_SIZE = 100`.
- Effective zone/building variables describe job counts in multiples of100,
  including `building_static_jobs = 200`. This is200 jobs, not2 jobs.
- The frozen population is4857 employable pops minus2900 employed =1957 unemployed.

Raw symbols, objdump output, defines, hashes and the original source paths are in
`supervised-20261028-01/workforce-{symbols,asm,unit-evidence,unit-evidence2}-20261110.json`
and the two captured `workforce-00_defines*-20261110.txt` files.

The official developer diary independently explains the enlarged population/job
scale and distinguishes workforce bonuses from population count:
[Dev Diary372, official Steam publication](https://store.steampowered.com/oldnews/?appgroupname=Stellaris...&appids=281990&enddate=1740816000&feed=steam_community_announcements).
The installed binary and definitions, rather than this pre-release diary alone,
are the basis for the implemented4.5.2 resource scaling.

## Implementation

- `extract_game_state.py`: remove the erroneous /100 from population/workforce
  estimate values and correct their source-quality descriptions.
- `economic_detail.py`: shared registry uses pops for population and workforce
  units for free capacity. Query and evidence projections inherit those definitions.
- `economic_observation.py`: all-colony summaries and anomaly values use the
  same units. A copy-only full-state projection supplies the unit contract and
  removes obsolete estimate aliases and their legacy precision prose from the
  current model view. Raw snapshots/history remain unchanged.
- `context.py` and `economic_evidence.py`: apply the shared contract through the
  existing role-filtered assembly paths. No additional role access is introduced.
- `semantic_facts.py`: resolve the divisor from the existing effective RuleIndex,
  retaining a DecisionFact and source reference. Missing, invalid, ambiguous or
  unsupported-version evidence remains unknown. A unique effective mod value is
  consumed rather than hardcoding100; multiple competing declarations fail closed.
- `construction_search.py`: label capacity as jobs and resource amounts as
  per-batch operands; calculate `production_batches_at_base_capacity` and each
  branch's `full_base_capacity_amount` deterministically. Conditions remain attached.

For the recorded foundry:200 jobs /100 workforce per batch =2 reference batches;
3 alloys per batch gives6, and6 minerals per batch gives12. For the selected
factory,6 consumer goods per batch gives12. These are branch-level, zero-bonus,
unmodified reference calculations, not actual output deltas, upper bounds, proof
of staffing, final charge or guaranteed affordability. Actual increment stays null.
The backend does not select a condition branch, combine incompatible branches,
assume job staffing or convert workforce to pops using a universal multiplier.

Candidate identity, ranking logic, bounded validation, authorization, PlanBook,
Scheduler, Broker and Native writes are unchanged. This is evidence presentation
and observation-unit correction, not a new economic simulator.

## Deterministic Verification

Full scoped regression: **356 passed,1 skipped,34 subtests** (`workforce-unit-regression02.xml`).
After correcting the last legacy metadata remnant: **25 overlapping focused tests
passed** (`workforce-unit-regression03.xml`). Initial stale test expectations and
their four failures remain in regression01. Tests cover alternate divisor250,
missing/invalid/ambiguous values, unsupported version, conditions, null actual
income, immutable observations, raw preservation, counts and role isolation.

The new rule fixture is a fresh copy of the prior fixture plus two captured define
files. All preceding files remain byte-identical; manifest retained. No old fixture
or experimental result was overwritten.

## Actual DeepSeek Replay

Same `deepseek-flash`, `reasoning_effort=low`, top_p0.95, max_tokens16384, no HTTP
retry, same task/raw snapshot/catalog/frozen Native oracle/n=3 and planning budgets.
The treatment changes observation unit presentation, candidate reference arithmetic
and definition dependencies. The API is unseeded; one sample is not a statistically
controlled performance estimate. Cached input is included in total input below.

| Run | Input | Output | Total | Cached input | Model requests | Construction queries | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before unit repair | 97,285 | 3,587 | 100,872 | 72,704 | 5 | 3 | 41.23 |
| Intermediate, legacy quality prose remained | 102,502 | 4,269 | 106,771 | 80,640 | 5 | 3 | 45.56 |
| Final corrected wire | 48,389 | 4,977 | 53,366 | 31,232 | 3 | 2 | 46.89 |

Final uncached input17,157; reasoning output3,202. Total tokens are47.10% below the
prior sample, but latency increased. The intermediate run was retained after full
request auditing found obsolete /100 prose under `data_quality.precision`. It was
not hidden or represented as final acceptance. Final request auditing confirms the
old estimate labels and erroneous conversion prose are absent from supplied
non-assistant messages.

The final model chose one `building_factory_1`, colony0/zone2, using the returned
handle `BJinpfdHoBPnrihaV.3`; PlanBook preparation accepted it without correction.
It explicitly used1957 unemployed pops,200 jobs,2 batches,12 consumer goods and12
mineral input at full base capacity. It acknowledged unknown staffing/modifiers,
partial search and unknown final charge. No task was executed.

**Residual reasoning defects:** the model called the nomadic40-volatile-motes
branch "40 alloys"; it treated regular-empire status as proving the non-nomadic
branch; and called the factory channel unconditional despite an attached building
predicate. These are not missing numerical conversion facts: the actual response
contains the correct resource key and predicates. Do not claim complete semantic
correctness or convert these assertions into game rules. The unit-confusion target
is corrected in this sample; broader conditional interpretation still needs work.

The final searches were physics_research/max_output and unity/balanced, returning
three known positives. Selecting an alternative declared output channel is a model
choice, not a Supervisor target. The original96-of498 frozen coverage remains
partial. No global optimality or live execution claim is made.

## Records and Safety

Final directory: `.runtime-evidence/construction-deepseek-units-20261110-02/`.
It includes actual requests/responses, source checkpoint, raw tool evidence,
plan validation, acceptance audit and manifest. The original before run and
intermediate run remain alongside it. The audit checks byte-identical raw input,
program-generated branch arithmetic, genuine offer mapping and credential absence.

The first units run's generic protocol comparison text still references Qwen;
its explicit population-unit flag and this report identify the actual treatment.
The final run's protocol correctly identifies the same-DeepSeek comparison.

No game, Qwopus, local/server temporary inference service or Native write was
started. SSH was used only for static file reads/nm/objdump and then closed.
The external API runner exited normally. No deployment, commit or push occurred;
unrelated existing work remains intact.
