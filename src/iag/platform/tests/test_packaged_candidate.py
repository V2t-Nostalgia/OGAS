from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from iag.platform import native_editions as editions
from iag.platform.service import PlatformService


def test_batch02_edition_keeps_its_71_actions_outside_the_candidate_switch(tmp_path, monkeypatch):
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_462, authorization_catalog

    profile = editions.WINDOWS_462_PROFILE
    root = tmp_path / profile
    root.mkdir()
    digest = WINDOWS_462.split(":")[1]
    manifest = {"schema_version": 1, "profile_id": profile, "platform": "windows-x64",
                "binary": {"sha256": digest, "size": 47419512}}
    (root / editions.PE_MANIFEST).write_text(json.dumps(manifest), encoding="utf8")
    for name in (editions.RUNTIME_DLL, editions.LOADER_EXE):
        (root / name).write_text("fixture " + name, encoding="utf8")
    pins = {key: editions.sha256(root / name) for key, name in editions.ARTIFACTS.items()}
    approved = editions.WINDOWS_462_BATCH02_ACTIONS
    assert len(approved) == 71 and "merge_fleets" not in approved
    record = {
        "schema": "ogas.edition.v1", "status": "edition", "profile_id": profile,
        "desktop_acceptance": editions.WINDOWS_462_BATCH02,
        "game": {"profile_id": profile, "exe_sha256": digest, "exe_size": 47419512,
                 "version": "4.6.2", "steam_build": "27144646"},
        "package": [{"role": k, "path": filename, "sha256": pins[k]} for k, filename in editions.ARTIFACTS.items()],
        "evidence": [{"id": "official"}, {"id": "development"}],
        "features": [{"action": a, "level": "user_desktop", "evidence": ["official"]} for a in sorted(approved)],
        "acceptance_features": [{"action": a, "level": "test_instance", "evidence": ["development"]}
                                for a in ("merge_fleets", "auto_research")],
    }
    path = root / "edition.json"
    path.write_text(json.dumps(record), encoding="utf8")
    package = editions.read_package(root)
    assert set(package.actions) == approved
    assert PlatformService._release_desktop_actions(package.summary()) == approved
    assert all(not PRODUCT_ACTIONS[a].default_enabled for a in approved)
    frozen = {"build_id": "rc2-stellaris-4.6.2", "profile_id": profile, "runtime": pins,
              "game_sha256": digest, "actions": [*approved, "merge_fleets", "build_outpost"]}
    monkeypatch.setattr(editions, "ACCEPTANCE_BUILD", frozen)
    view = package.summary()
    assert set(view["desktop_verified_actions"]) == approved
    assert PlatformService._release_desktop_actions(view) == approved
    active = editions.candidate_actions(view)
    assert active == approved | {"merge_fleets"}
    rows = authorization_catalog(active, [], None, True, build_id=WINDOWS_462,
                                 edition_actions=approved, development_actions=active)["actions"]
    assert not any(row["granted"] or row["default_enabled"] for row in rows)
    labels = {row["action_type"]: row["capability"]["qualification"] for row in rows}
    assert labels["merge_fleets"] == "development_build"
    assert labels["stop_research"] == "edition"
    monkeypatch.setattr(editions, "ACCEPTANCE_BUILD", dict(frozen, runtime={**pins, "loader": "f" * 64}))
    assert set(package.summary()["actions"]) == approved
    record["features"].append({"action": "merge_fleets", "level": "user_desktop", "evidence": ["official"]})
    path.write_text(json.dumps(record), encoding="utf8")
    with pytest.raises(ValueError, match="BATCH-02"):
        editions.read_package(root)


def test_only_frozen_candidate_intersects_matching_payload_and_selected_actions(tmp_path, monkeypatch):
    runtime = {"manifest": "a" * 64, "runtime_dll": "b" * 64, "loader": "c" * 64}
    record = {
        "game": {"version": "4.6.2", "steam_build": "27144646"},
        "status": "adaptation_baseline", "features": [],
        "package": [{"role": name, "sha256": digest} for name, digest in runtime.items()],
    }
    package = editions.EditionPackage(tmp_path, "example", 100, "d" * 64, record,
                                      ("start_research", "hire_official", "auto_research"))
    frozen = {"build_id": "rc1-stellaris-4.6.2", "profile_id": package.profile_id,
              "game_sha256": package.game_sha256, "runtime": runtime,
              "actions": ["start_research", "hire_official", "merge_fleets"]}
    def enabled(summary):
        service = SimpleNamespace(_desktop_native=True, _desktop_qualification=False,
                                  _selected_edition=lambda: summary,
                                  _release_desktop_actions=PlatformService._release_desktop_actions)
        return PlatformService._edition_native_actions(service)

    monkeypatch.setenv("OGAS_ACCEPTANCE_CANDIDATE", "not-a-runtime-switch")
    assert enabled(package.summary()) == {"start_research"}
    monkeypatch.setattr(editions, "ACCEPTANCE_BUILD", frozen)
    view = package.summary()
    assert view["desktop_verified_actions"] == []
    assert view["acceptance_candidate"] == frozen["build_id"]
    assert enabled(view) == {"start_research", "hire_official"}
    assert enabled(replace(package, game_sha256="0" * 64).summary()) == {"start_research"}
    assert enabled(replace(package, profile_id="other").summary()) == {"start_research"}
    altered = dict(record, package=[*record["package"][:-1], {"role": "loader", "sha256": "1" * 64}])
    assert enabled(replace(package, record=altered).summary()) == {"start_research"}
    monkeypatch.setattr(editions, "ACCEPTANCE_BUILD", None)
    assert enabled(view) == {"start_research"}
