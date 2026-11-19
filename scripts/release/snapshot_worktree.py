"""Archive actual tracked/untracked source, never reconstruct it from Git HEAD.

Restore only into a new empty directory. Ignored dependencies, credentials and
runtime data are excluded; reproducible dependencies use the retained locks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT)


def snapshot(output: Path) -> None:
    output.mkdir(parents=True, exist_ok=False)
    names = set(git("ls-files", "--cached", "--others", "--exclude-standard", "-z").decode().split("\0")) - {""}
    names.update(name for name in ("apps/desktop/build/icon.ico", "apps/desktop/build/icon.png") if (ROOT / name).is_file())
    records = []
    with zipfile.ZipFile(output / "source.zip", "x", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(names):
            source = ROOT / name
            if not source.is_file():
                continue
            data = source.read_bytes()
            archive.writestr(name, data)
            records.append({"path": name, "size": len(data), "sha256": digest(data)})
        # Detect concurrent writes before accepting this snapshot.
        for record in records:
            if digest((ROOT / record["path"]).read_bytes()) != record["sha256"]:
                raise RuntimeError(f"Worktree changed during snapshot: {record['path']}")
    manifest = {"schema": "ogas.worktree-baseline.v1", "head_reference_only": git("rev-parse", "HEAD").decode().strip(),
                "archive_sha256": digest((output / "source.zip").read_bytes()), "files": records}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (output / "git-status.txt").write_bytes(git("status", "--short"))
    (output / "tracked-working.patch").write_bytes(git("diff", "--binary", "HEAD"))
    print(json.dumps({"output": str(output), "files": len(records), "archive_sha256": manifest["archive_sha256"]}))


def restore(baseline: Path, destination: Path) -> None:
    if destination.exists() and any(destination.iterdir()):
        raise ValueError("Restore requires a new or empty directory; never overlay another worktree")
    manifest = json.loads((baseline / "manifest.json").read_text(encoding="utf-8"))
    archive_path = baseline / "source.zip"
    if digest(archive_path.read_bytes()) != manifest["archive_sha256"]:
        raise ValueError("Archive checksum mismatch")
    with zipfile.ZipFile(archive_path) as archive:
        for record in manifest["files"]:
            target = (destination / record["path"]).resolve()
            if not target.is_relative_to(destination.resolve()):
                raise ValueError("Unsafe archive member")
            data = archive.read(record["path"])
            if digest(data) != record["sha256"] or len(data) != record["size"]:
                raise ValueError(f"Member checksum mismatch: {record['path']}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    print(f"Restored and verified {len(manifest['files'])} files to {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--restore", type=Path, help="Baseline to restore into output")
    args = parser.parse_args()
    restore(args.restore, args.output) if args.restore else snapshot(args.output)
