# Bridge Simplified Chinese Localization

Date: 2026-11-13 (operator timezone: America/Los_Angeles).

## Scope and Preservation

This is a localization follow-up to the received Bridge working tree and the
colony-count correction, not a reset to Git HEAD. The immutable archives in
`.runtime-evidence/bridge-baseline-20261113` and the independent baseline checkout
were not changed. No commit, push, deployment, game, model or Native write was
performed. Existing unrelated reverse-engineering/Harness work was left intact.

## Implementation

- Registered `zh-CN` and completed the English reference catalog: **1,423 keys
  in each language**, no missing keys or placeholder mismatches. This includes
  pages, startup, settings, notifications, military/diplomacy controls and Overlay.
- Composed desktop, platform and presentation fragments into the existing flat
  `en.js` / `zh-CN.js` catalogs. `src/localization.js` reuses the same locale
  registry and formatting engine for Electron dialogs and owned error messages.
- Localized official celestial pack names/descriptions and cinematic print
  text via optional `text_key`, retaining authored fallback text, game variables,
  timing limits and actual backend readiness requirements.
- Added explicit backend presentation descriptors in `iag.platform.ui_messages`
  and Bridge projections. HTTP errors retain their original text/status and gain
  a known-message descriptor. The renderer localizes presentation fields while
  retaining raw responses for inspection. Stored events are not rewritten.
- Covered startup roles/expert counts, attention notices, execution truth tiers,
  department labels and research-point units. Corrected expert-count diagnostics
  previously being treated as a role identifier.
- Fixed the existing language-reload blocker: `ogas://` has a null WHATWG origin.
  The navigation guard now permits same-document reload/hash navigation only;
  external hosts, credentials, ports, changed documents and changed queries remain
  blocked. Overlay reload follows the same restriction.
- Stable transport error codes preserve timeout/unavailable classification after
  translation, including the existing reconnect polling behavior.
- No CSS/layout redesign, gameplay behavior, role authorization or execution
  logic changes. Game names, technology identifiers, AI prose, diplomatic content,
  user pack text, raw inspection data and unknown external diagnostics stay verbatim.

## Validation

| Check | Result | Evidence |
|---|---|---|
| Desktop + Bridge unit/regression suite | 15 + 90 passed | `.runtime-evidence/bridge-localization-20261113/frontend-final02.log` |
| Real backend routes and presentation contracts | 13 passed, 7 subtests passed; 1 optional real-save check skipped | `.runtime-evidence/bridge-localization-20261113/backend-final.xml` |
| English real Electron smoke | Passed | `apps/desktop/tests/output/bridge-source-en-1794582879078/report.json` |
| Chinese real Electron + switching | All 17 checks passed; no missing messages | `apps/desktop/tests/output/bridge-source-zh-CN-1794583465390/report.json` |
| Scoped Ruff | New message module/tests and HTTP entry passed; Bridge passed excluding its three pre-existing TRY004/S110 findings | No unrelated exception-policy changes |
| Tracked desktop/HTTP diff whitespace | Passed | `git diff --check` |

Real Electron tests use Electron 45, the actual local Python backend, isolated
user data and a synthetic save. They cover six main routes, ten settings
subsections, official themes, Chinese startup/status text, backend notifications,
Overlay, Chinese -> English -> Chinese through Settings, no startup replay,
persisted identity after backend restart and `session.write_allowed == false`.
Both colony counters remain 6 for the sparse fixture; absent economic detail
remains unknown. Tests verify no renderer Node/token exposure and no surviving
test-owned processes.

The final Chinese run also asserts that the new Settings document has rendered
and its saved language radio is checked after each reload, waiting for the page
fade-in to finish before capturing
`switched-en.png` and `switched-back-zh.png`. Screenshots of Chinese overview,
command, military, settings, Overlay and notifications were visually inspected.
Chinese labels fit the existing layout; no stylesheet changes were necessary.
The final report records `electronExited: true`, `remainingOwnedProcesses: []`,
`errors: []`, and `missingMessages: []`.

Earlier failures are retained, including blocked reload, Playwright checking a
radio destroyed by reload, CSS uppercase affecting an assertion, and the real
`role.need_3_got_0` lookup defect caught by expanded missing-key checks. The smoke
test now checks missing messages before reload as well as after switching, so
reload cannot erase evidence of an earlier missing key.

## Boundaries

The source Electron application is verified; this task does not create or publish
a new installer. Native OS file-picker appearance was not manually exercised;
its localized titles/defaults share the tested main-process catalog. Arbitrary
third-party/native diagnostics are deliberately retained, not guessed translations.
The optional genuine-save backend test requires `OGAS_REAL_SAVES`; the mandatory
synthetic-save tests passed. No real-game outcome is claimed.

Maintenance instructions: `apps/desktop/bridge/docs/I18N.md`; pack-localization
extension: `apps/desktop/bridge/docs/PACKS.md`.
