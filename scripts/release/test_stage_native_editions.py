"""Package two synthetic build outputs through the release assembly path."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.release import stage_native_editions as stage
from scripts.release.certify_desktop_460 import certify, EVIDENCE
from iag.platform import native_editions
from iag.platform.native_editions import (
    LOADER_EXE, RUNTIME_DLL, select_edition, sha256,
)
from iag.rules.parser import Node
from iag.rules.prebuilt import ARCHIVE, MANIFEST


def fixture_build(base, name, payload, *, features):
    build = base / name
    build.mkdir()
    exe = build / "game.exe"
    exe.write_bytes(payload)
    digest = sha256(exe)
    (build / RUNTIME_DLL).write_bytes(b"stand-in DLL\0sha256:" + digest.encode() + b"\0")
    (build / LOADER_EXE).write_bytes(b"stand-in loader")
    manifest = build / "manifest.json"
    manifest.write_text(json.dumps({
        "schema_version": 1, "profile_id": name, "platform": "windows-x64",
        "binary": {"size": len(payload), "sha256": digest, "pe_timestamp": "0x1"},
    }), encoding="utf-8")
    evidence = build / "proof.txt"
    evidence.write_text("synthetic fixture evidence", encoding="utf-8")
    record = build / "record.json"
    record.write_text(json.dumps({
        "schema": "ogas.edition.v1", "profile_id": name, "status": "adaptation_baseline",
        "game": {"profile_id": name, "version": name, "steam_build": "fixture",
                 "exe_sha256": digest, "exe_size": len(payload), "pe_timestamp": "0x1"},
        "ogas": {"version": "fixture", "installer_sha256": None},
        "package": [{"role": "manifest", "path": str(manifest), "sha256": sha256(manifest)}],
        "features": [{"action": name, "level": "test_instance", "evidence": ["fixture"]} for name in features],
        "evidence": [{"id": "fixture", "path": str(evidence), "sha256": sha256(evidence)}],
    }), encoding="utf-8")
    return (build, record), exe


def mock_native_binaries(monkeypatch):
    def dump(argv):
        exe = Path(argv[0]).parent / "game.exe"
        assert argv[1:] == ["--dump-manifest"]
        return json.dumps({"platform": "windows-x64", "build_id": f"sha256:{sha256(exe)}",
                           "tools": [{"action_type": "move_fleet"}]}).encode()

    def probe(argv, **kwargs):
        assert argv[1:3] == ["launch", "--result"] and len(argv) == 4
        Path(argv[3]).write_text(json.dumps({
            "schema": "ogas.game_launch_result.v1", "process_created": False,
        }), encoding="utf-8")
        return SimpleNamespace(returncode=2)

    monkeypatch.setattr(stage.subprocess, "check_output", dump)
    monkeypatch.setattr(stage.subprocess, "run", probe)


def test_stage_seals_two_editions_and_selects_each_exactly(tmp_path, monkeypatch):
    mock_native_binaries(monkeypatch)
    first, game_a = fixture_build(tmp_path, "fixture-first", b"1234", features=["move_fleet", "build"])
    second, game_b = fixture_build(tmp_path, "fixture-second", b"4321", features=["start_research"])
    out = tmp_path / "native_runtime"
    paths = stage.collect_editions(out, [first, second], [], tmp_path, "fixture-product")
    assert len(paths) == 10
    for exe, profile, actions in [(game_a, "fixture-first", ("move_fleet", "build_building")),
                                  (game_b, "fixture-second", ("start_research",))]:
        edition, _, details = select_edition(exe, out)
        assert edition.profile_id == profile and edition.actions == actions
        assert details["status"] == "matched"
        assert edition.record["ogas"]["version"] == "fixture-product"
    checksums = (out / stage.CHECKSUMS).read_text(encoding="utf-8").splitlines()
    assert set(checksums) == {f"{sha256(path)}  {path.relative_to(out).as_posix()}" for path in paths}


def test_stage_rejects_wrong_dll_and_leaves_no_partial_adapter_root(tmp_path, monkeypatch):
    mock_native_binaries(monkeypatch)
    build, _ = fixture_build(tmp_path, "fixture-edition", b"build identity", features=["move_fleet"])
    (build[0] / RUNTIME_DLL).write_bytes(b"wrong build")
    out = tmp_path / "native_runtime"
    with pytest.raises(ValueError, match="does not embed the Edition build"):
        stage.collect_editions(out, [build], [], tmp_path, "fixture-product")
    assert not out.exists()


def test_staged_rule_companions_are_sealed_without_affecting_edition_selection(tmp_path, monkeypatch):
    mock_native_binaries(monkeypatch)
    profile = "fixture-edition"
    build, exe = fixture_build(tmp_path, profile, b"game identity", features=["start_research"])
    game = tmp_path / "vanilla"
    common = game / "common" / "buildings"
    common.mkdir(parents=True)
    (common / "base.txt").write_text("base_building = { value = 1 }", encoding="utf-8")
    (game / "checksum_manifest.txt").write_text("fixture manifest", encoding="utf-8")

    class FixtureParser:
        identity = "release-test"

        def parse(self, text, path=""):
            return (Node("base_building", children=(Node("value", value="1"),)),)

    out = tmp_path / "native_runtime"
    paths = stage.collect_editions(out, [build], [], tmp_path, "fixture-product",
                                   rules_games={profile: (game, exe)}, rules_parser=FixtureParser())
    assert {path.name for path in paths} == {*stage.PACKAGE_FILES, MANIFEST, ARCHIVE}
    assert (out / stage.CHECKSUMS).read_text(encoding="utf-8") == stage.sha256sums(out, paths)
    edition, _, details = select_edition(exe, out)
    assert (edition.actions, details["status"]) == (("start_research",), "matched")
    assert sha256(out / profile / RUNTIME_DLL) == sha256(build[0] / RUNTIME_DLL)
    assert sha256(out / profile / LOADER_EXE) == sha256(build[0] / LOADER_EXE)

    (out / profile / ARCHIVE).write_bytes(b"damaged cache")
    with pytest.raises(ValueError, match="[Aa]rchive|[Cc]hecksum"):
        stage.verify_rules_indexes(out, scratch=tmp_path)
    assert select_edition(exe, out)[2]["status"] == "matched"
    (out / profile).rename(out / "wrong-profile")
    assert select_edition(exe, out)[2]["status"] == "packages_unavailable"


@pytest.mark.parametrize("role", ["runtime_dll", "loader"])
@pytest.mark.parametrize("build_name", ["rc6", "r13", "r25"])
def test_manual_desktop_status_cannot_follow_a_different_payload(tmp_path, monkeypatch, role, build_name):
    mock_native_binaries(monkeypatch)
    profile = native_editions.WINDOWS_460_PROFILE
    build, exe = fixture_build(tmp_path, profile, b"game identity",
                              features=["start_research", "build_building", "move_fleet"])
    out = tmp_path / "native_runtime"
    stage.collect_editions(out, [build], [], tmp_path, "fixture-product")
    directory = out / profile
    for item in EVIDENCE.values():
        path = tmp_path / item
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Synthetic proof", encoding="utf-8")
    assert not certify(directory, tmp_path)
    assert select_edition(exe, out)[2]["selected"]["status"] == "adaptation_baseline"
    digest_table = {"rc6": "WINDOWS_460_DESKTOP_PAYLOAD", "r13": "WINDOWS_460_R13_DESKTOP_PAYLOAD",
                    "r25": "WINDOWS_460_R25_DESKTOP_PAYLOAD"}[build_name]
    monkeypatch.setattr(native_editions, digest_table, {
        key: sha256(directory / native_editions.ARTIFACTS[key]) for key in ("runtime_dll", "loader")
    })
    path = directory / native_editions.EDITION_RECORD
    if build_name != "rc6":
        assert not certify(directory, tmp_path)
        record = json.loads(path.read_bytes())
        record["status"] = "edition"
        record["desktop_acceptance"] = {
            "r13": native_editions.WINDOWS_460_R13_DESKTOP_ACCEPTANCE,
            "r25": native_editions.WINDOWS_460_R25_DESKTOP_ACCEPTANCE,
        }[build_name]
        for feature in record["features"]:
            feature["level"] = "user_desktop"
        path.write_text(json.dumps(record), encoding="utf-8")
    else:
        assert certify(directory, tmp_path)
    assert select_edition(exe, out)[2]["selected"]["status"] == "edition"
    artifact = directory / native_editions.ARTIFACTS[role]
    artifact.write_bytes(artifact.read_bytes() + b"replacement")
    assert select_edition(exe, out)[2]["selected"] is None
    record = json.loads(path.read_bytes())
    next(row for row in record["package"] if row["role"] == role)["sha256"] = sha256(artifact)
    path.write_text(json.dumps(record), encoding="utf-8")
    edition, _, details = select_edition(exe, out)
    assert details["selected"]["status"] == "adaptation_baseline"
    assert edition.actions == ()
    assert not certify(directory, tmp_path)
