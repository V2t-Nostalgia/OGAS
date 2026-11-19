"""Archive bounded experiment evidence and report, never terminate, live PIDs."""
import argparse
import hashlib
import json
from pathlib import Path
import tarfile
import time
from headless_experiment import identity, write_new


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    if root.name != "ogas-multiplayer-20261115":
        raise ValueError("Expected the explicitly assigned experiment root")
    files, processes = set(), []
    for manifest_path in root.glob("r*/session.json"):
        run = manifest_path.parent
        session = json.loads(manifest_path.read_text())
        for kind in ("game", "xvfb"):
            expected = session[kind]
            try:
                actual = identity(expected["pid"])
                state = "live_owned" if actual == expected else "pid_reused_not_owned"
            except FileNotFoundError:
                actual, state = None, "exited"
            processes.append({"run": run.name, "kind": kind, "expected": expected, "actual": actual, "state": state})
        for pattern in ("session.json", "control-*.json", "mp-*.json", "acceptance-*.json",
                        "runtime.log", "headless.log", "game.log", "commands.jsonl", "*.png"):
            files.update(run.glob(pattern))
        logs = run / "home/.local/share/Paradox Interactive/Stellaris/logs"
        for name in ("error.log", "game.log", "pdxsdk.log", "system.log"):
            if (logs / name).is_file():
                files.add(logs / name)
    files.update(p for p in (root / "evidence").glob("*") if p.is_file())
    for build in ("build452-final", "build454-final"):
        log = root / build / "Testing/Temporary/LastTest.log"
        if log.is_file():
            files.add(log)
    files.update(root.glob("headless*-lab*/manifest.json"))
    stamp = time.time_ns()
    report = {"schema": "ogas.multiplayer-evidence.v1", "root": str(root), "processes": processes,
              "resources": {name: Path("/proc/pressure", name).read_text() for name in ("memory", "io")},
              "meminfo": Path("/proc/meminfo").read_text(), "files": []}
    archive = root / f"evidence-export-{stamp}.tar.gz"
    with tarfile.open(archive, "x:gz") as output:
        for path in sorted(files):
            data = path.read_bytes()
            report["files"].append({"path": str(path.relative_to(root)), "size": len(data),
                                    "sha256": hashlib.sha256(data).hexdigest()})
            output.add(path, arcname=str(path.relative_to(root)), recursive=False)
    report["archive"] = str(archive)
    report["archive_sha256"] = hashlib.file_digest(archive.open("rb"), "sha256").hexdigest()
    report_path = root / f"evidence-export-{stamp}.json"
    write_new(report_path, report)
    print(json.dumps({"report": str(report_path), "archive": str(archive),
                      "sha256": report["archive_sha256"], "files": len(report["files"]),
                      "live_owned": [p for p in processes if p["state"] == "live_owned"]}, indent=2))


if __name__ == "__main__":
    main()
