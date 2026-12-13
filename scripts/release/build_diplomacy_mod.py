#!/usr/bin/env python3
"""Build the original OGAS diplomacy companion, excluding retired carrier code."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from iag.version import semver  # noqa: E402 - the release version comes from iag.__version__

VERSION = semver()
FILES = (
    "common/casus_belli/00_ogas_diplomatic_dispute.txt",
    "common/war_goals/00_ogas_diplomatic_dispute.txt",
    "common/scripted_effects/ogas_diplomatic_dispute_effects.txt",
    "events/ogas_diplomatic_dispute_events.txt",
    "interface/ogas_diplomatic_dispute.gfx",
    "localisation/english/ogas_diplomatic_dispute_l_english.yml",
    "localisation/simp_chinese/ogas_diplomatic_dispute_l_simp_chinese.yml",
    "docs/DIPLOMACY_DISPUTE.md",
)
DESCRIPTOR = f'''version="{VERSION}"
tags={{ "Gameplay" "Utilities" }}
name="OGAS Diplomacy Runtime / OGAS 外交运行时"
supported_version="4.5.*"
'''


def build(output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    destination = output / f"OGAS-Diplomacy-Runtime-{VERSION}.zip"
    hashes = {name: hashlib.sha256((ROOT / "stellaris_mod" / name).read_bytes()).hexdigest()
              for name in FILES}
    # Stable member order/timestamps make identical source produce identical ZIPs.
    members = {
        "ogas_diplomacy.mod": (DESCRIPTOR + 'path="mod/ogas_diplomacy"\n').encode("utf-8"),
        "ogas_diplomacy/descriptor.mod": DESCRIPTOR.encode("utf-8"),
        **{"ogas_diplomacy/" + name: (ROOT / "stellaris_mod" / name).read_bytes() for name in FILES},
        "README.txt": (
            "Extract into Documents/Paradox Interactive/Stellaris/mod (or the Linux Stellaris user-data mod directory).\n"
            "Enable OGAS Diplomacy Runtime in the current playset and restart Stellaris.\n"
            "This package contains only OGAS diplomacy rules; it contains no retired carrier or game files.\n"
            "OGAS must have authorized single-player Native capabilities to grant CBs and declare wars.\n"
        ).encode("utf-8"),
    }
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(members.items()):
            member = zipfile.ZipInfo(name, date_time=(2026, 10, 23, 0, 0, 0))
            member.create_system = 3
            member.compress_type = zipfile.ZIP_DEFLATED
            member.external_attr = 0o644 << 16
            archive.writestr(member, data)
    result = {"archive": str(destination), "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
              "source_files": hashes}
    destination.with_suffix(".sha256").write_text(f"{result['sha256']}  {destination.name}\n", encoding="utf-8")
    destination.with_suffix(".manifest.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "diplomacy-mod")
    print(json.dumps(build(parser.parse_args().output), indent=2))
