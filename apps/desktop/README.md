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
`test:packaged` runs the same Bridge journey against `dist/desktop/win-unpacked/<product name>.exe`
(`OGAS Alpha.exe` for a prerelease; or pass an executable after `--`). It does not claim live-game acceptance.

Bridge uses browser-native ES modules; no transpiler or separate frontend build
is required. `npm run pack` / `npm run dist` generate icons (Python + Pillow),
package Bridge, then inspect `app.asar` for required resources and absence of
retired renderer/test files. The Python backend must be staged first. The full
Windows release builder is `python scripts/release/build_desktop.py --native-build <build> <edition.json>`
from the repository root. Repeat `--native-build` for each supported game
build and use `--team <evidence-directory>` to verify its Edition record.
`--stage-native-only <native_runtime>` assembles the development layout and
writes its SHA-256 list. Each adapter lives at `native_runtime/<profile_id>/`.
The backend selects a package by exact executable size and SHA-256. Use
`--skip-native` for an observation-only package. Publication is disabled.

Launching Stellaris: the bundled loader only implements `launch` (early load before the
game's entry point, or `--plain`); see `docs/runtime/WINDOWS_EARLY_LOAD.md`. The backend
starts it outside Electron's kill-on-close job object, so closing OGAS never ends the game,
and re-binds that game on restart only after matching its process creation time and runtime
pipe. CWTools restore: this machine's NuGet only lists the Visual Studio offline source; pass
`--source https://api.nuget.org/v3/index.json` to `dotnet restore` with a local
`NUGET_PACKAGES` cache before running the builder.

Release channels: the version in `package.json` decides the identity (`src/channel.js`),
and `electron-builder.config.cjs` builds the installer from it. It must equal the npm form of
`iag.__version__` (`src/iag/__init__.py`, the single release version; a test enforces it).

**Settings › About** and the Windows installer's **Properties › Details › File
description** show the same build ID as the setup filename. By default the ID
is `git-` plus the first 12 characters of the source commit. To label a candidate
explicitly, set `OGAS_DESKTOP_BUILD_ID` (for example `rc12` or
`rc12-stellaris-4.6.2`) before building. This also works in a source archive
without Git metadata. The ID is separate from the release version and channel.

| | Prerelease (`0.6.0-alpha.5`) | Release (`0.6.0`) |
| --- | --- | --- |
| Channel | `alpha` (test channel) | `stable` |
| App ID (uninstall entry, AppUserModelID) | `org.ogas.platform.alpha` | `org.ogas.platform` |
| Product, executable, shortcuts | `OGAS Alpha` | `OGAS` |
| Default per-user install | `%LOCALAPPDATA%\Programs\OGAS Alpha` | `%LOCALAPPDATA%\Programs\OGAS` |
| Uninstall display name | `OGAS Alpha <version>` | `OGAS <version>` |
| `userData` (settings, preferences, packs, `platform-data` with launch records and `dlc_load.json` backups, single-instance lock) | `%APPDATA%\ogas-desktop-alpha` | `%APPDATA%\ogas-desktop` |

A prerelease never reads, writes or migrates the stable channel's data; uninstalling it
removes only its own program directory, shortcuts and uninstall entry (user data is kept,
`deleteAppDataOnUninstall: false`). Source runs (`npm start`) use the channel of the
checked-out version too. `--user-data-dir=<dir>` overrides `userData` for isolated runs.
On Windows the backend connects only to the runtime pipe of the game it launched itself
(PID and creation time verified), so neither channel talks to a game the other launched.

Architecture: [Bridge integration](../../docs/integration/BRIDGE_INTEGRATION.md).
Baseline/restore: [Frontend baseline](../../docs/integration/BRIDGE_BASELINE_20261113.md).
The retired `renderer/` and its private galaxy-map test were removed after saving
the actual incoming worktree. Do not restore that surface as a fallback.
