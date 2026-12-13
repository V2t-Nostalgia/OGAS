"""Generate the alpha.6 Windows 4.6.0 source Edition for release staging."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from stage_native_editions import ROOT, SERVICE, sha256, _source_bytes
from iag.platform.native_composition import DESKTOP_ROLES
from iag.platform.native_editions import edition_identity, read_object, supported_actions

PROFILE = "stellaris-4.6.0-windows-steam-26639410"
VERSIONS = SERVICE / "versions"
SOURCES = {
    "profile": "stellaris_4_6_0_windows.cpp",
    "manifest": "manifests/stellaris_4_6_0_windows.json",
    "sdk_header": "generated/stellaris_4_6_0_windows_sdk.hpp",
    "offset_witnesses": "witnesses/stellaris_4_6_0_windows_witnesses.json",
}


def source_entry(role, file):
    path = file.relative_to(ROOT).as_posix()
    revision = subprocess.check_output(
        ["git", "log", "-1", "--format=%h", "--", path], cwd=ROOT, text=True,
    ).strip()
    blob = subprocess.check_output(["git", "show", f"HEAD:{path}"], cwd=ROOT)
    entry = {"role": role, "path": path, "sha256": hashlib.sha256(blob).hexdigest(), "source": revision}
    _source_bytes(entry)
    return entry


def generate(team, accepted=None):
    manifest = read_object(VERSIONS / SOURCES["manifest"])
    binary = manifest["binary"]
    game = {"profile_id": PROFILE, "version": "4.6.0", "steam_build": "26639410",
            "exe_sha256": binary["sha256"], "exe_size": binary["size"],
            "pe_timestamp": binary["pe_timestamp"]}
    version = read_object(ROOT / "apps/desktop/package.json")["version"]
    sources = [source_entry(role, VERSIONS / path) for role, path in SOURCES.items()
               if role != "offset_witnesses" or (VERSIONS / path).is_file()]
    roles = ("runtime_dll", "loader", "tool_manifest")
    record = {
        "schema": "ogas.edition.v1",
        "profile_id": PROFILE,
        "edition_name": f"OGAS {version} for Stellaris 4.6.0 (Windows, Steam build 26639410)",
        "status": "adaptation_baseline",
        "status_reason": "Exact-build adapter compiled. Formal test-instance saved-effect evidence is pending.",
        "game": game,
        "ogas": {"version": version, "installer_sha256": None},
        "package": sources + [{"role": role, "path": None, "sha256": None,
                               "source": "recorded at release build"} for role in roles],
        "features": [],
        "evidence": [],
    }
    edition_identity(record, manifest)
    if accepted is None:
        return record

    proof = read_object(accepted)
    edition_identity(proof, manifest)
    if proof["game"] != game or proof["status"] != "adaptation_baseline":
        raise ValueError("Expected the matching 4.6.0 test-instance Edition record")
    team = team.resolve()
    for entry in proof["evidence"]:
        path = (team / entry["path"]).resolve()
        if not path.is_relative_to(team) or sha256(path) != entry["sha256"]:
            raise ValueError(f"Evidence path or hash differs: {entry['path']}")
    actions = supported_actions(proof)
    if set(actions) - DESKTOP_ROLES.keys():
        raise ValueError("Accepted record includes actions without a desktop grant")
    if actions:
        record["status_reason"] = proof["status_reason"]
        record["features"] = [
            {**feature, "action": "build_building" if feature["action"] == "build" else feature["action"]}
            for feature in proof["features"]
        ]
        record["evidence"] = proof["evidence"]
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--accepted-record", type=Path, help="Operator-approved Opus D Edition JSON")
    args = parser.parse_args()
    record = generate(args.team, args.accepted_record)
    args.output.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
