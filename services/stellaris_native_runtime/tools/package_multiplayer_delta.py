"""Package only changes against the immutable dirty-source snapshot, not HEAD."""
import argparse
import difflib
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    baseline = json.loads((args.baseline / "manifest.json").read_text())
    archive = args.baseline / "source.zip"
    assert digest(archive.read_bytes()) == baseline["archive_sha256"]
    names = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=args.root)
    paths = set(names.decode().split("\0")) | {item["path"] for item in baseline["files"]}
    args.output.mkdir(parents=True, exist_ok=False)
    changes, patches = [], []
    with zipfile.ZipFile(archive) as old, zipfile.ZipFile(args.output / "changed-source.zip", "w", zipfile.ZIP_DEFLATED) as output:
        previous = set(old.namelist())
        for name in sorted(paths):
            if not name or name.startswith((".runtime-evidence/", ".pytest_cache/")):
                continue
            path = args.root / name
            if path.exists() and not path.is_file():
                continue
            before = old.read(name) if name in previous else None
            after = path.read_bytes() if path.exists() else None
            if before == after:
                continue
            if any(b"\0" in data for data in (before, after) if data is not None):
                raise ValueError(f"Unexpected binary delta: {name}")
            changes.append({"path": name, "baseline_sha256": digest(before) if before is not None else None,
                            "final_sha256": digest(after) if after is not None else None})
            if after is not None:
                output.writestr(name, after)
            patches.append(f"diff --git a/{name} b/{name}\n")
            if before is None:
                patches.append("new file mode 100644\n")
            elif after is None:
                patches.append("deleted file mode 100644\n")
            patches.extend(difflib.unified_diff((before or b"").decode().replace("\r\n", "\n").splitlines(keepends=True),
                (after or b"").decode().replace("\r\n", "\n").splitlines(keepends=True),
                fromfile=f"a/{name}" if before is not None else "/dev/null",
                tofile=f"b/{name}" if after is not None else "/dev/null"))
    patch = "".join(patches).replace("\r\n", "\n")
    (args.output / "focused.patch").write_text(patch, encoding="utf-8", newline="\n")
    manifest = {"schema": "ogas.multiplayer-delta.v1", "baseline_archive_sha256": baseline["archive_sha256"],
                "reference_head_only": baseline["head_reference_only"], "changes": changes,
                "source_zip_sha256": digest((args.output / "changed-source.zip").read_bytes()),
                "patch_sha256": digest((args.output / "focused.patch").read_bytes())}
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
