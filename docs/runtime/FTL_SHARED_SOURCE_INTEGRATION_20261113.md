# FTL Shared Source Integration: 2026-11-13

## Scope and authorization

This follow-up investigates the sixteen discrepancies reported by
`FTL_MILITARY_INTEGRATION_20261113.md`. It preserves both dirty worktrees,
the qualified FTL experiments and their original evidence. No game, model
inference, Native Post, commit, push, reset or cleanup is part of this work.

The operator explicitly prohibited changes to the parallel frontend, Bridge
and localization work. After inspection, the operator separately approved
only the required backend wiring in `src/iag/platform/service.py`. No frontend,
Bridge implementation, Bridge test, UI message, localization or desktop file
is included in the synchronization allowlist.

## Root cause of the sixteen differences

Both repositories have HEAD `9b8a91dd3d9e118c869fb94c83eed2056da53885`.
The shared repository did not contain the accumulated uncommitted backend
work used by the qualified experiments. The earlier comparison was against
frozen **source12**, not against Git HEAD. Consequently, a mismatch with both
source12 and source18 did not establish a concurrent edit or merge conflict.

All eleven existing files below were byte-identical to their shared Git HEAD
blobs. Five predecessor files were absent from both shared HEAD and worktree.
None of these sixteen files contained a competing shared edit. The nineteen
scoped FTL files in the local tree still matched verified source18 exactly.

| Shared path | Finding | Source12 foundation and source18 FTL changes |
| --- | --- | --- |
| `services/stellaris_native_runtime/tools/headless_validation.py` | Unchanged HEAD | Domain reader composition; actual movement effect snapshots |
| `services/stellaris_native_runtime/tools/test_phase2_research_provider.py` | Unchanged HEAD | Domain regressions; movement and active-order contracts |
| `src/iag/applications/native_discovery.py` | Missing predecessor | Backend-owned discovery/semantic targeting; fleet comparison integration |
| `src/iag/harness/context.py` | Unchanged HEAD | Economic and provenance context; military movement feedback |
| `src/iag/harness/native.py` | Unchanged HEAD | Current-offer compilation and role tools; arrival verification |
| `src/iag/harness/planner.py` | Unchanged HEAD | Recovery and evidence presentation; military navigation guidance |
| `src/iag/harness/runtime.py` | Unchanged HEAD | Scheduling/reconciliation foundation; military feedback handoff |
| `src/iag/harness/storage.py` | Unchanged HEAD | Persistent scheduling; verified movement dependencies and feedback |
| `src/iag/harness/tests/test_native.py` | Unchanged HEAD | Adapter/discovery regressions; movement verification |
| `src/iag/harness/tests/test_native_discovery.py` | Missing predecessor | No model pagination and exact targeting; cold active discovery |
| `src/iag/harness/tests/test_native_navigation_tool.py` | Missing predecessor | Native route query; multi-fleet comparisons |
| `src/iag/harness/tests/test_scheduler_persistence.py` | Unchanged HEAD | Persistent scheduling; arrival-gated dependencies |
| `src/iag/stellaris/execution/native_capabilities.py` | Unchanged HEAD | Catalog contract foundation; qualified movement variant compatibility |
| `src/iag/stellaris/execution/native_domain.py` | Missing predecessor | Native domain provider; movement reconciliation and active descriptor |
| `src/iag/stellaris/execution/native_navigation.py` | Missing predecessor | Native navigation adapter; strategic alternatives and estimates |
| `src/iag/stellaris/execution/native_play.py` | Unchanged HEAD | Targeted discovery and offer foundation; movement verification exposure |

The other three entries in the prior nineteen-file comparison were new FTL
files: `movement_effect.py`, its test, and
`test_military_navigation_planning.py`. Their "baseline match" meant that
both baseline and shared paths were absent, not that three implementations
were already synchronized.

`classification.json` records the per-file content comparison and added-line
counts. Hashes prove content identity, not human authorship; no attribution of
all discrepancies to Claude is made. Parallel shared changes were separately
observed in seven tracked frontend/Bridge-related files and untracked Bridge
assets. Their content and local handoff documents identify that workstream;
uncommitted changes have no reliable per-author Git history.

## Integration and protected work

A nineteen-file-only isolated replay cannot even collect the military test:
the updated ContextAssembler imports the missing `economic_observation`
foundation. Copying only those nineteen files would leave an incoherent tree.

The reviewed synchronization therefore contains **107 files**:

- 19 qualified FTL military integration files.
- 86 missing predecessor implementation/test files, already present in the
  frozen backend used by the experiments. These include the shared Harness,
  semantic discovery, evidence contracts, native navigation infrastructure,
  client and state-extraction dependencies. They are not new parallel systems.
