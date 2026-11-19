# OGAS Bridge — Desktop Integration

The desktop's player-facing interface ("the bridge") was rebuilt from first
principles in `apps/desktop/bridge/`. It replaces the previous Electron renderer.
This document covers the application boundary the bridge runs on. For its
design system, pack formats and page/component → route map, see
`apps/desktop/bridge/docs/`. The semantic contract it was built against is
`apps/desktop/bridge/CONTRACT.md`.

## Process model

```
Electron main (apps/desktop/src/main.js)
 ├─ BackendController ── python -m apps.platform_backend (or the frozen exe)
 │                        authenticated loopback HTTP, bearer token stays in main
 ├─ ogas://app/  privileged origin → bridge/ web root, user packs, strict CSP
 ├─ main BrowserWindow  → ogas://app/index.html   (sandboxed, preload only)
 └─ OverlayController   → ogas://app/overlay.html (frameless, transparent,
                          always-on-top, click-through, global hotkey)
```

The renderer has no Node access. Every privileged capability goes through
`window.ogasDesktop` (`src/preload.js`): backend requests, settings,
preferences, dialogs, packs, overlay control, window/power state and route
handoff.

## Application-boundary additions

All of these are in the platform layer. Native Runtime, SDK recovery, Command
construction, the Harness core and Broker semantics are unchanged.

| Area | Location | Purpose |
|---|---|---|
| Save discovery | `GET saves` · `iag.platform.bridge.scan_saves` | Real local Stellaris saves from the default OS folders, the configured directory and `OGAS_SAVE_ROOTS`. Metadata is read from each save's own `meta`. |
| Identity | `POST identity/inspect` (job), `POST identity/confirm`, `GET identity`, `POST identity/clear` | Binds the session to a campaign (following its newest save by default) and confirms the human-player empire. `GET identity` re-verifies against the current observation. |
| Viewpoint projections | `GET bridge/overview`, `bridge/galaxy`, `bridge/executions`, `bridge/startup` | Compact, player-only projections, cached per observation revision. Galaxy geometry is cached per `geometry_key`, and `?since=` returns only the dynamic layer. |
| Events | `GET events?after=`, `POST events/read`, `POST events/ack` | Durable feed for the player's empire plus session-wide events. Read and acknowledgement state are separate, and only explicit calls change them. |
| Privacy guard | `apps/platform_backend/__main__.py` | `empires/{id}/chat|plans|state`, `military/{id}`, `diplomacy/{id}` and `execution?country_id=` are refused for any empire other than the confirmed player. `empires/{id}/config` and `empires/{id}/health` stay available for every managed empire. |
| Player rights | `PlatformService.military_*`, `diplomacy_*` | The confirmed player can plan operations and correspond diplomatically without delegating governance to OGAS. Execution still requires grants and a live native session. |
| Diplomacy identities | `PlatformService.diplomacy()` | The player corresponds as a `human`. Every other governed empire is an `llm` identity answered by its Diplomacy department, so invitations and notes to AI empires produce real triggers. |
| Event emission | `PlatformStore.finish_execution`, `queue_job`, `chat`, `tick` | Ledger outcomes, failed jobs, department replies and new observations become events. |

## Customization packs

`src/packs.js` implements the `ogas-pack/1` container. A pack is a directory or
zip with a `manifest.json` and data files only (JSON, CSS, images, audio,
fonts). JavaScript is rejected at install time and never served from user
packs. Builtin packs live in `bridge/packs/{themes,cinematics}/<id>/`; installed
packs live in `<userData>/packs/`. Both are listed by `packs.list()` and served
from `ogas://app/packs/…` and `ogas://app/user-packs/…`. Installing never
requires rebuilding Electron. Content schemas are documented in
`bridge/docs/PACKS.md`.

## Development harness

```
source /dev/shm/ogas-tools/env.sh            # or any Node 22 + Chromium
cd apps/desktop
OGAS_PYTHON=python node tools/bridge-dev-server.mjs --saves <dir-of-saves>
node tools/capture.mjs --url http://127.0.0.1:8765/ --out shot.png
```

The harness starts the **real** backend exactly as Electron does and proxies
`/api/platform/*` with the bearer token. It injects a development
`window.ogasDesktop` built on the same `SettingsStore`, `PreferencesStore` and
`PackManager`, and sends the same CSP. `tools/make_fixture_save.py` writes a
clearly labelled **synthetic** save, marked `synthetic_fixture: true` by
`GET saves`, for environments without real saves. It runs through the real
parsers but is not a game.

## Tests

Current reproducible baseline and rollback procedure:
[`BRIDGE_BASELINE_20261113.md`](BRIDGE_BASELINE_20261113.md).
`npm test`, `npm run test:smoke` and `npm run test:packaged` now target Bridge.
Source/packaged smoke uses real Electron and the real backend with synthetic,
isolated data; no game or model is started.

- `src/iag/platform/tests/test_bridge.py` — identity, projections, galaxy
  fog-of-war, privacy guard, player diplomacy, event read/ack, execution
  phases, startup. Set `OGAS_REAL_SAVES=<dir>` to also validate genuine saves.
- `apps/desktop/tests/desktop-main.test.js` — packs, safe zip extraction,
  protocol resolution, preferences, overlay geometry and controller.
- `apps/desktop/bridge/tests/` — the bridge's own logic tests.

## Retired and remaining legacy surfaces

- Retired: the previous Electron renderer, its unit test and the Electron
  smoke tests bound to it. They were replaced by the bridge and new tests.
- Not retired, superseded for players: `apps/control_center/` (an older web
  console with its own server APIs, Windows agent and deploy pipeline) and
  `apps/game_overlay/` (a PySide overlay fed by that console). Their remaining
  operator functions are not all covered by the bridge, and CI, deploy and
  release scripts still reference them. Retiring them is a separate decision.
