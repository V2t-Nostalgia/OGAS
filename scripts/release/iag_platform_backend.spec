# -*- mode: python ; coding: utf-8 -*-
"""Bundle the authenticated platform backend for the OGAS desktop installer."""

from pathlib import Path
import json
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules


SPEC_ROOT = Path(SPECPATH).resolve()
PROJECT_ROOT = SPEC_ROOT.parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
ENTRYPOINT = PROJECT_ROOT / "apps" / "platform_backend" / "__main__.py"
bootstraps = globals().get("BACKEND_BOOTSTRAPS", [])
if candidate_file := os.environ.get("OGAS_ACCEPTANCE_CANDIDATE"):
    # Freeze the selected action set into the executable, never read it from a
    # player's environment or the writable runtime directory at launch.
    candidate = json.loads(Path(candidate_file).read_text(encoding="utf-8"))
    if (candidate["build_id"] != os.environ["OGAS_DESKTOP_BUILD_ID"]
            or not candidate["actions"] or not candidate["runtime"]):
        raise SystemExit("Incomplete acceptance candidate or mismatched desktop build")
    bootstrap = Path(workpath) / "ogas_acceptance_build.py"
    bootstrap.write_text(
        "from iag.platform import native_editions as _editions\n"
        f"_editions.ACCEPTANCE_BUILD = {candidate!r}\n", encoding="utf-8")
    bootstraps = [*bootstraps, str(bootstrap)]
sys.path.insert(0, str(PROJECT_ROOT / "modules" / "galaxy_meeting"))

if not ENTRYPOINT.is_file():
    raise SystemExit(f"Platform backend entrypoint is missing: {ENTRYPOINT}")


def modules(package: str) -> list[str]:
    return [
        name
        for name in collect_submodules(package)
        if ".tests" not in name and not name.endswith(".tests")
    ]


hiddenimports = []
for package in (
    "iag.platform",
    "iag.harness",
    "iag.military",
    "iag.diplomacy",
    "iag.rules",
    "iag.applications",
    "iag.stellaris.execution",
    "ogas_galaxy_meeting",
):
    # iag.military.research contains the production allocation, stability,
    # formation and joint-planning algorithms, not optional experiments.
    hiddenimports.extend(modules(package))
hiddenimports.extend([
    "apps.platform_backend",
    "cryptography",
    "pydantic",
    "openai",
    "anthropic",
])

# Test fixtures are development material and stay out of the shipped backend.
datas = collect_data_files("iag", excludes=["**/tests/**"])
datas.extend([
    (str(PROJECT_ROOT / "content_packs"), "content_packs"),
    (str(PROJECT_ROOT / "plugins"), "plugins"),
])
try:
    from PyInstaller.utils.hooks import collect_all

    pydivert_datas, pydivert_binaries, pydivert_hidden = collect_all("pydivert")
    datas.extend(pydivert_datas)
    hiddenimports.extend(pydivert_hidden)
except Exception:
    pydivert_binaries = []
monty_datas, monty_binaries, monty_hidden = collect_all("pydantic_monty")
datas.extend(monty_datas)
from importlib.metadata import files
worker = next(f.locate().resolve() for f in files("pydantic_monty_runtime") if f.name == "monty.exe")
pydivert_binaries.append((str(worker), "."))
pydivert_binaries.extend(monty_binaries)
hiddenimports.extend(monty_hidden)

a = Analysis(
    [*bootstraps, str(ENTRYPOINT)],
    pathex=[str(PROJECT_ROOT), str(SRC_ROOT), str(PROJECT_ROOT / "modules" / "galaxy_meeting")],
    binaries=pydivert_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6",
        "pytest",
        "tkinter",
        "torch",
        "tensorflow",
        "transformers",
        "sklearn",
        "scipy",
        "matplotlib",
        "pandas",
    ],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ogas-platform-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="platform-backend",
)