- 1 explicitly approved platform composition file.
- 1 corrected backend readiness regression file.

There are 53 existing-file updates and 54 additions. **205 pure LF/CRLF
differences were excluded.** Build intermediates, unrelated scripts and
protected frontend/Bridge/localization files were not synchronized.

The service.py three-way merge uses Git HEAD, the actual shared Bridge version
and verified source18. It merges cleanly and produces exactly the verified
combined implementation. All shared Bridge changes survive. The reviewed
delta supplies configured Native composition, Harness configuration forwarding,
semantic action preparation, role-authority checks, unknown-receipt reconciliation,
truthful optional-backend discovery and resource cleanup. It does not rewrite
Bridge identity, event, player visibility, frontend routes or localization logic.

The shared source remains at:
`/media/nostalgia/data_disk1/workspaces/OGAS`.
Each update is checked against its recorded pre-integration SHA and the tested
candidate SHA. Exact originals are retained in `pre-integration-backup.tar.gz`.
Existing inode ownership, modes and ACLs are preserved. New files use the
directory's shared group. Git HEAD and index are unchanged; nothing is staged.

The first application stopped when nostalgia could not change a new header's
group to workspacefs. Three preceding updates and that fourth file's exact
written content were independently identified. The failed journal is retained.
A guarded resume checked every file's expected pre/post state, corrected only
new-file ownership/group, and applied only the remaining updates. It did not
replay already completed replacements or discard concurrent work.

## Regression and retained failures

The expanded initial local run produced **1,205 passed, 3 failed, 1 skipped,
313 subtests passed**. Two failures were obsolete backend tests, independently
reproduced against frozen pre-FTL source12:

- Semantic compilation mocked the removed paginated service path instead of
  `query_native_actions` and its native-valid result contract.
- A test still required forwarding model `offset`/`continuation`, contrary to
  the already-accepted no-model-pagination architecture.

Only that backend test file was updated: exact-target compilation now asserts
the current query contract, model paging must fail before any native query,
and the internal domain-window release regression remains separate. The first
test repair omitted the required result status; this failed attempt is also
retained. The corrected three focused tests pass locally. Production behavior
was not weakened or changed to accommodate stale tests.

The isolated server candidate, preserving the actual shared Bridge files,
passes **1,335 Python tests, with 3 skipped**. Skips are the unbundled historical
economic evidence fixtures. Native CMake configuration and compilation pass;
CTest records **6 passed and 1 skipped**. The typed-constructor ABI fixture is
skipped without its dedicated metadata configuration. This compile-only build
does not replace the previously qualified game-loaded Runtime binary.

Protected Bridge tests were run read-only on both the original shared tree
and candidate. Both have the identical **4 passed, 2 failed, 1 skipped** result:

- `test_player_diplomacy_and_events`: expected HTTP 200, received 503 because
  Galaxy Meeting is not activated.
- `test_save_discovery_reads_real_metadata`: expected one synthetic save,
  discovered 146 saves through the older shared test's unisolated roots.

These are existing test/environment mismatches, not newly introduced by the
FTL merge. They are handed to the frontend owner without modifying its files.
The newer local Bridge test already isolates the save roots; synchronizing
that frontend-owned change is intentionally outside this task.

## Evidence and completion checks

Local evidence root:
`.runtime-evidence/phase2-4.5.2-20261021-01/ftl-20261111/shared-integration-20261113/`.

Server evidence root:
`/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/evidence/shared-ftl-integration-20261113/`.

Key records: `inventory.json`, `classification.json`,
`integration-manifest-v2.json`, `approved-backend-integration-v2.patch`,
`service-three-way-v2/`, `linux-verification.tar.gz`,
`bridge-evidence.tar.gz`, `apply-evidence.tar.gz`, `resume-evidence.tar.gz`,
and `final-check.tar.gz`. The slow first SFTP census was interrupted read-only;
its partial archive remains, while `remote-source-v2.tar.gz` is the complete
681-path inventory snapshot. No incomplete snapshot is used as merge input.

Final checks record all scoped hashes, both nostalgia/workspacefs read-write
opens, protected-file identity, and focused regression on the actual shared
tree: **53 passed in 10.74 seconds**. All **107** synchronized file hashes also
match the current local source. All **81** protected shared paths remain
byte-identical, and captured local protected paths are unchanged. The first
workspacefs diagnostic could not traverse the private experiment directory;
the corrected probe runs via an in-memory script and checks the shared files
directly. No experiment-directory permissions were relaxed.

The prior autonomous FTL receipt/arrival evidence is retained unchanged.
This is source integration and regression, not a new gameplay qualification.
