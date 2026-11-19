# Starbase Identity and Ownership Repair

Date: 2026-11-13. Scope: saved-state identity, ownership, directly affected backend projections and visibility regression. No game launch, model request, Native operation, deployment, Push, frontend, Bridge or localization modification.

## Finding

The mismatch was a real object-namespace defect, not a requirement to make two counts equal. The original fleet, expansion and invasion projections compared a Starbase Manager entry's `station` value directly with Country-owned **Fleet** IDs. In this Stellaris 4.5.2 save, `station` is a **Ship** reference. Six numeric collisions falsely granted ownership. A seventh investigated system contains a genuine owned station in a military-class fleet.

The original Boolean OR fallback also accepted a construction-queue owner without a complete station identity chain. It could not distinguish complete ownership evidence from a missing or inconsistent object association.

A related shipyard defect compared symbolic ship-queue `location.id` with a manager index. The real queues locate the Station Ship instead. The generic scalar reader could also select nested `location.type=0` instead of the queue's own `type=ships`. Consequently the ship projection omitted both real shipyards.

## Source and Reproduction

Original save, read-only:

`/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/work/ftl23/saves/strategy-observation-0-7fdab18c/autosave_2389.10.16.sav`

Retained local copy: `.runtime-evidence/starbase-identity-20261113/source.sav`.

SHA-256: `b1bc4ba20046e37d1a4e6c977692f780223c3845f395a482811361b26c6eac88`.

This is the initial observation save from the earlier FTL military model experiment, not a fabricated fixture or a newly launched world. Country 0 is the inspected empire. All 659 nonempty manager entries in this save resolve through the repaired typed chain. Counts below describe this save, not universal engine invariants.

The four pre-edit production modules are preserved under the evidence directory's `before/`. They include prior uncommitted work; the comparison does not incorrectly treat Git HEAD as this task's starting state.

Run the read-only audit with an unused output name:

```powershell
$env:PYTHONPATH='src'
C:/Python313/python.exe tests/experiments/starbase_identity_audit.py .runtime-evidence/starbase-identity-20261113 --output real-save-audit04.json
```

The runner refuses to overwrite an existing output. Final analysis is retained in `real-save-audit03.json`; earlier audit outputs and failed tests remain preserved. The JSON includes all resolved identities, the eight investigated manager/Ship/Fleet raw blocks, colliding fleet blocks, current Country fleet membership, queues, and before/after system and visibility projections.

## Verified Reference Chain

1. `galactic_object[system].starbases[]` contains **Starbase Manager indices**.
2. `starbase_mgr.starbases[index].station` references a **Ship**.
3. `ships[station_ship].fleet` references a **Fleet**.
4. `fleet[fleet_id].ships` must reciprocally and uniquely contain that Ship.
5. `country[country_id].fleets_manager.owned_fleets[].fleet` establishes the unique current owner.

The station's saved coordinate origin must agree with its unique manager-to-system association before asset ownership grants that system's ownership visibility. A known asset owner with an unverified location does not grant visibility into an arbitrary system.

`ships.original_owner` is not current ownership evidence. Fleet class is not ownership evidence. Construction and shipyard queue owners corroborate the typed chain; they do not repair a missing chain. A conflicting queue owner yields unknown ownership. Missing queues do not invalidate an otherwise complete chain.

Full saved reference values are retained without masking them into a different namespace. Missing objects, missing/duplicate ownership, contradictory Ship/Fleet membership, ambiguous scalar references and conflicting queue owners remain unknown.

## Seven Investigated Systems

System 377 has two manager entries, so seven systems require eight object-chain checks.

