# Evidence-enriched Summary: E0 + E1

## Scope and Status

Implemented the deterministic E0 fact/source contract and E1 proactive economic
projection. The opt-in mode is `economic_observation_mode="evidence_summary"`.
The default remains `full`; `summary`, `summary_detail` and `summary_query` remain
available. No production configuration was changed.

This delivery does not implement E2 candidate enrichment, native price/effect
calculators, a new rule parser, an incremental cache or a new data store. No
model, game, Native write or gameplay experiment was started. Existing local
HTTP fixture servers used by platform regression tests are test infrastructure.

Worktree: `main`, base HEAD `9b8a91dd3d9e118c869fb94c83eed2056da53885`, with
pre-existing uncommitted changes. This work is not committed or deployed. Other
frontend, Bridge and native changes were preserved.

## Implementation

### E0: Fact and Source Contracts

`src/iag/rules/decision_facts.py` adds:

- `MetricDefinition`: positive definition, unit, value type, scope, source path,
  time basis and explicit conversion divisor.
- `EvidenceReference`: source kind, identity, SHA-256 and source path.
- `DecisionFact`: subject, metric, value, origin, quality, applicability,
  condition and evidence. Unknown values carry null; nonfinite numeric values,
  booleans-as-numbers and falsely complete resource maps are rejected. Fact IDs
  are deterministically derived from the complete contract.
- `RuleSourceBinding.from_index`: consumes the existing RuleIndex package,
  effective definition selection, source hashes, overrides and parser warnings.
  It retains same-layer ambiguity, parse failures, source-version conflicts and
  unknown recorded/runtime correspondence. It also accepts the existing
  three-valued `Evaluation`, preserving unknown triggers and failures.

Configured package/version agreement is named `matched_recorded_identity`, not
engine-loaded or native-verified. Same-layer lexical winner ambiguity is read
from override evidence instead of trusting the winner label alone. Content
changes at an identical path produce a different existing package fingerprint.

E1 uses existing WorldSnapshot-derived EmpireObservations, not another snapshot
reader. Snapshot/country/world/timeline/session epoch/source revision and a hash
of the responsibility-filtered source domains accompany the projection. No new
rule index is built during context assembly. Because current observations do
not prove a loaded rule package, their rule correspondence remains explicitly
unknown. The RuleIndex adapter is implemented and tested as the E0 boundary;
joining definition effects onto action offers remains E2.

### E1: Complete Proactive Economic Overview

`src/iag/harness/economic_evidence.py` adds the projection and compact contract.
It includes all owned colony rows, with no Top-N selection:

- Resource production, upkeep and profit maps as separate recorded metrics.
- Population, employable/employed population, unemployed population estimate,
  free workforce capacity estimate, housing, amenities, stability and crime.
- Country inventory and saved monthly budget, plus existing compatible endpoint
  trends and explicitly labelled heuristic signals.
- Queue depth and every recorded queue item, including item category,
  building/zone/district identity, recorded work progress/requirement and resource
  metadata. Incomplete queues and count mismatches are visible in coverage.
- Physics, society and engineering slots, active technology, raw research
  progress, recorded queue date, stored research points and automatic-research
  setting. An explicitly empty slot differs from an unavailable slot.

Existing colony definitions are reused from `economic_detail.DEFINITIONS`.
Employable/employed population fields were added to that shared registry, making
the same values available through Model-directed Query. No action catalog was
duplicated. Construction resources have a positive definition as recorded item
resource quantities; research progress has an explicit raw saved unit.

Representation uses column-aligned values, shared metric definitions/defaults,
row source paths and sparse quality exceptions. Definition scope/time/default
type are encoded once per table, and research shares the economic source
binding. `expand_facts` reconstructs auditable DecisionFacts from that compact
representation. Empty/missing resource maps remain unknown; observed zero and
negative entries survive unchanged. Unlisted resource keys have unknown values.

The projection records separate colony/queue enumeration coverage and per-table
known/partial/unknown cell counts. Malformed records remain coverage issues;
foreign-owned rows are excluded without changing the original evidence paths
of remaining rows. Incompatible baseline identity suppresses trend comparison.

### Integration and Isolation

- `contracts.py`: additive mode enum; unchanged default.
- `context.py`: applies the new projection only to Economy contexts after the
  existing responsibility filter. Economy-scoped HIMA expert/coordinator context
  construction uses the same path. Other roles keep the prior summary behavior.
- `planner.py`: retains the existing EconomicStateQueryProvider in the new mode.
  Existing Application authorization and role-filtered tool loading still apply.
- `economic_detail.py`: two additional shared workforce definitions.
- Original observations/baselines remain in HarnessStore; the projection does
  not mutate input state or erase history. Full technology history and raw
  planet detail are retained there, rather than injected into this overview.

No changes were made to Native Validation, candidate generation, instance IDs,
PlanBook, Scheduler, Broker, action grants or production model profiles.

