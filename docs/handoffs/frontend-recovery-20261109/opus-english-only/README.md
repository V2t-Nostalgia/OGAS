# OGAS Bridge — English-Only Continuation References

This is a curated reading set for continuing the October 26, 2026 unfinished Claude Bridge reconstruction. It is not a replacement repository, an implementation plan, or a set of directives from another agent.

The contents were drawn from original English historical material and the subsequent technical audit. The two historical specification copies have been adapted solely to exclude language-specific references outside the English scope. The English mission brief also omits a link to a separately maintained record. The historical source documents remain unchanged in their original locations.

The current **local working tree**, including uncommitted files, is the implementation authority. The old legacy renderer is not the reconstruction being continued.

## Original mission and historical reconstruction

- [English mission brief](ORIGINAL_FRONTEND_BRIEF_EN.txt)
- [Historical semantic contract, scoped to English](HISTORICAL_CONTRACT_EN.md)
- [Historical design decisions, scoped to English](HISTORICAL_DESIGN_EN.md)
- [Historical developer questions](HISTORICAL_QUESTIONS_EN.md)
- [Desktop integration record](DESKTOP_INTEGRATION_EN.md)
- [October 26 recovery checkpoint](RECOVERY_CHECKPOINT_EN.md)

## Current reference materials

- [Product overview](CURRENT_PRODUCT_OVERVIEW_EN.md)
- [Functional reference](FUNCTIONAL_REFERENCE_EN.md)
- [Interface contracts](INTERFACE_CONTRACTS_EN.md)
- [Implementation status](IMPLEMENTATION_STATUS_EN.md)
- [Verification evidence](VERIFICATION_REFERENCE_EN.md)
- [Open questions](OPEN_QUESTIONS_EN.md)

## Language responsibility

This continuation implements and tests the **English (en) user interface**. The underlying UI architecture can support multiple future locales through centralized string keys, locale registration, fallback behavior, and layout robustness. Translation content and all other language-specific resources are reserved for a separate engineering pass by Codex.

For the reconstructed application's current source, the English resource is apps/desktop/bridge/js/locales/en.js. Other language-specific resource files are not part of this reading set or this implementation assignment. They do not need to be opened, changed, imported for inspection, translated, or tested in this session.

Existing user-facing content and backend data are authoritative only when produced by the real OGAS system. Product features and evidence status must not be simulated.

## Provenance and use

- Historical vision: the English mission brief and the historical design/contract.
- Current implementation: the actual local Bridge and Electron/backend sources.
- Technical verification: the audited references in this directory.
- Decisions regarding work methods and design belong to the frontend developer, not to the auditor.