| System | Manager index | Station Ship | Actual Fleet | Current Country | Fleet class | Result |
|---|---:|---:|---:|---:|---|---|
| 2 | 156 | 16778684 | 831 | 16777225 | military | Foreign-owned; false own-ID match |
| 29 | 85 | 2284 | 16777779 | 3 | starbase | Foreign-owned; false own-ID match |
| 139 | 365 | 3699 | 1665 | 0 | military | Genuine own station; retained |
| 224 | 76 | 2231 | 527 | 60 | starbase | Foreign-owned; false own-ID match |
| 263 | 223 | 16780001 | 1132 | 16777221 | military | Foreign-owned; false own-ID match |
| 377 | 482 | 33556246 | 2188 | 3 | starbase | Foreign-owned; false own-ID match |
| 377 | 640 | 33558777 | 16780166 | 3 | starbase | Foreign-owned; never an own-ID match |
| 507 | 344 | 16778523 | 1595 | 16777225 | starbase | Foreign-owned; false own-ID match |

Here "foreign-owned" means another recorded Country, not enemy or neutral diplomatic status.

The unrelated Country-0 fleets with colliding numeric IDs are:

| False station association | Colliding own Fleet ID | Fleet class | Its actual system |
|---|---:|---|---:|
| System 2 | 16778684 | mining station | 479 |
| System 29 | 2284 | mining station | 233 |
| System 224 | 2231 | mining station | 245 |
| System 263 | 16780001 | research station | 46 |
| System 377, manager 482 | 33556246 | mining station | 134 |
| System 507 | 16778523 | mining station | 311 |

Thus the five originally listed collisions outside system 377, plus system 377's colliding entry, account for six false positives. System 139 is not removed. Neither entry in system 377 is arbitrarily selected as its sole station; the existing ambiguous legacy movement-target guard remains.

## Before and After

| Measurement | Before | After |
|---|---:|---:|
| Own `shipclass_starbase` fleet records | 49 | 49 |
| Own manager references in system projections | 56 | 50 |
| Systems marked own, including colony evidence | 70 | 64 |
| Systems admitted by production observation filtering | 368 | 366 |
| Expansion projection owned stations | 56 | 50 |
| Invasion recruitment station membership | 10 | 8 |
| Fleet projection shipyards | 2 | 2 |
| Ship production projection shipyards | 0 | 2 |

The 50 owned stations consist of the 49 starbase-class station fleets plus the genuine military-class station in system 139. The complete 220 fleet records are identical before and after; this repair does not reclassify fleets or modify their movement flags.

Expansion/recruitment comparisons measure ownership membership, not fresh Native legality. The audit's expansion projection deliberately uses no installed rule definitions and makes no claim about executable construction offers.

Both restored shipyards have a unique manager back-reference, current ownership chain and symbolic queue-to-Ship association:

| Manager | Station Ship | Fleet | System | Ship queue | Shipyard modules |
|---:|---:|---:|---:|---:|---:|
| 321 | 3557 | 16778694 | 116 | 6688 | 6 |
| 492 | 33558714 | 2209 | 245 | 6900 | 4 |

## Visibility and Unknown Semantics

The production `ObservationSource.visible()` filter was exercised, not replaced. Unrelated economy/research domains were empty stubs in this focused visibility replay; the military projection and its filtering were real.

- Systems 224 and 507 had no independent discovery permission and disappear from the visible system set.
- System 2 remains discovered but unsurveyed. Its raw planet list, primary stellar planet, manager indices, coordinate targets and legacy movement target are now stripped by the existing filter.
- Systems 29, 263 and 377 retain visibility through their independent saved observation evidence, but no longer claim own stations or ownership evidence.
- System 139 retains its verified ownership and visibility.

`owned_starbase_indices` includes only resolved, correctly located own entries. `ownership_evidence` no longer contains `owned_starbase` for numeric collisions. `owned_by_owner` is `True` for positive own evidence, `False` for fully resolved other-owner station evidence, and `None` when unresolved; `ownership_status` names these states explicitly. Unknown does not establish enemy, neutral, or own status. Existing own-colony evidence remains a separate positive source.

Regression fixtures verify that both foreign and unknown ownership fail to expose undiscovered systems or unsurveyed private object details. Snapshot-local caching cannot carry an old Country owner into a new snapshot.

## Implementation Scope

Production changes:

