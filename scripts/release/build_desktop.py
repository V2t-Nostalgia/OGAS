#!/usr/bin/env python3
"""Build the Windows Electron installer and its bundled Python backend."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DESKTOP = ROOT / "apps" / "desktop"
SPEC = ROOT / "scripts" / "release" / "iag_platform_backend.spec"
BACKEND_ENTRY = ROOT / "apps" / "platform_backend" / "__main__.py"
BACKEND_STAGE = ROOT / "dist" / "platform-backend"
BUILD_ROOT = ROOT / "build" / "desktop"
NATIVE_CANDIDATES = (
    ROOT / "build" / "stellaris_native_runtime" / "windows-x64" / "dist",
    ROOT / "services" / "stellaris_native_runtime" / "build" / "windows-x64" / "dist",
)
OPTIONAL_MODULES = ROOT / "modules"
OPTIONAL_STAGE = ROOT / "dist" / "desktop-optional-modules"
RUNTIME_STAGE = ROOT / "dist" / "desktop-resources"
CWTOOLS_PROJECT = (
    ROOT
    / "services"
    / "stellaris_native_runtime"
    / "tools"
    / "script_candidates"
    / "parser"
    / "CwtoolsBridge.csproj"
)
CWTOOLS_FINAL_SHA256 = "59f0a4c5213f6445145e0ecce3a3681cd3fa1423a22b36f2765608dce0d3e5d7"


class BuildError(RuntimeError):
    pass


def run(command: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    command = list(command)
    if os.name == "nt" and command and command[0] in {"npm", "npx"}:
        resolved = shutil.which(command[0] + ".cmd") or shutil.which(command[0])
        if not resolved:
            raise BuildError(f"Required command is not on PATH: {command[0]}")
        command[0] = resolved
    print("+", " ".join(command), flush=True)
    result = subprocess.run(command, cwd=cwd, env=env, check=False)
    if result.returncode:
        raise BuildError(f"Command failed ({result.returncode}): {' '.join(command)}")


def safe_remove(path: Path, parent: Path) -> None:
    resolved = path.resolve()
    resolved_parent = parent.resolve()
    if resolved.parent != resolved_parent:
        raise BuildError(f"Refusing to remove unsafe path: {resolved}")
    if resolved.is_symlink():
        raise BuildError(f"Refusing to remove symlink: {resolved}")
    if resolved.exists():
        shutil.rmtree(resolved)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def bundled_python(python: str) -> None:
    if not BACKEND_ENTRY.is_file():
        raise BuildError(f"Platform backend entrypoint is missing: {BACKEND_ENTRY}")
    if not (ROOT / "src" / "iag" / "platform").is_dir():
        raise BuildError("src/iag/platform is missing")
    run(
        [
            python,
            "-c",
            "import pydantic_monty, pydivert; print('monty-and-pydivert-ok')",
        ],
        env={**os.environ, "PYTHONPATH": os.pathsep.join((str(ROOT), str(ROOT / "src")))},
    )
    BUILD_ROOT.mkdir(parents=True, exist_ok=True)
    safe_remove(BACKEND_STAGE, ROOT / "dist")
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join((str(ROOT), str(ROOT / "src")))
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    run(
        [
            python,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--distpath",
            str(ROOT / "dist"),
            "--workpath",
            str(BUILD_ROOT / "pyinstaller"),
            str(SPEC),
        ],
        env=environment,
    )
    executable = BACKEND_STAGE / "ogas-platform-backend.exe"
    if not executable.is_file():
        raise BuildError(f"Expected backend executable was not produced: {executable}")


def native_artifacts() -> Path | None:
    for candidate in NATIVE_CANDIDATES:
        if not candidate.is_dir():
            continue
        files = sorted(
            path
            for path in candidate.rglob("*")
            if path.is_file()
            and path.suffix.lower() in {".dll", ".exe", ".json"}
            and "tests" not in path.parts
        )
        if files:
            return candidate
    return None


def copy_native(source: Path) -> list[Path]:
    internal = BACKEND_STAGE / "_internal"
    destination = (internal if internal.is_dir() else BACKEND_STAGE) / "native_runtime"
    destination.mkdir(parents=True, exist_ok=True)
    copied = []
    for path in sorted(source.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".dll", ".exe", ".json"}:
            continue
        if "tests" in path.parts:
            continue
        relative = path.relative_to(source)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        copied.append(target)
    if copied:
        (destination / "BUNDLE_MANIFEST.json").write_text(
            json.dumps(
                {
                    "note": "Native artifacts are bundled for discovery; execution remains gated by backend verification and session authorization.",
                    "files": [
                        {
                            "path": path.relative_to(destination).as_posix(),
                            "sha256": sha256(path),
                            "size": path.stat().st_size,
                        }
                        for path in copied
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return copied


def stage_cwtools_bridge(python: str) -> Path:
    output = RUNTIME_STAGE / "cwtools"
    safe_remove(output, RUNTIME_STAGE)
    output.mkdir(parents=True, exist_ok=True)
    if not CWTOOLS_PROJECT.is_file():
        raise BuildError(f"CWTools bridge project is missing: {CWTOOLS_PROJECT}")
    published = ROOT / "dist" / "rules-parser" / "CwtoolsBridge.exe"
    if published.is_file():
        digest = sha256(published)
        if digest != CWTOOLS_FINAL_SHA256:
            raise BuildError(f"Final CWTools bridge checksum mismatch: {digest}")
        print(f"cwtools_bridge={published} size={published.stat().st_size} sha256={digest}")
        return published
    else:
        dotnet = shutil.which("dotnet")
        if not dotnet:
            raise BuildError("Final CWTools bridge is absent and dotnet SDK is unavailable")
        run(
            [
                dotnet,
                "publish",
                str(CWTOOLS_PROJECT),
                "-c",
                "Release",
                "-r",
                "win-x64",
                "--self-contained",
                "true",
                "-p:PublishSingleFile=true",
                "-p:PublishTrimmed=false",
                "-p:IncludeNativeLibrariesForSelfExtract=true",
                "-o",
                str(output),
            ]
        )
    executable = output / "CwtoolsBridge.exe"
    if not executable.is_file():
        raise BuildError("Self-contained CWToolsBridge.exe was not produced")
    print(f"cwtools_bridge={executable} size={executable.stat().st_size} sha256={sha256(executable)}")
    return executable


def copy_cwtools_to_backend(source: Path) -> Path:
    destination = BACKEND_STAGE / "resources" / "rules-parser"
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / "CwtoolsBridge.exe"
    shutil.copy2(source, target)
    license_source = CWTOOLS_PROJECT.parent / "CWTOOLS_LICENSE.txt"
    if license_source.is_file():
        shutil.copy2(license_source, destination / "CWTOOLS_LICENSE.txt")
    return target


def ensure_npm_dependencies() -> None:
    lock = DESKTOP / "package-lock.json"
    if not lock.is_file():
        raise BuildError("apps/desktop/package-lock.json is missing")
    run(["npm", "ci", "--no-audit", "--no-fund"], cwd=DESKTOP)
    electron = DESKTOP / "node_modules" / "electron" / "dist" / "electron.exe"
    if not electron.is_file():
        installer = DESKTOP / "node_modules" / "electron" / "install.js"
        if not installer.is_file():
            raise BuildError("Electron postinstall script is missing")
        run(["node", str(installer)], cwd=DESKTOP)
    if not electron.is_file():
        raise BuildError("Electron binary is still unavailable after install")


def stage_optional_modules() -> list[dict[str, object]]:
    safe_remove(OPTIONAL_STAGE, ROOT / "dist")
    OPTIONAL_STAGE.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, object]] = []
    source = OPTIONAL_MODULES / "galaxy_meeting"
    manifest_path = source / "module.json"
    if not manifest_path.is_file():
        (OPTIONAL_STAGE / "module-archives.json").write_text(
            json.dumps({"schema": "ogas.optional_modules.v1", "modules": []}, indent=2) + "\n",
            encoding="utf-8",
        )
        return records
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    version = str(manifest["version"])
    filename = f"galaxy_meeting-{version}.zip"
    target = OPTIONAL_STAGE / filename
    published = source / "dist" / filename
    if published.is_file():
        with zipfile.ZipFile(published) as archive:
            packaged_manifest = json.loads(archive.read("module.json").decode("utf-8"))
            if packaged_manifest.get("module_id") != manifest.get("module_id"):
                raise BuildError("Published optional-module ZIP has the wrong manifest identity")
        shutil.copy2(published, target)
    else:
        entries = [
            manifest_path,
            source / "PROVENANCE.md",
            source / "LICENSE",
        ]
        entries.extend(
            path
            for path in sorted((source / "ogas_galaxy_meeting").rglob("*.py"))
            if "__pycache__" not in path.parts and "tests" not in path.parts
        )
        widget = source / "widget"
        if widget.is_dir():
            entries.extend(sorted(path for path in widget.iterdir() if path.is_file()))
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in entries:
                info = zipfile.ZipInfo(path.relative_to(source).as_posix(), date_time=(2026, 10, 21, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                archive.writestr(info, path.read_bytes())
    record = {
        "module_id": str(manifest["module_id"]),
        "version": version,
        "filename": filename,
        "sha256": sha256(target),
        "size": target.stat().st_size,
    }
    records.append(record)
    (OPTIONAL_STAGE / "module-archives.json").write_text(
        json.dumps({"schema": "ogas.optional_modules.v1", "modules": records}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"optional_module={target} sha256={record['sha256']}")
    return records


def verify_bundle() -> None:
    packaged = ROOT / "dist" / "desktop" / "win-unpacked" / "resources" / "backend"
    executable = packaged / "ogas-platform-backend.exe"
    if not executable.is_file():
        raise BuildError(f"Packaged backend is missing: {executable}")
    renderer = ROOT / "dist" / "desktop" / "win-unpacked" / "resources" / "app.asar"
    if not renderer.is_file():
        raise BuildError("Packaged renderer archive is missing")
    run(["node", "tools/verify-bundle.cjs", str(renderer)], cwd=DESKTOP)
    cwtools = packaged / "resources" / "rules-parser" / "CwtoolsBridge.exe"
    if not cwtools.is_file():
        raise BuildError("Self-contained CWTools bridge is missing from the packaged backend")
    optional = ROOT / "dist" / "desktop" / "win-unpacked" / "resources" / "optional-modules"
    optional_index = optional / "module-archives.json"
    if not optional_index.is_file():
        raise BuildError("Optional-module resource index is missing")
    optional_manifest = json.loads(optional_index.read_text(encoding="utf-8"))
    for entry in optional_manifest.get("modules", []):
        archive = optional / Path(str(entry.get("filename", ""))).name
        if not archive.is_file() or sha256(archive) != entry.get("sha256"):
            raise BuildError(f"Optional module archive failed bundle verification: {archive}")
    forbidden = [
        path
        for path in packaged.rglob("*")
        if path.name in {"desktop-settings.json", "credentials.json", "agent_config.json"}
    ]
    if forbidden:
        raise BuildError("User configuration leaked into backend resources:" + ", ".join(map(str, forbidden)))
    installers = sorted((ROOT / "dist" / "desktop").glob("OGAS-*-setup.exe"))
    if not installers:
        raise BuildError("NSIS installer was not produced")
    for installer in installers:
        print(f"installer={installer} size={installer.stat().st_size} sha256={sha256(installer)}")
    print(f"backend={executable} sha256={sha256(executable)}")
    print(f"cwtools={cwtools} sha256={sha256(cwtools)}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--skip-npm-install", action="store_true")
    parser.add_argument("--skip-backend-build", action="store_true")
    parser.add_argument("--skip-native", action="store_true")
    parser.add_argument("--skip-cwtools", action="store_true")
    parser.add_argument("--skip-optional-module", action="store_true")
    parser.add_argument("--skip-frozen-smoke", action="store_true")
    parser.add_argument("--skip-installer", action="store_true")
    arguments = parser.parse_args()
    try:
        if not arguments.skip_npm_install:
            ensure_npm_dependencies()
        elif not (DESKTOP / "node_modules" / "electron" / "dist" / "electron.exe").is_file():
            raise BuildError("--skip-npm-install was used but Electron is absent")
        if not arguments.skip_tests:
            run(["npm", "run", "test:all"], cwd=DESKTOP)
        if not arguments.skip_backend_build:
            bundled_python(arguments.python)
        elif not (BACKEND_STAGE / "ogas-platform-backend.exe").is_file():
            raise BuildError("--skip-backend-build was used but no staged backend exists")
        cwtools = None if arguments.skip_cwtools else stage_cwtools_bridge(arguments.python)
        if cwtools:
            print(f"cwtools_packaged={copy_cwtools_to_backend(cwtools)}")
        if not arguments.skip_native:
            source = native_artifacts()
            if source:
                copied = copy_native(source)
                print(f"native={source} files={len(copied)}")
            else:
                print("native=unavailable (no built artifact directory found)")
        if not arguments.skip_optional_module:
            stage_optional_modules()
        elif not OPTIONAL_STAGE.is_dir():
            raise BuildError("--skip-optional-module was used but no optional-module stage exists")
        if not arguments.skip_frozen_smoke:
            run(
                [
                    arguments.python,
                    str(ROOT / "scripts" / "release" / "smoke_frozen_backend.py"),
                    "--backend",
                    str(BACKEND_STAGE / "ogas-platform-backend.exe"),
                ],
                env=os.environ.copy(),
            )
        if not arguments.skip_installer:
            run([arguments.python, str(DESKTOP / "build" / "make_icon.py")], cwd=DESKTOP)
            run(
                ["npx", "electron-builder", "--win", "nsis", "--x64", "--publish", "never"],
                cwd=DESKTOP,
            )
            verify_bundle()
            if not arguments.skip_frozen_smoke:
                run(["npm", "run", "test:packaged"], cwd=DESKTOP)
        return 0
    except (BuildError, OSError, subprocess.SubprocessError) as error:
        print(f"BuildError: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
