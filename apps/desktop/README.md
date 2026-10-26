# OGAS Desktop

Electron shell for the authenticated local OGAS platform. The renderer has no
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

Smoke screenshots are written to `tests/output/`. Packaging is documented in
[`docs/integration/DESKTOP.md`](../../docs/integration/DESKTOP.md).
