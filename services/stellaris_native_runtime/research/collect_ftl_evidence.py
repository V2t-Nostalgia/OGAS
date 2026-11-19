#!/usr/bin/env python3
"""Read-only, build-pinned FTL disassembly collection. Never loads game code."""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

ELF_SHA256 = "1c4c79a0ef8af7b984b797606373eb68b60fe421e4ef54c20e12e4a9398ba86b"
PATTERNS = (
    r"^CFleetPath::",
    r"^CJumpDriveFleetOrder::",
    r"^CQuantumCatapultFleetOrder::",
    r"^CBypass::",
    r"^CBypassBaseOrder::",
    r"^CUseBypassOrder::",
    r"^CUseBypassCommand::",
    r"^CQueueFleetOrderCommand::",
    r"^CQueueFleetOrdersCommand::",
    r"^CJumpDriveFleetOrderButton::(OnClick|CanClick|IsValid)",
    r"^CQuantumCatapultFleetOrderButton::(OnClick|CanClick|IsValid)",
    r"^CFleet::(GetPath|CalcJumpDrive|HasJumpDrive|GetCoordinateOrigin|QueueOrder|SetOrder)",
    r"^CGalacticObject::.*(Relay|Catapult)",
    r"^CPathCache::FindPath",
    r"^FindFleetPath\(",
    r"^CFindFleetPathResultPolicy::",
    r"^CPath<CGalacticObject>::",
)


def collect(binary: Path, output: Path) -> dict:
    with binary.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != ELF_SHA256:
        raise ValueError("unqualified ELF identity")
    output.mkdir(parents=True, exist_ok=False)
    symbols = subprocess.check_output(["nm", "-nSC", str(binary)], text=True)
    (output / "symbols.txt").write_text(symbols, encoding="utf-8")
    entries = []
    addresses = set()
    for line in symbols.splitlines():
        match = re.fullmatch(r"([0-9a-f]+) ([0-9a-f]+) [tTwW] (.+)", line)
        if not match or not any(re.search(p, match[3]) for p in PATTERNS):
            continue
        address, size = int(match[1], 16), int(match[2], 16)
        if address in addresses:
            continue
        addresses.add(address)
        if not 0 < size <= 65536:
            raise ValueError(f"unbounded function size: {match[3]}")
        text = subprocess.check_output(
            [
                "objdump",
                "-d",
                "-C",
                "-M",
                "intel",
                f"--start-address={address}",
                f"--stop-address={address + size}",
                str(binary),
            ],
            text=True,
        )
        filename = f"{address:x}.asm"
        (output / filename).write_text(text, encoding="utf-8")
        entries.append(
            {
                "name": match[3],
                "address": address,
                "size": size,
                "file": filename,
                "sha256": hashlib.sha256(text.encode()).hexdigest(),
            }
        )
    manifest = {
        "binary": str(binary),
        "elf_sha256": digest,
        "functions": entries,
        "native_calls": 0,
        "process_launches": 0,
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest = collect(args.binary, args.output)
    print(
        json.dumps(
            {
                "output": str(args.output),
                "functions": len(manifest["functions"]),
                "elf_sha256": manifest["elf_sha256"],
            }
        )
    )
