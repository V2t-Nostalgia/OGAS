#!/usr/bin/env python3
"""Build the exact 4.5.4 port in a new source directory; retain GPL provenance."""
import argparse
import json
import shutil
import subprocess
from pathlib import Path

from headless_experiment import sha256, verify_game_identity, write_new
from headless_guard import patch_headless_guard

BASE_COMMIT = "a4b81339ba1f25b33e7e01aee822dd7b307744f7"


def build(source, output, binary):
    verify_game_identity(binary, "4.5.4")
    head = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    if head != BASE_COMMIT:
        raise ValueError("Use the pinned OGAS upstream source with the disconnect fix")
    status = subprocess.check_output(["git", "-C", str(source), "diff", "HEAD", "--", "headless.c"], text=True)
    if status:
        raise ValueError("Pinned headless.c has local changes; refusing an ambiguous patch base")
    output.mkdir(parents=True, exist_ok=False)
    assets = Path(__file__).parent / "headless"
    for name in ("headless.c", "LICENSE"):
        shutil.copy2(source / name, output / name)
    for name in ("recovered_symbols.h", "stellaris_4_5_4_symbols.h", "stellar-headless-4.5.4.patch"):
        shutil.copy2(assets / name, output / name)
    patch = str((output / "stellar-headless-4.5.4.patch").resolve())
    subprocess.run(["git", "apply", "--check", patch], cwd=output, check=True)
    subprocess.run(["git", "apply", patch], cwd=output, check=True)
    generated = output / "headless.c"
    generated.write_text(patch_headless_guard(generated.read_text()))
    argv = ["gcc", "-O2", "-Wall", "-shared", "-fPIC",
            '-DOGAS_RECOVERED_SYMBOLS="stellaris_4_5_4_symbols.h"',
            "-o", "headless-4.5.4.so", "headless.c", "-ldl", "-lpthread", "-lcrypto"]
    subprocess.run(argv, cwd=output, check=True)
    result = {"upstream":"https://github.com/MattMills/stellar-headless", "license":"GPL-3.0",
              "ogas_baseline_commit":head, "game_sha256":sha256(binary), "command":argv,
              "files":{p.name:sha256(p) for p in output.iterdir() if p.is_file()}}
    write_new(output / "build-manifest.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.source.resolve(), args.output.resolve(), args.binary.resolve()), indent=2))


if __name__ == "__main__":
    main()
