# Verification Reference

## Current audit results

Only read-only inspection and syntax parsing were performed on 2026-11-09.
Node v24.19.0 parsed 33 Bridge JS files via explicit ES module stdin syntax
checking: 32 passed, military.js failed at line 149. No module was imported or
executed. A preliminary ordinary file-mode syntax command returned zero for
that file; it is not treated as authoritative because the explicit module
parse reproduced the error. [S16]

The seven historical missing paths remain absent. Manifest comparison found
73/75 restored files byte-identical; HTTP backend entry and PlatformService
have subsequent differences. This is current source verification, not a runtime
test suite. [S05, S16]

## Historical diagnostic evidence

| Evidence date/surface | Result | Interpretation |
|---|---|---|
| 2026-10-26 desktop controller/settings/main | 12 passed, reported by recovery note | Historical result, not current rerun |
| 2026-10-26 npm test | Failed at Node directory discovery for bridge/tests/ | Historical invocation/environment issue |
| 2026-10-26 explicit Bridge test glob | 60 passed, 3 failed | Original log inspected |
| 2026-10-26 Python platform/diplomacy | Recovery note: 79 pass, 1 fail, 1 skip, 2 subtests pass | XML: 83 entries, 1 failure, 1 skip, 0 errors |
| Genuine-save optional validation | Skipped | No real-campaign GUI proof |

Bridge failures were military syntax, preference quality expectation
high-versus-medium, and signed zero in light-variable comparison. The first is
a current code defect. The latter two demonstrate test/implementation
disagreement, not automatically a visible product malfunction.

The Python failure asserted one discovered save but observed 263. The test adds
a fixture root without suppressing default user save roots. This is an
environment-isolation assumption in the test. It does not imply that those
saves were modified. [S05, S13]

## Existing coverage and historical acceptance basis

| Existing test surface | Behaviors represented in test source |
|---|---|
| Bridge core | API errors, store, dates, formatting, preferences |
| Link state | Live/observing/lost and identity revalidation |
| Execution | Evidence classification and plan progress |
| Notifications | Expiry distinct from read/ack, countdown pause, rate limits |
| Galaxy | Geometry, graph/map interactions |
| Conversation | Shared chat/job state |
| Diplomacy | Form/domain constraints and document workflows |
| Military | Planning/group behavior; currently import-blocked by syntax |
| Packs | Manifest/content validation, light values, real-progress timeline |
| desktop-main.test.js | Pack/container safety, protocol, preferences, overlay geometry/controller |
| test_bridge.py | Synthetic save inspection, identity, viewpoint projection, known-space filtering, private-route rejection after confirmation, events, execution phases, startup |
| Legacy smoke scripts | Older renderer-specific UI expectations; not proof of new Bridge completeness |

Sources: S10, S13, S15. Test names and assertions are existing verification
basis, not new acceptance criteria authored by this audit. Existing Bridge
privacy tests do not cover all the exceptions listed in Interface Contracts.

## Unexecuted checks and limits

Desktop/Python suites use temporary files, child processes, databases or HTTP
servers. The dev harness starts the real backend. Capture writes images. Smoke
tests launch Electron. Builds/installers write artifacts or installation state.
None was run under this audit's read-only constraint.

No fresh GUI, installer, real-game, live model, external Matrix, frame-time,
screen-reader, contrast or multi-monitor result is asserted. The design's
performance/accessibility statements remain attributed targets until there is
corresponding measurement. Historical passed tests do not override current
missing files or current source differences.
