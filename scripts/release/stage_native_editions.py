"""Assemble and verify exact native adapters for the Windows desktop bundle."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
SERVICE = ROOT / "services" / "stellaris_native_runtime"
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(SERVICE / "tools" / "version_port"))

from edition_check import check, source_bytes
from iag.platform.native_editions import (
    ARTIFACTS, EDITION_RECORD, LOADER_EXE, PE_MANIFEST, PROFILE_ID, RUNTIME_DLL, TOOL_MANIFEST,
    edition_identity, manifest_identity, read_object, read_package, sha256, supported_actions,
)
from iag.rules import prebuilt

PACKAGE_FILES = (*ARTIFACTS.values(), TOOL_MANIFEST, EDITION_RECORD)
RULES_ARTIFACTS = {"rules_index_manifest": prebuilt.MANIFEST, "rules_index": prebuilt.ARCHIVE}
CHECKSUMS = "SHA256SUMS"


def _source_bytes(entry):
    return source_bytes(entry, ROOT)


def _require_check(record, root, team):
    result = check(record, root, team)
    if not result["ok"]:
        raise ValueError("Edition verification failed: " + "; ".join(result["errors"]))


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _copy_edition(build, source_record, destination, team, version, *, prebuilt=False):
    record = read_object(source_record)
    generated = {"runtime_dll", "loader", "tool_manifest", *RULES_ARTIFACTS}
    sources = [entry for entry in record["package"] if entry["role"] not in generated]
    manifest_entry, = (entry for entry in sources if entry["role"] == "manifest")
    already_staged = prebuilt and (build / EDITION_RECORD).is_file()
    manifest_bytes = ((build / PE_MANIFEST).read_bytes() if already_staged else _source_bytes(manifest_entry))
    profile, size, exe_sha = edition_identity(record, json.loads(manifest_bytes))
    supported_actions(record)
    package = destination / profile
    package.mkdir()
    (package / PE_MANIFEST).write_bytes(manifest_bytes)
    if prebuilt:
        if (build / PE_MANIFEST).read_bytes() != manifest_bytes:
            raise ValueError(f"Prebuilt PE manifest differs from the Edition source for {profile}")
        shutil.copy2(build / TOOL_MANIFEST, package / TOOL_MANIFEST)
    else:
        tools = subprocess.check_output([str(build / "iag_native_runtime_action_contract_test.exe"), "--dump-manifest"])
        (package / TOOL_MANIFEST).write_bytes(tools)
    tools = read_object(package / TOOL_MANIFEST)
    if tools.get("platform") != "windows-x64" or tools.get("build_id") != f"sha256:{exe_sha}" or not tools.get("tools"):
        raise ValueError(f"Compiled tool manifest differs from the Edition build {profile}")
    for name in (RUNTIME_DLL, LOADER_EXE):
        shutil.copy2(build / name, package / name)
    embedded_build = f"sha256:{exe_sha}".encode("ascii") + b"\0"
    if embedded_build not in (package / RUNTIME_DLL).read_bytes():
        raise ValueError(f"Runtime DLL does not embed the Edition build identity for {profile}")

    with TemporaryDirectory(dir=destination, prefix="verify-") as temp:
        verification = Path(temp)
        original = []
        for entry in sources:
            raw = manifest_bytes if entry["role"] == "manifest" else _source_bytes(entry)
            file = verification / entry["role"]
            file.write_bytes(raw)
            original.append({**entry, "path": str(file)})
        _require_check({**record, "package": original}, verification, team)

        probe = verification / "launch-contract-probe.json"
        code = subprocess.run([str(package / LOADER_EXE), "launch", "--result", str(probe)],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=20).returncode
        result = read_object(probe)
        if code != 2 or result.get("schema") != "ogas.game_launch_result.v1" or result.get("process_created") is not False:
            raise ValueError(f"Loader did not satisfy the non-launching contract probe for {profile}")
        roles = ARTIFACTS | {"tool_manifest": TOOL_MANIFEST}
        original_entries = {entry["role"]: entry for entry in record["package"]}
        artifacts = []
        for role, name in roles.items():
            recorded = original_entries.get(role, {})
            digest = sha256(package / name)
            if recorded.get("sha256") and digest != recorded["sha256"]:
                raise ValueError(f"Compiled artifact hash differs from the Edition record for {profile}: {role}")
            artifact = {"role": role, "path": name, "sha256": digest,
                        "source": recorded.get("source") if role == "manifest" else "release build"}
            if role == "manifest":
                artifact["source_path"] = recorded.get("source_path") or recorded["path"]
            artifacts.append(artifact)
        record["package"] = [entry for entry in sources if entry["role"] != "manifest"] + artifacts
        game = record["game"]
        record["ogas"] = {**record["ogas"], "version": version, "installer_sha256": None}
        record["edition_name"] = f"OGAS {version} for Stellaris {game['version']} (Windows, Steam build {game['steam_build']})"
        _write_json(package / EDITION_RECORD, record)
        check_rows = [entry for entry in original if entry["role"] != "manifest"] + artifacts
        _require_check({**record, "package": check_rows}, package, team)
    read_package(package)
    return size, exe_sha


def sha256sums(root, paths):
    rows = sorted((path.relative_to(root).as_posix(), sha256(path)) for path in paths)
    return "".join(f"{digest}  {name}\n" for name, digest in rows)


def write_sha256sums(root, paths):
    output = root / CHECKSUMS
    output.write_text(sha256sums(root, paths), encoding="utf-8")
    return output


def collect_editions(destination, builds, packages, team, version, *, rules_games=None, rules_parser=None):
    destination = destination.resolve()
    if destination.exists() and any(destination.iterdir()):
        raise ValueError(f"Native destination must be empty: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    inputs = [(Path(build).resolve(), Path(record).resolve(), False) for build, record in builds]
    for source in packages:
        source = source.resolve()
        profile, *_ = manifest_identity(read_object(source / PE_MANIFEST))
        record = source / EDITION_RECORD
        if not record.is_file():
            record = SERVICE / "versions" / "editions" / f"{profile}.json"
        inputs.append((source, record, True))
    with TemporaryDirectory(dir=destination.parent, prefix="native-stage-") as temp:
        staged = Path(temp) / destination.name
        staged.mkdir()
        identities = set()
        for build, record, prebuilt in inputs:
            identity = _copy_edition(build, record, staged, team, version, prebuilt=prebuilt)
            if identity in identities:
                raise ValueError("Two Edition records match the same executable size and SHA-256")
            identities.add(identity)
        if rules_games is not None:
            _stage_rules_indexes(staged, rules_games, rules_parser, Path(temp))
            verify_rules_indexes(staged, scratch=Path(temp))
        paths = bundle_artifacts(staged)
        write_sha256sums(staged, paths)
        if destination.exists():
            destination.rmdir()
        staged.rename(destination)
        return [destination / path.relative_to(staged) for path in paths]


def _stage_rules_indexes(root, games, parser, scratch):
    directories = {directory.name: directory for directory in root.iterdir() if directory.is_dir()}
    if games.keys() != directories.keys():
        raise ValueError(f"Rules inputs must match the staged Editions: {', '.join(sorted(directories))}")
    for profile, (game_root, executable) in games.items():
        directory = directories[profile]
        package = read_package(directory)
        record = package.record
        with TemporaryDirectory(dir=scratch, prefix="build-rules-") as temp:
            entries = prebuilt.build_bundle(game_root=game_root, game_version=record["game"]["version"],
                                           game_executable=executable, parser=parser, output=directory,
                                           scratch=Path(temp), expected_game_sha256=package.game_sha256)
        record["package"].extend(entries)
        _write_json(directory / EDITION_RECORD, record)
        print(f"rules_seed={profile} bytes={(directory / prebuilt.ARCHIVE).stat().st_size}", flush=True)


def _rules_entries(package):
    entries = [row for row in package.record["package"] if row["role"] in RULES_ARTIFACTS]
    if entries and (len(entries) != len(RULES_ARTIFACTS)
                    or {row["role"]: row["path"] for row in entries} != RULES_ARTIFACTS):
        raise ValueError(f"Invalid rules index companion entries for {package.profile_id}")
    return entries


def verify_rules_indexes(root, *, scratch):
    for directory in sorted(path for path in root.iterdir() if path.is_dir()):
        package = read_package(directory)
        entries = _rules_entries(package)
        if entries:
            verified = prebuilt.verify_bundle(directory, expected_game_sha256=package.game_sha256, scratch=scratch)
            if {row["role"]: row["sha256"] for row in verified} != {row["role"]: row["sha256"] for row in entries}:
                raise ValueError(f"Rules index companion hash differs from the Edition for {package.profile_id}")


def bundle_artifacts(root):
    paths = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir():
            continue
        package = read_package(directory)
        record = next(entry for entry in package.record["package"] if entry["role"] == "tool_manifest")
        if record["path"] != TOOL_MANIFEST or record["sha256"] != sha256(directory / TOOL_MANIFEST):
            raise ValueError(f"Packaged tool manifest hash mismatch: {directory.name}")
        paths.extend(directory / name for name in PACKAGE_FILES)
        paths.extend(directory / row["path"] for row in _rules_entries(package))
    return paths
