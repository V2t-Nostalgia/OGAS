# Implementation Status

## Baselines and recovery

**Verified Current Fact.** The local audit baseline is dirty `main` at
`9b8a91dd3d9e118c869fb94c83eed2056da53885`; HEAD does not include all audited code.
The prior desktop integration commit is `5cb039c`. Historical recovery records
describe 75 uncommitted files captured at `fd975cde1323d2513c7714fd887331de07b58e3a`
on 2026-10-26. A current SHA-256 comparison of those 75 paths finds 73 unchanged;
only the HTTP backend entry and PlatformService differ. No restored file is
missing. This is a byte comparison, not a completion claim. [S05, S16]

Three distinct surfaces exist: the Legacy Renderer at `apps/desktop/renderer/`,
the Existing Claude Reconstruction at `apps/desktop/bridge/`, and current
Electron/backend composition. Under the current operator ruling, the first is
excluded as a development design/implementation reference; the second is the
authorized continuation foundation, including its existing code, assets,
documents, logic and tests. Opus may directly read, modify and extend all of it.
The unfinished state described here does not imply a second clean-room effort
or a requirement to discard existing Bridge work. [S17]

Older control_center and game_overlay directories also exist historically but
were not audited as substitutes for Bridge. Their operator features do not
implicitly become Bridge requirements. [S04-S06, S15]

## Current source surfaces

| Area | Evidence-based status |
|---|---|
| Electron Main | Creates sandboxed main window at ogas://app/index.html; starts local backend; includes overlay lifecycle, packs, preferences and IPC |
| Preload | Expanded API present, including onRoute and window/power subscriptions |
| Login/startup | Renderer code and backend routes present; full current graphical flow untested |
| Overview/map | Renderer, logic and projections present; real campaign GUI acceptance untested |
| Command/Military/Diplomacy/Modules/Settings pages | Five named page modules absent |
| Conversation drawer | Depends on missing command.js |
| Overlay | Controller/IPC present, overlay.html absent |
| Packs | Three builtin themes and official cinematic; validators/container manager present; docs/PACKS.md absent |
| Backend Bridge | Identity, projections, event feed and some privacy guards present |
| Harness/native composition | Current PlatformService can load trusted native-play.json; shared Harness callbacks present; no live desktop execution accepted by this audit |
| Packaging | electron-builder/NSIS configuration present; no fresh build/install result |
| Legacy renderer/smokes | Files remain, contrary to historical integration note's retirement statement |

Sources: S06-S12, S15-S16.

## Concrete gaps and mismatches

1. Shell imports the absent page files. Missing Command also blocks drawer
   construction. Main points the overlay at an absent document.
2. Military logic remains unparsable as an ES module at line 149. Current
   syntax-only check confirms the same error recorded in recovery.
3. Identity/private-route protections have exceptions listed in Interface
   Contracts. Complete cross-empire privacy is not established by the existing
   positive test for a confirmed player.
4. Bridge Research is always labelled deterministic although Harness supports
   Economy-led model research. Department working state is based on any active
   empire job; last_activity_at from the historical contract is not emitted.
5. Research uses progress_points, not the historical progress example.
6. Historical dialog/app result shorthand differs from actual wrapped IPC.
7. Historical design angle and unfocused-FPS values differ from current assets.
8. Startup readiness excludes native capability readiness from its required
   set. A ready terminal cannot be read as accepted or verified gameplay.

These are observations, not assigned implementation tasks.

## What is not established

No current full UI run, overlay interaction, live-model conversation through the
Bridge, genuine campaign GUI validation, NSIS acceptance, external Matrix
delivery, accessibility audit, localization completeness or measured visual
performance was performed. Historical tests and source mechanisms are recorded
separately from those outcomes. The cause of the original session interruption
and authorship of every later uncommitted change remain unknown.