- `src/iag/stellaris/state/fleet_profiles.py`: shared typed association resolver, direct scalar parsing using the existing structural lexer, fleet/system ownership and verified location projections.
- `src/iag/stellaris/state/state_index.py`: snapshot-local cached identity projection, reusing existing maps and cache machinery.
- `src/iag/stellaris/state/expansion_profiles.py`: consume typed ownership instead of Ship/Fleet numeric comparison or queue-only fallback.
- `src/iag/stellaris/state/invasion_profiles.py`: same correction for recruitment station membership.
- `src/iag/stellaris/state/ship_profiles.py`: unique queue back-reference, typed ownership, correct symbolic queue Station Ship association and direct queue-type lookup. Existing numeric queue compatibility is retained separately; orphan and multiply linked queues are not promoted to owned shipyards.

Tests and audit:

- `src/iag/stellaris/state/tests/test_starbase_identity.py`: collisions, historical ownership, starbase/military classes, missing/conflicting objects and owners, reciprocal membership, unknown/multiple system links, multi-station systems, real observation filtering, symbolic queues, cache isolation, and the real acceptance save.
- Existing `test_fleet_profiles.py`, `test_expansion_profiles.py`, `test_ship_profiles.py`: old positive fixtures now contain explicit Station Ship/Fleet/current-Country links instead of relying on the defective inference. Existing behavior assertions remain.
- `tests/experiments/starbase_identity_audit.py`: preserved-baseline and repaired projection replay, raw evidence and count comparison.

No parallel Registry, Provider or starbase management system was introduced. No production observation/Bridge code was changed. Native Runtime, Broker, authorization, idempotency, FTL navigation and execution code were not edited. No military strategic-view, Runtime State, sandbox or prompt work was performed. Other dirty files remain outside this task.

## Validation

Final broad backend run (`backend-regression03.xml`): **1,362 passed, 1 skipped, 256 subtests passed**, 63.26 seconds. It includes state extraction, military planning, Harness, Native execution/Broker tests, platform/application integration, FTL evidence audit and supervised controller tests. The sole skip is the opt-in real-save Bridge test requiring `OGAS_REAL_SAVES`; no Bridge code was altered. Three existing JUnit `record_property` warnings are retained.

Final state suite after adding one more snapshot-isolation regression (`state-regression06.xml`): **84 passed**, 5.24 seconds. The real 4.5.2 acceptance test ran; it was not skipped.

Ruff and scoped whitespace checks passed. The repository-wide command was not claimed clean: substantial pre-existing work remains uncommitted.

Broad command:

```powershell
$env:PYTHONPATH='src;tools;services/stellaris_native_runtime/tools;modules/galaxy_meeting'
C:/Python313/python.exe -m pytest src/iag/stellaris/state/tests src/iag/military/tests src/iag/harness/tests src/iag/stellaris/execution/tests src/iag/platform/tests src/iag/applications/tests src/iag/applications/fleet_operations/tests services/stellaris_native_runtime/tools/test_ftl_evidence_audit.py services/stellaris_native_runtime/tools/test_supervised_gameplay.py -q --import-mode=importlib --tb=short -rs
```

Failure history is preserved. Early fixture runs lacked the newly required explicit typed associations or proper save-style indentation. The first broad run had two test imports of `supervised_gameplay` fail because its tools directory was absent from `PYTHONPATH`; the corrected run passed without changing controller code. An initial SSH attempt without the configured identity failed authentication; the read-only transfer succeeded with the existing OGAS SSH key.

## Limits

This is real-save analysis and offline regression, not a new in-game execution acceptance. Existing FTL live evidence is preserved but not rerun. Incomplete or conflicting saves may now expose fewer owned construction/recruitment assets; they remain unknown until a reliable typed association is available. Captured ownership/controller distinctions beyond the recorded current ownership chain are not guessed. Numeric legacy queue compatibility is retained from the existing contract; the newly audited 4.5.2 evidence specifically establishes symbolic `ships` queue locations.

The evidence directory contains full saved state for backend auditing and must not be injected into model context. No source synchronization or deployment was performed over the shared parallel worktree.