## Verification

Evidence directory:
`.runtime-evidence/evidence-summary-e0-e1-20261106/`

The focused final run (`focused03.xml`) passed **83 tests**. It covers the new
contracts/projection and prior economic observation/detail/query suites.

The broad run includes Harness, rules, platform, state extraction and execution
tests. `regression01.xml` recorded **992 passed, 2 skipped, 261 subtests passed,
1 failed** before the last additional tests. The failure is the existing Bridge
save-discovery test: it expects one fixture save, while `default_save_roots`
adds local default directories to `OGAS_SAVE_ROOTS`, returning 263 saves on this
host. This path does not consume the new projection. No Bridge code or test was
changed. Later regression runs explicitly deselect that one test; the original
failure remains recorded. The final `regression03.xml` run passed **998 tests
and 261 subtests**, with **2 skipped and that 1 test deselected**, in 43.22 seconds.
Ruff checks pass on the new implementation and tests; scoped tracked-file
`git diff --check` also passes.

An initial focused attempt had three RuleSourceBinding test failures caused by
calling the existing `RuleIndex.package` property as a method. That integration
mistake was corrected; the later RuleIndex tests exercise the actual property,
load plan and override index rather than mocked resolution.

Coverage includes:

- 100-colony/200-item fixture, with all rows retained and source values checked.
- Independent source-path traversal for projected values and unit conversions.
- Shared Query/summary metric parity and unchanged previous-mode regressions.
- Known zero, negative, missing, nonfinite and invalid-typed values.
- Country ownership, every Harness role, source pointer preservation, original
  store retention, same-date source changes and incompatible baseline identity.
- Real RuleIndex builds using explicit test ASTs: Mod override, duplicate-key
  uncertainty, same-path edits, version mismatch, parse errors and an unsupported
  condition evaluated by the existing Evaluator.
- Compact-to-DecisionFact round trip and deterministic identity; compact colony
  tables are less than half the repeated full-Fact JSON size on the 100-row test.

### Historical Observation Replay

Three prior model-only input artifacts were read without inference or Native
access. Queue/research cases contain archived campaign observations; the
three-colony case is the prior controlled fixture. None is new live evidence.

| Fixture | Colony rows | Known typed values/maps independently checked | Raw scoped domains, JSON bytes | Enriched domains, JSON bytes |
| --- | ---: | ---: | ---: | ---: |
| colonies-17-A | 3 | 61 | 25,339 | 15,702 |
| queue-17-A | 1 | 35 | 14,980 | 13,027 |
| research-17-A | 1 | 27 | 14,250 | 12,860 |

All **123 known typed values/maps** matched their original paths and conversion
definitions; all five colony rows were retained. Map comparisons check the
complete recorded map, not just one resource entry. XML properties retain the
input SHA-256, row counts and serialized sizes.

Total serialized domain size fell from 54,569 to 41,589 bytes, approximately
23.8%. This is a deterministic JSON-size comparison, **not a measured token,
inference-latency or model-quality improvement**. The projection deliberately
keeps the declared key economic metrics while leaving raw layouts, full job
records and technology history in original evidence and query-accessible state.
It is not lossless compression of every raw field.

## Reproduction

On this Windows worktree, set:

```powershell
$env:PYTHONPATH='src;services/stellaris_native_runtime/tools;modules/galaxy_meeting'
python -m pytest src/iag/harness/tests/test_economic_evidence.py tests/rules/test_decision_facts.py src/iag/harness/tests/test_economic_observation.py src/iag/harness/tests/test_economic_query.py src/iag/harness/tests/test_economic_detail.py -q --import-mode=importlib
```

The historical replay tests skip explicitly if their ignored archived inputs are
absent on another machine; deterministic synthetic and RuleIndex tests still run.
This machine ran all three historical cases. No inference endpoint is required.

Select `evidence_summary` in an experimental HarnessConfig to enable the new
projection. Switching back to the prior mode restores its context path without
rewriting observations, receipts or history. Production defaults remain intact.

## E2 Readiness and Remaining Boundaries

E2 can consume the DecisionFact contract, RuleIndex source resolution and shared
compact evidence format. It still needs typed building/technology effect
extraction, exact definition-to-offer binding, same-frame correspondence and
the common authorized NativePlay response attachment. Those features were not
implemented early.

Current facts describe recorded state. They do not predict final native prices,
future production, job filling, research completion time or causal execution
effects. Unknown rule applicability and unresolved source correspondence remain
explicit rather than being supplied by a model assumption.

A future model-only comparison should hold model/seed/role/catalog/offer evidence
and recovery settings fixed, comparing the retained modes against
`evidence_summary`. Measure total planning tokens/calls/latency, initial fact
availability, acquired facts, semantic errors and valid plans separately. This
delivery establishes deterministic E0/E1 behavior, not model decision quality or
successful gameplay.
