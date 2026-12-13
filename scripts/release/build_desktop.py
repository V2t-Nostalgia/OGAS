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
from tempfile import TemporaryDirectory

from stage_native_editions import (
    CHECKSUMS, bundle_artifacts, collect_editions, sha256sums, verify_rules_indexes, write_sha256sums,
)

ROOT = Path(__file__).resolve().parents[2]
DESKTOP = ROOT / "apps" / "desktop"
SPEC = ROOT / "scripts" / "release" / "iag_platform_backend.spec"
BACKEND_ENTRY = ROOT / "apps" / "platform_backend" / "__main__.py"
BACKEND_STAGE = ROOT / "dist" / "platform-backend"
BUILD_ROOT = ROOT / "build" / "desktop"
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
CWTOOLS_FINAL_SHA256 = "8f814593500d453006c3bc12eb2636ab791daef92c6159bf7e03ebd2250a0e27"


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


def build_native(python: str, binary: Path) -> Path:
    stage = BUILD_ROOT / "native-package"
    safe_remove(stage, BUILD_ROOT)
    run([
        "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-File", str(ROOT / "scripts" / "build" / "Build-StellarisNativeRuntime.ps1"),
        "-StellarisExe", str(binary.resolve()), "-Python", python,
        "-OutputRoot", str(stage), "-BuildRoot", str(BUILD_ROOT / "native-cmake"),
    ])
    return stage


def native_destination(backend=BACKEND_STAGE) -> Path:
    internal = backend / "_internal"
    return (internal if internal.is_dir() else backend) / "native_runtime"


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


