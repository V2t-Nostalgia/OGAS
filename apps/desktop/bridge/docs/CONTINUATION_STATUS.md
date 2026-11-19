# Bridge continuation — status (2026-11-13)

Continuation of the 2026-10-26 reconstruction. English and Simplified Chinese
are registered through `js/locales/index.js` (see `I18N.md`). The 2026-11-14
four-role/research/Galaxy Meeting adaptation and its current verification status
are maintained in `docs/integration/FRONTEND_BACKEND_HANDOFF.md` at repository root.

## Done
- **Locale architecture**: registry `js/locales/index.js` (English bundled, others lazy),
  plurals and Intl formatting (`js/core/i18n.js`, `js/core/format.js`), coverage test
  (`tests/i18n-coverage.test.mjs`) and per-locale consistency test (`tests/core.test.mjs`).
- **Visual elevation**: helm composition on the overview, lintel crown with chronometer,
  glass consoles lit by the theme's light, tactile cursor light and parallax, station
  architecture for three-column pages.
- **Pages**: Overview, AI Command, Military, Diplomacy / Galaxy Meeting, Modules, Settings
  (all sections incl. developer tools). Data sources: `PAGES.md`.
- **In-game overlay**: `overlay.html`, `js/overlay.js`, `css/overlay.css`, logic in
  `js/logic/beacon.js` (tests: `tests/overlay.test.mjs`). Beacon states quiet / pending /
  alert (momentary) / offline; drag; click-through outside beacon and panel; panel with
  Comms, Notices, Tasks; follows the confirmed empire, the bridge's current theme
  (`prefs.theme.active`) and language. Verified in real Electron with the real backend.
- **Docs**: `PACKS.md` (schemas + worked examples, validated by `tests/packs-doc.test.mjs`),
  `I18N.md`, `PAGES.md`, `DESIGN.md`.
- **Desktop**: renderer-supplied titles for the save and module-archive dialogs;
  `npm test` now runs the bridge tests on Windows (`"bridge/tests/*.test.mjs"`).
- **Backend**: save roots that resolve to one folder (Documents / My Documents junction)
  are scanned once (`src/iag/platform/bridge.py`, test in `tests/test_bridge.py`).

## Remaining
- Electron/main-process and settings messages now use the localized descriptor
  contract. Original diagnostic details and game-authored names remain verbatim.
- The frontend baseline handoff below supersedes the previous smoke-test and
  save-discovery test isolation gaps.
- RTL layouts are not designed yet (see `I18N.md`).

## Findings
- Q10 resolved against the real backend: a group's flagship must not be listed in
  `member_fleet_ids` (`buildCreateGroup` follows this).
- Diplomacy GET fails with a validation error until ≥2 identities exist; the bridge only
  polls it when `overview.diplomacy.available` is true.
- When automating Electron from a VS Code terminal, unset `ELECTRON_RUN_AS_NODE`
  (VS Code sets it), or Electron starts as plain Node.

## Engineering baseline handoff (2026-11-13)

The incoming dirty worktree was archived before retirement of the legacy
renderer. Bridge remains unchanged as the sole desktop web root. Source and
packaged Electron smoke journeys now target Bridge with the real backend and a
synthetic save; the save-discovery test isolates its home-directory inputs.
See `docs/integration/BRIDGE_BASELINE_20261113.md` for actual results and rollback.
