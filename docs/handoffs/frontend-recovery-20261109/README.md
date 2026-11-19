# OGAS Frontend Recovery Audit - 2026-11-09

This directory contains a documentation-only audit of the local working tree.
No implementation, deployment, service launch, commit, or code repair belongs
to this delivery.

- `internal/AUDIT_ZH.md`: Chinese report for the operator, not part of the Opus package.
- `internal/READ_ONLY_EVIDENCE.md`: audit observations and validation limitations.
- `clean-room/`: the English, independently readable reference package.

The delivery boundary is **the contents of `clean-room/` only**. This describes
what was bundled, not a source-access sandbox or permission system. The internal
report, recovery archives and source files were not bundled with that package.

## Operator ruling on continuation and source access

The current work is a direct continuation of the unfinished Claude Bridge
reconstruction from October 26, 2026, not a second clean-room reconstruction.
This clarification records the operator's current ruling, not a retroactive
claim about the original development session.

- `apps/desktop/renderer/**` is the Legacy Renderer, excluded as a design or
  implementation reference for Opus's current development.
- `apps/desktop/bridge/**` is the Existing Claude Reconstruction. Opus is
  explicitly authorized to read, modify, extend and continue all its existing
  code, visual assets, design documents, logic modules and tests.
- `apps/desktop/src/**` is the existing Electron integration layer. Reading
  and interface inspection are permitted; any need for modification depends
  on the actual integration boundary.
- Related Backend Bridge and Python interfaces may be read to understand
  actual data structures, permissions and runtime contracts.

The reference package does not require abandoning existing Bridge work or
starting over. Opus retains independent design and implementation judgment;
Codex supplies facts, not implementation assignments or code-retention rules.

Audit baseline: local `main`, HEAD
`9b8a91dd3d9e118c869fb94c83eed2056da53885`, with substantial uncommitted work.
HEAD alone does not identify the audited implementation. The recovered-file
comparison and current-source observations are recorded separately.
