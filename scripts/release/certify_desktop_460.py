"""Attach the approved T-156 manual desktop evidence to its staged package."""
import argparse
import json
from pathlib import Path

from iag.platform.native_editions import EDITION_RECORD, matches_460_desktop_payload, read_package, sha256

MANUAL_ACTIONS = {"start_research", "build_building", "move_fleet"}
EVIDENCE = {
    "t156-manual-ordinary": "sol/T-156/r7/save-evidence.json",
    "t156b-manual-ordinary": "sol/T-156/r16/save-evidence.json",
    "t162-independent-readback": "sol/T-162/OBSERVATIONS.json",
}


def certify(directory, team):
    package = read_package(directory)
    record = package.record
    entries = {row["role"]: row for row in record["package"]}
    if not matches_460_desktop_payload(package.profile_id, entries):
        return False
    if set(package.actions) != MANUAL_ACTIONS:
        raise ValueError("Desktop acceptance must preserve the three approved manual actions")
    evidence = [{"id": key, "path": path, "sha256": sha256(team / path)} for key, path in EVIDENCE.items()]
    record.update(
        status="edition",
        status_reason="Passed T-156 and T-156b ordinary-mode desktop acceptance with a live model, independently read back in T-162.",
        desktop_acceptance="windows_460_single_player_manual",
        evidence=evidence,
        features=[{**feature, "level": "user_desktop", "evidence": list(EVIDENCE)}
                  for feature in record["features"]],
    )
    (directory / EDITION_RECORD).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--team", type=Path, required=True)
    args = parser.parse_args()
    if not certify(args.package, args.team):
        print("This payload has no matching 4.6.0 desktop evidence. Keeping its existing baseline.")
