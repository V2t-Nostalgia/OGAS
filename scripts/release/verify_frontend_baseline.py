"""Verify a restored source baseline, building only inside that isolated tree.

Run AFTER snapshot_worktree.py --restore. Includes the current Python backend,
not an older dist executable. No installer publication, game, or model calls.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("restored", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--electron-zip", type=Path, help="Optional official ZIP verified against the installed npm package checksums")
    args = parser.parse_args()
    root = args.restored.resolve()
    evidence = args.evidence.resolve()
    if (root / ".git").exists() or root == Path(__file__).resolve().parents[2]:
        raise ValueError("Use a standalone restored snapshot, never the shared worktree")
    evidence.mkdir(parents=True, exist_ok=False)
    desktop = root / "apps/desktop"
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, [root, root / "src", root / "modules/galaxy_meeting"])),
                   "PYTHONUTF8": "1", "OGAS_PYTHON": sys.executable, "CSC_IDENTITY_AUTO_DISCOVERY": "false"}
    environment.pop("ELECTRON_RUN_AS_NODE", None)
    versions = {dist.metadata["Name"]: dist.version for dist in importlib.metadata.distributions() if dist.metadata["Name"]}
    (evidence / "python-environment.json").write_text(json.dumps({"python": sys.version, "packages": versions}, indent=2), encoding="utf-8")
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    commands = [
        ("npm-ci", [npm, "ci", "--no-audit", "--no-fund"], desktop),
        ("unit", [npm, "test"], desktop),
        ("backend-tests", [sys.executable, "-m", "pytest", "src/iag/platform/tests/test_bridge.py", "-q", "--import-mode=importlib", f"--junitxml={evidence / 'backend.xml'}"], root),
        ("source-electron", [npm, "run", "test:smoke"], desktop),
        ("freeze-backend", [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(root / "dist"), "--workpath", str(root / "build/desktop/pyinstaller"), "scripts/release/iag_platform_backend.spec"], root),
        ("optional-modules", [sys.executable, "-c", "from scripts.release.build_desktop import stage_optional_modules; stage_optional_modules()"], root),
        ("pack", [npm, "run", "pack"], desktop),
        ("packaged-electron", [npm, "run", "test:packaged"], desktop),
    ]
    results = []
    for name, command, cwd in commands:
        start = time.monotonic()
        print(f"START {name}", flush=True)
        with (evidence / f"{name}.log").open("wb") as log:
            result = subprocess.run(command, cwd=cwd, env=environment, stdout=log, stderr=subprocess.STDOUT, check=False)
        results.append({"name": name, "command": command, "cwd": str(cwd), "exit_code": result.returncode, "seconds": time.monotonic() - start})
        (evidence / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"END {name} exit={result.returncode}", flush=True)
        if result.returncode:
            raise SystemExit(result.returncode)
        if name == "npm-ci" and args.electron_zip:
            package = desktop / "node_modules/electron"
            version = json.loads((package / "package.json").read_text())["version"]
            filename = f"electron-v{version}-win32-x64.zip"
            expected = json.loads((package / "checksums.json").read_text())[filename]
            actual = hashlib.sha256(args.electron_zip.read_bytes()).hexdigest()
            if actual != expected:
                raise ValueError("Electron ZIP does not match the locked npm package checksum")
            target = package / "dist"
            target.mkdir(exist_ok=False)
            with zipfile.ZipFile(args.electron_zip) as archive:
                for entry in archive.infolist():
                    if not (target / entry.filename).resolve().is_relative_to(target.resolve()):
                        raise ValueError("Unsafe Electron ZIP member")
                archive.extractall(target)
            (package / "path.txt").write_text("electron.exe", encoding="utf-8")
            (evidence / "electron-artifact.json").write_text(json.dumps({"file": filename, "sha256": actual, "verified_against": "locked electron/checksums.json"}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
