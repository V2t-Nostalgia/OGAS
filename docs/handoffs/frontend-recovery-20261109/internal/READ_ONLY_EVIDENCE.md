# Read-only Audit Evidence

Date: 2026-11-09. Repository:
`C:/Users/KaiserReich/PycharmProjects/imperial-auto-governor-execution-broker`.

## Current checks

| Check | Observed result |
|---|---|
| HEAD | `9b8a91dd3d9e118c869fb94c83eed2056da53885` |
| Branch status | `main...origin/main [ahead 23]`, dirty tracked and untracked files |
| Recovered manifest comparison | 75 paths exist; 73 SHA-256 matches; 2 changed |
| Changed recovered paths | `apps/platform_backend/__main__.py`, `src/iag/platform/service.py` |
| Seven named historical gaps | All remain absent from the Bridge tree |
| Explicit ES module syntax check | Node v24.19.0; 33 Bridge JS files, 32 parse, 1 fails |
| Failure | `apps/desktop/bridge/js/logic/military.js:149`, unexpected `||` after a nullish-coalescing expression |

The manifest was obtained by parsing `claude-snapshot-01.json`, then parsing its
`stdout` JSON and reading `manifest.files`. Each current file was hashed with
PowerShell `Get-FileHash -Algorithm SHA256`. No restored file was written.

Syntax input was piped from each `bridge/js/**/*.js` file to
`node --input-type=module --check`. This parses without importing or running the
application. A preceding ordinary file-mode `node --check` returned zero for
military.js; that invocation is retained here as an inconclusive diagnostic,
not as a passing ES-module result.

## Historical evidence inspected

Base: `.runtime-evidence/phase2-4.5.2-20261021-01/non-native-20261026/`.

- `claude-snapshot-01.json`: captured manifest and archive identity.
- `claude-bridge-tests.log`: 63 tests, 60 pass, 3 fail; exact syntax, preference,
  and signed-zero failures.
- `claude-recovery-tests.xml`: tests=83, failures=1, errors=0, skipped=1;
  discovery failure `263 != 1`; real-save test skipped.
- `claude-recovery.tar.gz`, restore-result, missing-file report, backups and
  original integration report remain present. Their existence is not a new
  acceptance run.

Historical archive SHA-256 recorded by recovery:
`10f57275137a307a598440b4d9e3a462ac9d9392c16e56f606d5d1fb8134b2d0`.

## Deliberately unexecuted validation

Python Bridge tests create saves, SQLite stores, threads and a loopback HTTP
server. Desktop tests include temporary file writes and child processes. Smoke
tests launch Electron; the development harness starts the actual backend;
capture writes screenshots; packaging writes dist artifacts. None was invoked
in this read-only audit. No new claim about runtime success follows from source
presence or old logs.

The inventory/search probes included two nonexistent guessed Harness paths and
Windows literal-glob rg errors; subsequent searches used actual directories.
These were inspection-command errors, not application failures.

An additional read-only Win32_Process query found no local Electron/Python/Node/
backend process whose visible command line matched the repository or platform
backend names. This is a bounded local observation, not a remote-server or
inaccessible-process census. No process was stopped or started. Historical
smoke screenshots dated October 25 are present under desktop/tests/output;
they were not treated as images of the later Bridge. No entries were returned
by the dist-directory listing; a fresh packaged build was not established.

One documentation patch failed its context check and applied no files; the
traceability document was subsequently added successfully. No application
source was part of either patch.