def verify_bundle(*, require_installer: bool = True) -> None:
    packaged = ROOT / "dist" / "desktop" / "win-unpacked" / "resources" / "backend"
    executable = packaged / "ogas-platform-backend.exe"
    if not executable.is_file():
        raise BuildError(f"Packaged backend is missing: {executable}")
    from PyInstaller.archive.readers import CArchiveReader
    from iag.stellaris.execution.product_actions import PREFIX, PRODUCT_ACTIONS

    reader = CArchiveReader(str(executable))
    embedded = next(name for name in reader.toc if name.lower().endswith(".pyz"))
    modules = reader.open_embedded_archive(embedded).toc
    hooks = {value.split(":", 1)[0] for action in PRODUCT_ACTIONS.values()
             for value in vars(action).values()
             if isinstance(value, str) and value.startswith(PREFIX) and ":" in value}
    if missing := hooks - modules.keys():
        raise BuildError("Packaged action hook modules missing: " + ", ".join(sorted(missing)))
    print("Packaged action hooks: " + ", ".join(sorted(hooks)))
    renderer = ROOT / "dist" / "desktop" / "win-unpacked" / "resources" / "app.asar"
    if not renderer.is_file():
        raise BuildError("Packaged renderer archive is missing")
    run(["node", "tools/verify-bundle.cjs", str(renderer)], cwd=DESKTOP)
    cwtools = packaged / "resources" / "rules-parser" / "CwtoolsBridge.exe"
    if not cwtools.is_file():
        raise BuildError("Self-contained CWTools bridge is missing from the packaged backend")
    staged_cwtools = BACKEND_STAGE / "resources" / "rules-parser" / cwtools.name
    if sha256(cwtools) != sha256(staged_cwtools):
        raise BuildError("Packaged CWTools bridge differs from the parser used for release staging")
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
    if require_installer and not installers:
        raise BuildError("NSIS installer was not produced")
    if not require_installer:
        installers = []
    for installer in installers:
        print(f"installer={installer} size={installer.stat().st_size} sha256={sha256(installer)}")
    native = native_destination(packaged)
    staged = native_destination()
    if native.is_dir() != staged.is_dir():
        raise BuildError("Packaged adapter root differs from the verified staging root")
    artifacts = []
    if native.is_dir():
        BUILD_ROOT.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=BUILD_ROOT, prefix="verify-frozen-rules-") as scratch:
            verify_rules_indexes(native, scratch=Path(scratch))
        artifacts = bundle_artifacts(native)
        sums = sha256sums(native, artifacts)
        if any((directory / CHECKSUMS).read_text(encoding="utf-8") != sums for directory in (staged, native)):
            raise BuildError("Packaged adapter inventory or bytes differ from the verified SHA256SUMS")
        artifacts.append(native / CHECKSUMS)
    write_sha256sums(ROOT / "dist" / "desktop", installers + artifacts)
    print(f"backend={executable} sha256={sha256(executable)}")
    print(f"cwtools={cwtools} sha256={sha256(cwtools)}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--skip-npm-install", action="store_true")
    parser.add_argument("--skip-backend-build", action="store_true")
    native = parser.add_mutually_exclusive_group(required=True)
    native.add_argument("--stellaris-exe", type=Path, help="Exact Windows PE to build the bundled runtime for")
    native.add_argument("--native-package", type=Path, action="append", help="Prebuilt adapter package (repeatable)")
    native.add_argument("--native-build", type=Path, nargs=2, action="append", metavar=("BUILD", "EDITION"),
                        help="CMake artifact directory and its Edition record (repeatable)")
    native.add_argument("--skip-native", action="store_true", help="Build an observation-only package")
    rules = parser.add_mutually_exclusive_group()
    rules.add_argument("--skip-cwtools", action="store_true")
    rules.add_argument("--cwtools-bridge", type=Path, help="Stage a separately rebuilt self-contained rules parser")
    parser.add_argument("--rules-game", action="append", nargs=3, metavar=("PROFILE", "DATA_ROOT", "EXE"),
                        help="Exact Edition profile, vanilla rules data directory and game executable (repeatable)")
    parser.add_argument("--skip-optional-module", action="store_true")
    parser.add_argument("--skip-frozen-smoke", action="store_true")
    packaging = parser.add_mutually_exclusive_group()
    packaging.add_argument("--skip-installer", action="store_true")
    packaging.add_argument("--dir-only", action="store_true", help="Produce and verify the unpacked app without NSIS")
    parser.add_argument("--stage-native-only", type=Path, help="Stage the adapter root without building an installer")
    parser.add_argument("--team", type=Path, default=ROOT / ".ogas-team", help="Edition evidence directory")
    arguments = parser.parse_args()
    try:
        version = json.loads((DESKTOP / "package.json").read_text(encoding="utf-8"))["version"]
        builds = arguments.native_build or []
        packages = arguments.native_package or []
        game_inputs = arguments.rules_game or []
        rules_games = {profile: (Path(root).resolve(strict=True), Path(exe).resolve(strict=True))
                       for profile, root, exe in game_inputs}
        if len(rules_games) != len(game_inputs):
            parser.error("Each --rules-game profile must be unique")
        if rules_games and (arguments.skip_native or arguments.skip_cwtools or arguments.stage_native_only):
            parser.error("--rules-game requires a staged native adapter and CWTools in a desktop build")
        if not (rules_games or arguments.skip_native or arguments.skip_cwtools or arguments.stage_native_only):
            parser.error("Supply one --rules-game for each Edition in the desktop build")
        if arguments.stage_native_only:
            if arguments.skip_native or arguments.stellaris_exe:
                parser.error("--stage-native-only requires --native-build or --native-package")
            copied = collect_editions(arguments.stage_native_only, builds, packages, arguments.team.resolve(), version)
            print(f"native={arguments.stage_native_only} files={len(copied)}")
            return 0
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
        cwtools = arguments.cwtools_bridge
        if cwtools is None and not arguments.skip_cwtools:
            cwtools = stage_cwtools_bridge(arguments.python)
        rules_parser = copy_cwtools_to_backend(cwtools) if cwtools else None
        if rules_parser:
            print(f"cwtools_packaged={rules_parser}")
        destination = native_destination()
        if arguments.stellaris_exe:
            packages = [build_native(arguments.python, arguments.stellaris_exe)]
        safe_remove(destination, destination.parent)
        if not arguments.skip_native:
            copied = collect_editions(destination, builds, packages, arguments.team.resolve(), version,
                                      rules_games=rules_games or None, rules_parser=rules_parser)
            print(f"native={destination} files={len(copied)}")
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
            target = (["--dir", "--win", "--config.win.signAndEditExecutable=false"]
                      if arguments.dir_only else ["--win", "nsis"])
            run(["npx", "electron-builder", "--config", "electron-builder.config.cjs",
                 *target, "--x64", "--publish", "never"], cwd=DESKTOP)
            verify_bundle(require_installer=not arguments.dir_only)
            if not arguments.skip_frozen_smoke:
                run(["npm", "run", "test:packaged"], cwd=DESKTOP)
        return 0
    except (BuildError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"BuildError: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
