# OGAS Desktop

Bridge is the sole official OGAS desktop frontend, served at `ogas://app/`.
Its Electron shell uses the authenticated local OGAS platform. The renderer has no
Node.js access and never receives the backend bearer token. Main-process IPC is
restricted to `/api/platform/` requests, local encrypted settings, file pickers,
backend lifecycle, and bundled optional-module discovery.

```powershell
npm ci
node node_modules/electron/install.js # if npm policy skipped Electron's postinstall
npm test
npm run test:smoke
npm start
```

Development starts `python -m apps.platform_backend --data-dir <userData>/platform-data
--port 0` with repository and `src` on `PYTHONPATH`. The packaged client starts
`resources/backend/ogas-platform-backend.exe` with the same arguments.

Smoke tests use **real Electron and the real backend** with a labelled synthetic
save, fresh user data and no model or native game connection. Screenshots and
reports are kept in unique `tests/output/bridge-*` directories, including failures.
`test:packaged` runs the same Bridge journey against `dist/desktop/win-unpacked/OGAS.exe`
(or pass an executable after `--`). It does not claim live-game acceptance.

Bridge uses browser-native ES modules; no transpiler or separate frontend build
is required. `npm run pack` / `npm run dist` generate icons (Python + Pillow),
package Bridge, then inspect `app.asar` for required resources and absence of
retired renderer/test files. The Python backend must be staged first. The full
Windows release builder is `python scripts/release/build_desktop.py` from the
repository root. Publication is disabled.

Architecture: [Bridge integration](../../docs/integration/BRIDGE_INTEGRATION.md).
Baseline/restore: [Frontend baseline](../../docs/integration/BRIDGE_BASELINE_20261113.md).
The retired `renderer/` and its private galaxy-map test were removed after saving
the actual incoming worktree. Do not restore that surface as a fallback.
