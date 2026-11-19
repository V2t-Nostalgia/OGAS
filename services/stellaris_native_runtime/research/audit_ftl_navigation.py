"""Replay archived native query evidence without loading or contacting a game."""

import argparse
import hashlib
import json
import tarfile
from collections import Counter
from pathlib import Path

from iag.stellaris.execution.native_navigation import NativeNavigation


def audit(path: Path) -> dict:
    counts = Counter()
    path_modes = Counter()
    frame = None
    with tarfile.open(path) as archive:
        summary = json.load(archive.extractfile("summary.json"))
        if not summary["game_state_identical"] or summary["native_posts"] or summary["game_steps"]:
            raise ValueError("Archive is not a state-preserving query experiment")
        for member in archive.getmembers():
            if not member.name.startswith("path-") or not member.name.endswith(".json"):
                continue
            if not member.isfile() or member.size > 524288:
                raise ValueError("Unexpected query evidence member")
            record = json.load(archive.extractfile(member))
            navigation = NativeNavigation.model_validate(record["result"])
            current = (navigation.world_identity, navigation.instance_id, navigation.game_date_before)
            if frame is not None and current != frame:
                raise ValueError("Query archive crosses worlds or game dates")
            frame = current
            projected = navigation.decision_summary()
            assert not projected["execution_authorized"]
            assert not {"offset", "next_offset", "continuation", "sdk_fingerprint", "world_identity"} & projected.keys()
            counts["queries"] += 1
            counts["routes_found"] += navigation.native_path_found
            path_modes.update({node.bypass.type for node in navigation.nodes if node.bypass})
            if navigation.active_moves and navigation.active_moves.status == "native_predicates":
                counts["jump_positive"] += navigation.active_moves.jump_drive.available_now
                counts["catapult_positive"] += navigation.active_moves.quantum_catapult.available_now
    if counts["queries"] != summary["requests"]:
        raise ValueError("Archived successful query count disagrees with experiment summary")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"archive": str(path), "sha256": digest, "counts": dict(counts),
            "routes_by_observed_bypass": dict(path_modes), "original_state_preserved": True,
            "replay_native_calls": 0, "replay_posts": 0, "execution_qualified": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = [audit(path) for path in args.archives]
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(results, stream, indent=2)
    print(json.dumps(results, indent=2))
