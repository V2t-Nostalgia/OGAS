# HIMA: department planning and one-use consultation

## Implemented boundary

Routine department planning now calls the department directly, with existing discovery,
Runtime Bindings, recovery, plan validation and PlanBook preparation. No expert or
separate aggregation model is used. Configured expert endpoints remain an available
adviser pool, not an implicit authorization. The 2026-11-14 cleanup also removed
the Coordinator enum/configuration and all model routes; see the single
[Frontend/Backend Handoff](FRONTEND_BACKEND_HANDOFF.md) for the current contract.

Only a validated leader response can create a consultation grant. Its count is a
strict integer 0..2. It binds the fresh EventChain intervention, event, department,
planning cycle and observation identity. SQLite consumes it atomically before any
expert call. Failed consultation cannot reuse it; unconsumed grants expire at cycle
end and the next cycle invalidates them. Repeated events in a previously claimed
chain cannot gain a second leader wake through the periodic cadence fallback.
Department finalization uses that department's model and authority. Experts see the
same pinned facts but not peer opinions; only their completed opinions reach the
department's synthesis. Missing/invalid grants mean zero experts.

## Frozen real-model acceptance

Evidence: `.runtime-evidence/hima-r3-20261113/`. Same DeepSeek Flash low parameters,
unchanged real 2389.10.16 snapshot and frozen Native evidence as the R2 inquiry.
No game, Native calls, execution service or new game facts. A single sample per arm
is not a statistical superiority claim. Provider cache state is observed, not controlled.

| Scenario / flow | Requests | Tools | Input | Output | Total | Uncached input | Cached input | Wall s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Shipyards, previous fixed 3 | 11 | 10 | 332585 | 11645 | 344230 | 143401 | 189184 | 65.13 |
| Shipyards, zero | 3 | 4 | 77310 | 2567 | 79877 | 24702 | 52608 | 23.30 |
| Readiness, previous fixed 3 after R2 correction | 11 | 10 | 346639 | 14337 | 360976 | 55567 | 291072 | 73.33 |
| Readiness, zero | 3 | 4 | 82299 | 3616 | 85915 | 27131 | 55168 | 28.05 |
| Shipyards, real leader grants 1 | 8 | 6 | 221513 | 9875 | 231388 | 49609 | 171904 | 78.03 |
| Readiness, real leader grants 2 | 11 | 9 | 345301 | 16444 | 361745 | 71893 | 273408 | 102.97 |

Zero-mode total savings: 76.80% / 76.20%. Input cache hit fractions: previous
56.88% / 83.97%, zero 68.05% / 67.03%. Absolute uncached input fell despite the
readiness cache fraction decreasing. Consultation rows include the additional real
leader review and are authority-path witnesses, not identical-cost quality A/B arms.
Their review events are explicitly synthetic operator requests, not invented wars.

Zero shipyards: 2/2 successful Runtime queries, `$STRATEGIC_ASSETS`, 36 checked cells.
Zero readiness: 1/1 successful batched query, `$MILITARY_FLEETS`, 140 checked cells.
All checked cells match pinned data; no infrastructure records leaked. Both produce
accepted empty-task assessments, appropriate to the task; `plan_valid=false` in the
legacy benchmark metric means no executable plan object, not a rejected assessment.
The model independently chose queries; no correct answer or mandatory query was injected.

Shipyards correctly distinguishes 6/4 recorded shipyards and six anchorages at 139;
module lists, buildings and empty known queues agree with the source. It keeps repair
rate and throughput unknown. Residual: prose calls 139 a support/naval-capacity node
without a rule-effect witness, although it separately marks numeric contribution unknown.
Readiness correctly quantifies the damaged auxiliaries, full combat layers and transport
shield deficit. Residual: it overinterprets the starbase power-display heuristic and
claims a universal absence of hidden outliers from rounded means. These are model
interpretation errors, not changed state or authorization. Neither result justifies
automatic game dispatch or a claimed combat outcome.

## Regression and limits

431 Harness/Platform tests passed (10 subtests), excluding protected Bridge tests.
The initial broad run retained one existing Galaxy Meeting Bridge availability failure,
two missing test PYTHONPATH failures and two obsolete fixed-three-expert expectations.
Corrected path and updated behavior assertions pass. The ten consultation tests cover
strict counts, default zero, missing coordinator, actual runtime leader grants, same-chain
no-repeat, atomic concurrent consumption, wrong identity/scope/department and expired grants.
All failed XML and model records remain. Frontend/Bridge/localization untouched; no Push.

This meets the first-stage gate for controlled R3 development, not unrestricted autonomous
military effectiveness. Scientific sandbox results will be assessed separately.
