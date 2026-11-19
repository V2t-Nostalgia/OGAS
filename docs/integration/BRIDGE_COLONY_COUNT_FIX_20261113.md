# Bridge colony count correction (2026-11-13)

## Cause and metric contract

The synthetic save contains six player-owned colonies in the country ownership
list and system planet lists. It deliberately lacks the planet build-queue and
Colony records required for detailed economic profile extraction.

`planet_profiles.extract_profiles` requires a planet build queue;
`extract_game_state` also requires a matching Colony block. Its `planet_count`
therefore counts extracted economic profiles, not every owned colony. In this
fixture it is zero. Bridge incorrectly used it for the economy headline while
the territory headline counted `owned_colony_ids` from the military projection.

`fleet_profiles` derives those IDs by intersecting the selected country's
`owned_planets` with each system's planets. Bridge now uses the deduplicated
union of these player-scoped IDs for BOTH headline totals. Visible foreign
colonies are not added. This is ownership, not military control or economic
detail coverage. Duplicate references count once. Missing, failed or incomplete
ownership projection yields null; an available empty projection yields zero.

The fixture remains unchanged. Missing economic details and population remain
missing; no synthetic economic values were added. UI layout, payload keys,
Native execution, Harness and other development threads were not changed.

## Changes

- `src/iag/platform/bridge.py`: one shared ownership-based colony total.
- `src/iag/platform/tests/test_bridge.py`: real sparse-fixture assertions,
  partial/full economic coverage, duplicate ownership and unavailable/empty
  ownership regressions.
- `apps/desktop/tests/bridge-smoke.js`: assert both totals are six through the
  actual Electron preload/backend API, with missing population still null.
- Baseline documentation marks the discrepancy resolved by this follow-up;
  received and accepted baseline archives are unchanged.

## Verification

- Backend: 9 passed, 1 optional genuine-save test skipped, 7 subtests passed
  (9.78 seconds). JUnit:
  `.runtime-evidence/bridge-colonies-20261113/regression.xml`.
- Desktop/Bridge: `npm test`, 13 main-process + 83 Bridge tests passed.
- Real source Electron: `npm run test:smoke`, 14 checks passed; six routes,
  themes, overlay and backend restart remained functional. Economy colonies=6,
  territory colonies=6. Report and screenshots:
  `apps/desktop/tests/output/bridge-source-1794580040470/`.
  Electron exited and the report confirms no remaining test-owned processes.
- Ruff found the same three pre-existing findings in the restored accepted
  baseline and current bridge.py: TRY004 at identity validation and two S110
  best-effort attention handlers. No new finding; unrelated code was left alone.

No live game, model inference or Native writes were used. The optional
genuine-save suite was not run. This verifies the sparse synthetic-save
regression and count semantics, not completeness of economic extraction on all
real saves. No commit, push, deployment or replacement of baseline packages.
