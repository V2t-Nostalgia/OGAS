"""Version selection never relaxes either ELF identity check."""
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import headless_experiment as headless


@pytest.mark.parametrize("version", ["4.5.2", "4.5.4"])
def test_exact_identity_requires_hash_and_build_id(version):
    sha, build = headless.EXACT_BUILDS[version]
    for actual_sha, actual_build, valid in (
        (sha, build, True),
        ("0" * 64, build, False),
        (sha, "0" * 40, False),
        ("0" * 64, "0" * 40, False),
    ):
        with patch.object(headless, "sha256", return_value=actual_sha), patch.object(
            headless.subprocess, "check_output", return_value=f"Build ID: {actual_build}\n"
        ):
            if valid:
                assert headless.verify_game_identity(Path("stellaris"), version) == (sha, build)
            else:
                with pytest.raises(RuntimeError, match="identity mismatch"):
                    headless.verify_game_identity(Path("stellaris"), version)


def test_versions_cannot_substitute_for_one_another():
    old_sha, old_build = headless.EXACT_BUILDS["4.5.2"]
    with patch.object(headless, "sha256", return_value=old_sha), patch.object(
        headless.subprocess, "check_output", return_value=f"Build ID: {old_build}\n"
    ), pytest.raises(RuntimeError, match="4.5.4 binary identity mismatch"):
        headless.verify_game_identity(Path("stellaris"), "4.5.4")


def test_unknown_version_is_not_autoaccepted():
    with pytest.raises(KeyError):
        headless.verify_game_identity(Path("stellaris"), "4.5.5")


@pytest.mark.parametrize("version", ["4.5.2", "4.5.4"])
def test_reload_preserves_exact_manifest_version(version):
    sha, build = headless.EXACT_BUILDS[version]
    manifest = {"game_sha256": sha, "build_id": build}
    assert headless.manifest_game_version(manifest) == version
    manifest["game_version"] = "4.5.5"
    with pytest.raises(ValueError, match="exact ELF"):
        headless.manifest_game_version(manifest)


def test_reload_rejects_mixed_build_identity():
    with pytest.raises(ValueError, match="exact ELF"):
        headless.manifest_game_version({"game_sha256":headless.EXACT_BUILDS["4.5.2"][0],
                                       "build_id":headless.EXACT_BUILDS["4.5.4"][1]})
