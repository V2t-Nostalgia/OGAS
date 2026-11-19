# OGAS Clean-room Reference Package

Reference date: 2026-11-09. This is a descriptive record of product semantics,
historical design, current interface behavior and verification limits. It is
not an implementation brief, a task assignment, or a development roadmap.
It contains no legacy frontend source or reconstruction instructions.

## Continuation and clean-room scope

The current work is a direct continuation of the unfinished Claude Bridge reconstruction from October 26, 2026, not a second clean-room reconstruction.

Under the operator's current ruling [S17], the isolated Legacy Renderer is
`apps/desktop/renderer/**`; it is not a design or implementation reference for
this continuation. `apps/desktop/bridge/**` is the Existing Claude Reconstruction,
not isolated legacy code. Opus is explicitly authorized to read, modify, extend
and continue all its code, visual assets, design documents, logic modules and
tests. There is no default requirement to discard or recreate that work.

The Electron integration layer (`apps/desktop/src/**`) may be read and its
interfaces checked; modification needs depend on the actual integration
boundary. Related Backend Bridge and Python interfaces may be read for their
data, permission and runtime contracts. This package's disclosure boundary
describes its contents only, not limits on that source access. The `clean-room/`
directory is factual reference material, not a sandbox or permission system.
Opus's design and implementation decisions remain independent of Codex.

The historical frontend creator's independent visual decisions are recorded
as history, not replaced by the auditor's preferences. Decisions about future
implementation and any changes to the historical requirements remain outside
this package.

## Contents

- [Original Google Docs (historical source copies)](00_ORIGINAL_GOOGLE_DOCS.md) — original English Claude brief, Chinese review draft, and the earlier user decision log; preserved separately from the later audit.

1. [Product Overview](01_PRODUCT_OVERVIEW.md)
2. [Functional Reference](02_FUNCTIONAL_REFERENCE.md)
3. [Interface Contracts](03_INTERFACE_CONTRACTS.md)
4. [Historical Design Reference](04_HISTORICAL_DESIGN_REFERENCE.md)
5. [Implementation Status](05_IMPLEMENTATION_STATUS.md)
6. [Technical Constraints](06_TECHNICAL_CONSTRAINTS.md)
7. [Verification Reference](07_VERIFICATION_REFERENCE.md)
8. [Open Questions](08_OPEN_QUESTIONS.md)
9. [Source Traceability](09_SOURCE_TRACEABILITY.md)

Evidence labels have specific meanings:

- **Verified Current Fact**: established by current source/file examination or
  the explicitly named read-only check. It does not mean end-to-end acceptance.
- **Historical Requirement**: a requirement in an attributed historical source.
- **Historical Design Decision**: a choice documented by the historical creator.
- **Known Gap**: an identified absence, mismatch or concrete failure.
- **Unverified / Unknown**: insufficient evidence for a stronger claim.
- **Current Operator Ruling**: the subsequent user decision on continuation and
  source access [S17], kept distinct from historical requirements and decisions.

Source identifiers such as S01 resolve in Source Traceability. The descriptions
and contracts are readable without access to the isolated Legacy Renderer.
Repository references support auditability and do not restrict access to the
authorized existing Bridge implementation.
