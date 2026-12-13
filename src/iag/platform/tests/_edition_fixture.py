"""Small adapter bundles for launch tests. All payloads come from the test."""
from __future__ import annotations

import json
from pathlib import Path

from iag.platform.native_editions import ARTIFACTS, EDITION_RECORD, PE_MANIFEST, sha256


def seal_edition(directory: Path, *, actions=("start_research", "move_fleet", "build_building")):
    manifest = json.loads((directory / PE_MANIFEST).read_text(encoding="utf-8"))
    profile = manifest["profile_id"]
    binary = manifest["binary"]
    record = {
        "schema": "ogas.edition.v1", "profile_id": profile, "status": "adaptation_baseline",
        "game": {"profile_id": profile, "version": manifest.get("game_version", "4.5.4"),
                 "steam_build": "fixture", "exe_size": binary["size"], "exe_sha256": binary["sha256"],
                 "pe_timestamp": binary.get("pe_timestamp")},
        "package": [{"role": role, "path": name, "sha256": sha256(directory / name)}
                    for role, name in ARTIFACTS.items()],
        "evidence": [{"id": "fixture"}],
        "features": [{"action": action, "level": "test_instance", "evidence": ["fixture"]} for action in actions],
    }
    (directory / EDITION_RECORD).write_text(json.dumps(record), encoding="utf-8")
    return record


def write_edition(root, exe, profile="test-profile", *, version="4.5.4", size=None):
    package = root / profile
    package.mkdir(parents=True)
    for role in ("runtime_dll", "loader"):
        (package / ARTIFACTS[role]).write_bytes(role.encode())
    binary = {"size": exe.stat().st_size if size is None else size, "sha256": sha256(exe)}
    manifest = {"schema_version": 1, "profile_id": profile, "platform": "windows-x64",
                "game_version": version, "binary": binary}
    (package / PE_MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    seal_edition(package)
    return package
