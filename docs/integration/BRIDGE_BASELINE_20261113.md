# Bridge frontend baseline (2026-11-13)

## Ownership and scope

Bridge (`apps/desktop/bridge/`) is the only official desktop/player frontend.
This handoff starts from Claude's actual **uncommitted working tree**, including
untracked Bridge, Electron integration, overlay, themes, English catalog and
internationalization infrastructure. Git HEAD is recorded only for provenance;
it is not the source of this baseline. No commits, pushes or index changes are
part of this handoff.

Native/FTL, Harness and unrelated work are retained byte-for-byte. The platform
backend is captured as a dependency, not rewritten. The only backend test edit
isolates `default_save_roots` to the test's own synthetic saves. Existing local
development servers owned by other work were left alone.

## Artifacts and rollback

Local artifact root: `.runtime-evidence/bridge-baseline-20261113/`.

- `received/`: incoming source before retirement, including legacy renderer,
  current backend and other uncommitted source. 1,086 files; archive SHA-256
  `e34fc9d99356b40898beccde7fc03fb0e1afb2d961eb0db29e80dd31a3629bff`.
- `candidate*/`: post-retirement source snapshots, each immutable and separately
  manifested. The final acceptance index identifies the verified candidate.
- `verification*/`: commands, exit codes, timings, dependency versions, failures
  and checksum verification. Source/packaged screenshots and detailed smoke
  reports live under the restored tree's `apps/desktop/tests/output/bridge-*`.
- `source.zip` includes actual tracked AND untracked non-ignored files. Each
  member's byte length and SHA-256 are checked during restore. Missing/deleted
  tracked files are not reconstructed from Git. Ignored dependencies, secrets,
  private saves and runtime output are not source inputs.

Restore to a **new or empty directory only**:

```powershell
python scripts/release/snapshot_worktree.py C:/scratch/ogas-bridge-restored --restore .runtime-evidence/bridge-baseline-20261113/<accepted-candidate>
python scripts/release/verify_frontend_baseline.py C:/scratch/ogas-bridge-restored C:/scratch/ogas-bridge-verification
```

Rollback is the same operation using `received/`, never an extraction over the
shared dirty worktree. For future changes, keep the accepted archive immutable
and create a separate candidate. Reconcile a narrowly selected file only after
reviewing its current content and ownership. Do not use reset/clean or old HEAD.

The verification script requires a standalone restored tree and fresh evidence
directory. It uses Node 24, the npm lock (Electron 45.0.0, builder 26.15.3,
Playwright 1.64.1), Python 3.13 and the recorded Python dependencies. Build tools
include PyInstaller and Pillow. `python-environment.json` records exact installed
versions; dependency resolution on a different OS is not claimed identical.
For a slow/blocked Electron downloader, `--electron-zip <official-zip>` verifies
the artifact against the checksum included in the lock-installed Electron npm
package before installation. No unverified alternate binary is accepted.

## Retirement and build changes

- Removed all 15 old `apps/desktop/renderer/` source files and the private old
  galaxy-map test. Incoming copies remain in `received/`.
- Replaced both old Electron smoke entrypoints with one Bridge-specific journey;
  packaged smoke uses the current frozen backend, not a fake or old backend.
- Added a baseline contract regression: no active imports of the retired web
  root, one Bridge package surface, npm/lock agreement.
- `pack` and `dist` generate the existing deterministic icon, use the installed
  pinned Electron distribution, disable publishing and verify ASAR contents.
  The full release builder also checks that ASAR contains Bridge/overlay/theme/
  locale resources and no legacy renderer or development tests.
- Added Windows Bridge CI for source tests, real source Electron, current Python
  backend freezing, unpacked packaging and real packaged Electron. This local
  handoff does not claim that the unpublished GitHub workflow has run remotely.
- Root/desktop documentation now directs players to Bridge. Legacy web console,
  Qt overlay and host-bridge operator utilities remain intact; removing their
  separate infrastructure is outside this retirement.

## Verification meaning

The smoke journey discovers a labelled synthetic save through the real API,
inspects it, confirms the human empire through the UI, checks observing-only
state, loads all six routes, applies three built-in themes, opens the real
transparent Overlay, restarts the real backend, resumes persisted identity and
checks sandbox/preload boundaries. Temporary settings/data never touch normal
user data. Tests do not configure model credentials, connect a game, submit
native actions or enable autonomy.

The underlying Bridge tests cover packs, locale keys/placeholders, conversation
state, map projection, link recovery, military/diplomacy payloads and truth-tier
presentation. API tests cover identity, privacy, projections and event semantics.
The optional genuine-save test is explicitly skipped unless `OGAS_REAL_SAVES`
is set. A synthetic save is not real gameplay, and page-load acceptance is not
end-to-end model, Matrix, or native execution acceptance.

## Known retained boundaries

- English is currently the only registered locale; multilingual infrastructure
  exists, but RTL and translated catalogs are not accepted by this test.
- Some main-process/backend errors remain raw, unlocalized details.
- Celestial themes are the received implementation. No new realtime celestial
  renderer or visual feature was introduced.
- Military execution, model responses and network diplomacy need independently
  configured services and separate acceptance. The UI reports their unavailable
  state; this handoff does not silently enable them.
- The immutable baseline shows zero economy-summary colonies versus six in
  territory. This was resolved in the subsequent colony-count correction:
  both totals use deduplicated player-owned colony IDs, not the number of
  extracted economic profiles. The sparse fixture and missing economic detail
  remain unchanged. See `BRIDGE_COLONY_COUNT_FIX_20261113.md` for separate
  regression evidence; the baseline archives were not replaced.
- An unpacked Windows package is the baseline artifact. Installer signing,
  distribution and full CWTools/native-runtime release certification are separate
  from this frontend handoff.

Exact final results and artifact paths are recorded in the acceptance index at
the artifact root; failed attempts remain alongside successful runs.
