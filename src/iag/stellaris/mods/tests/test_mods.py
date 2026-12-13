"""Playset discovery, storage, Launcher import, materialization and consistency."""

from __future__ import annotations

import hashlib
import json
import sqlite3

import pytest

from iag.stellaris.mods import (
    DescriptorError,
    LauncherImportError,
    MaterializationError,
    PlaysetConflict,
    PlaysetError,
    PlaysetNotFound,
    PlaysetService,
    PlaysetStore,
    compare_loaded_mods,
    discover_mods,
    meta_mods,
    parse_descriptor,
    parse_vdf,
    read_launcher_playsets,
    version_matches,
)
from iag.stellaris.mods.service import ModEnvironment
from iag.stellaris.mods.tests.mods_fixtures import ModWorld, descriptor_text


@pytest.fixture
def world(tmp_path):
    return ModWorld(tmp_path)


def service_for(world, tmp_path, version="4.5.4"):
    return PlaysetService(tmp_path / "ogas-data" / "mods",
                          lambda: ModEnvironment(world.user, world.libraries, version))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# -- descriptors and Steam libraries ------------------------------------------

def test_descriptor_parses_lists_and_repeated_replace_paths():
    parsed = parse_descriptor(descriptor_text("Mod", path="C:/x", extra=
        'dependencies={\n\t"Base Mod"\n}\nreplace_path="common/a"\nreplace_path="common/b"\n').encode("utf-8-sig"))
    assert (parsed.name, parsed.path, parsed.supported_version) == ("Mod", "C:/x", "4.5.*")
    assert parsed.tags == ("Gameplay",) and parsed.dependencies == ("Base Mod",)
    assert parsed.replace_paths == ("common/a", "common/b")


@pytest.mark.parametrize("raw", [b'name="a"\nname="b"\n', b'name={ x={ y } }\n', b'name=\n', b'"a" "b"', b"\xff\xfe"])
def test_descriptor_rejects_malformed_documents(raw):
    with pytest.raises(DescriptorError):
        parse_descriptor(raw)


@pytest.mark.parametrize("supported, game, expected", [
    ("4.5.*", "4.5.4", True), ("v4.5.*", "Cygnus v4.5.4", True), ("4.5.4", "4.5.4", True),
    ("4.4.*", "4.5.4", False), ("3.*", "4.5.4", False), ("4.5", "4.5.4", False),
    (None, "4.5.4", None), ("4.5.*", None, None), ("latest", "4.5.4", None),
])
def test_supported_version_matching(supported, game, expected):
    assert version_matches(supported, game) is expected


def test_libraryfolders_lists_every_library(world):
    assert world.libraries == (world.steam, world.library2)
    assert parse_vdf('"a"\n{\n\t"b"\t"c\\\\d"\n}\n') == {"a": {"b": "c\\d"}}


# -- discovery ------------------------------------------------------------------

def test_discovery_reports_local_workshop_and_pending_descriptors(world):
    world.local_mod("my_local", "My Local")
    world.workshop_mod("100", "Registered Workshop")
    world.workshop_mod("200", "Unregistered Workshop", library=world.library2, registry=False)
    world.workshop_mod("300", "Old Workshop", supported="3.*")
    before = sorted(p.name for p in (world.user / "mod").iterdir())
    catalog = discover_mods(world.user, steam_libraries=world.libraries, game_version="4.5.4")
    assert sorted(p.name for p in (world.user / "mod").iterdir()) == before, "discovery must not write"
    local, reg, pending, old = (catalog.get(m) for m in ("local:my_local.mod", "steam:100", "steam:200", "steam:300"))
    assert (local.source, local.registry_path, local.descriptor_kind, local.status) == (
        "local", "mod/my_local.mod", "user", "ok")
    assert (reg.registry_path, reg.descriptor_kind) == ("mod/ugc_100.mod", "user")
    assert (pending.registry_path, pending.descriptor_kind, pending.status) == (
        "mod/ogas_ugc_200.mod", "pending_generation", "ok")
    assert old.version_status == "mismatch" and reg.version_status == "match"


def test_discovery_reports_invalid_and_missing_content(world):
    (world.user / "mod" / "broken.mod").write_text('name="Broken"\nname="Twice"\n', encoding="utf-8")
    (world.user / "mod" / "nopath.mod").write_text('name="No Path"\n', encoding="utf-8")
    (world.user / "mod" / "gone.mod").write_text(descriptor_text("Gone", path=(world.root / "nowhere").as_posix()),
                                                 encoding="utf-8")
    world.workshop_mod("400", "Unsubscribed")
    import shutil
    shutil.rmtree(world.steam / "steamapps" / "workshop" / "content" / "281990" / "400")
    catalog = discover_mods(world.user, steam_libraries=world.libraries, game_version="4.5.4")
    assert catalog.get("local:broken.mod").status == "descriptor_invalid"
    assert catalog.get("local:nopath.mod").status == "descriptor_invalid"
    assert catalog.get("local:gone.mod").status == "content_missing"
    assert catalog.get("steam:400").status == "content_missing"


def test_stale_workshop_descriptor_is_superseded_without_editing_it(world):
    world.workshop_mod("500", "Moved")
    stale = world.user / "mod" / "ugc_500.mod"
    stale.write_text(descriptor_text("Moved", path=(world.root / "old-lib/steamapps/workshop/content/281990/500")
                                     .as_posix()), encoding="utf-8")
    original = stale.read_bytes()
    info = discover_mods(world.user, steam_libraries=world.libraries).get("steam:500")
    assert (info.descriptor_kind, info.status, info.registry_path) == ("pending_generation", "ok", "mod/ogas_ugc_500.mod")
    assert info.problems == ("stale_descriptor_ignored: mod/ugc_500.mod",)
    assert stale.read_bytes() == original


# -- store ------------------------------------------------------------------------

def test_store_create_copy_rename_delete_and_current(tmp_path):
    store = PlaysetStore(tmp_path / "playsets.json")
    first = store.create("Main", [{"mod_id": "steam:1"}, {"mod_id": "local:a.mod", "enabled": False}])
    clone = store.copy(first["playset_id"], "Main copy")
    assert clone["entries"] == first["entries"] and clone["origin"]["from_playset_id"] == first["playset_id"]
    renamed = store.rename(first["playset_id"], "Renamed", expected_revision=1)
    assert (renamed["name"], renamed["revision"]) == ("Renamed", 2)
    with pytest.raises(PlaysetConflict):
        store.rename(first["playset_id"], "Again", expected_revision=1)
    store.set_current(first["playset_id"])
    reopened = PlaysetStore(tmp_path / "playsets.json")
    assert reopened.current_playset_id == first["playset_id"]
    assert [p["name"] for p in reopened.list()] == ["Renamed", "Main copy"]
    reopened.delete(first["playset_id"])
    assert reopened.current_playset_id is None
    with pytest.raises(PlaysetNotFound):
        reopened.get(first["playset_id"])


@pytest.mark.parametrize("name", ["", "   ", "x" * 101, "bad\nname", 7])
def test_store_rejects_invalid_names(tmp_path, name):
    with pytest.raises(PlaysetError):
        PlaysetStore(tmp_path / "p.json").create(name)


def test_store_rejects_duplicate_mods(tmp_path):
    with pytest.raises(PlaysetError):
        PlaysetStore(tmp_path / "p.json").create("x", [{"mod_id": "steam:1"}, {"mod_id": "steam:1"}])


def test_operations_enable_disable_reorder_add_remove(world, tmp_path):
    for stem in ("a", "b", "c"):
        world.local_mod(stem, stem.upper())
    service = service_for(world, tmp_path)
    playset = service.create({"name": "P", "mods": ["local:a.mod", "local:b.mod"]})
    pid = playset["playset_id"]
    updated = service.modify_mods(pid, {"expected_revision": 1, "operations": [
        {"op": "add", "mod_id": "local:c.mod", "index": 0},
        {"op": "move", "mod_id": "local:a.mod", "index": 2},
        {"op": "disable", "mod_id": "local:b.mod"},
    ]})
    assert [(e["mod_id"], e["enabled"]) for e in updated["entries"]] == [
        ("local:c.mod", True), ("local:b.mod", False), ("local:a.mod", True)]
    assert updated["revision"] == 2
    updated = service.modify_mods(pid, {"operations": [{"op": "enable", "mod_id": "local:b.mod"},
                                                        {"op": "remove", "mod_id": "local:c.mod"}]})
    assert [e["mod_id"] for e in updated["entries"]] == ["local:b.mod", "local:a.mod"]
    reordered = service.modify_mods(pid, {"entries": [{"mod_id": "local:a.mod", "enabled": False},
                                                      {"mod_id": "local:b.mod"}]})
    assert [(e["mod_id"], e["enabled"]) for e in reordered["entries"]] == [("local:a.mod", False), ("local:b.mod", True)]
    for bad in ({"operations": [{"op": "add", "mod_id": "local:zzz.mod"}]},
                {"operations": [{"op": "move", "mod_id": "local:a.mod", "index": 9}]},
                {"operations": [{"op": "explode", "mod_id": "local:a.mod"}]},
                {"operations": [], "entries": []},
                {"expected_revision": 1, "entries": []}):
        with pytest.raises(PlaysetError):
            service.modify_mods(pid, bad)


def test_reading_a_playset_reports_missing_and_mismatched_mods(world, tmp_path):
    world.local_mod("a", "A")
    world.workshop_mod("9", "Old", supported="3.*")
    service = service_for(world, tmp_path)
    playset = service.create({"name": "P", "mods": ["local:a.mod", "steam:9"]})
    import shutil
    shutil.rmtree(world.user / "mod" / "a")
    view = service.get(playset["playset_id"])
    statuses = {e["mod_id"]: (e["status"], e["version_status"]) for e in view["entries"]}
    assert statuses == {"local:a.mod": ("content_missing", "match"), "steam:9": ("ok", "mismatch")}
    (world.user / "mod" / "a.mod").unlink()
    view = service.get(playset["playset_id"])
    assert view["entries"][0]["status"] == "missing" and view["entries"][0]["name"] == "A"
    assert view["summary"] == {"mod_count": 2, "enabled_count": 2, "blocking_count": 1,
                               "version_mismatch_count": 1, "launchable": False}


# -- Launcher import -------------------------------------------------------------

def launcher_world(world):
    world.workshop_mod("100", "W100")
    world.local_mod("loc", "Local")
    return world.launcher_db(
        mods=[("m1", "100", "mod/ugc_100.mod", "W100", "steam"),
              ("m2", None, "mod/loc.mod", "Local", "local"),
              ("m3", "777", "mod/ugc_777.mod", "Not Installed", "steam")],
        playsets=[("p1", "Active Set", True, [("m2", True, 1), ("m1", True, 0), ("m3", False, 2)]),
                  ("p2", "Other", False, [("m1", False, 0)])])


def test_launcher_import_preserves_order_enabled_state_and_never_writes(world, tmp_path):
    db = launcher_world(world)
    before = (db.read_bytes(), db.stat().st_mtime_ns)
    service = service_for(world, tmp_path)
    preview = service.launcher_playsets()
    assert [(p["name"], p["is_active"], p["mod_count"], p["enabled_count"]) for p in preview["playsets"]] == [
        ("Active Set", True, 3, 2), ("Other", False, 1, 0)]
    result = service.import_launcher({"launcher_playset_ids": ["p1"], "make_active_current": True})
    imported = result["imported"][0]
    assert [(e["mod_id"], e["enabled"], e["status"]) for e in imported["entries"]] == [
        ("steam:100", True, "ok"), ("local:loc.mod", True, "ok"), ("steam:777", False, "missing")]
    assert imported["origin"]["kind"] == "launcher_import" and imported["origin"]["launcher_playset_id"] == "p1"
    assert result["current_playset_id"] == imported["playset_id"]
    assert (db.read_bytes(), db.stat().st_mtime_ns) == before
    assert sorted(p.name for p in world.user.iterdir() if p.name.startswith("launcher-v2")) == ["launcher-v2.sqlite"]


def test_launcher_import_refuses_a_busy_database(world, tmp_path):
    db = launcher_world(world)
    journal = db.with_name(db.name + "-journal")
    journal.write_bytes(b"hot")
    with pytest.raises(LauncherImportError) as error:
        read_launcher_playsets(world.user)
    assert error.value.code == "launcher_database_busy"
    journal.unlink()
    # The Launcher's database uses journal_mode=delete: an uncommitted write leaves a hot journal.
    writer = sqlite3.connect(db, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("UPDATE playsets SET name='x'")
    writer.execute("PRAGMA cache_spill=1")
    writer.executemany("INSERT INTO playsets_dlcs VALUES (?, ?, 1)", [("p1", f"dlc{i:04d}" * 40) for i in range(3000)])
    assert journal.exists()
    try:
        with pytest.raises(LauncherImportError) as error:
            read_launcher_playsets(world.user)
        assert error.value.code == "launcher_database_busy"
    finally:
        writer.rollback()
        writer.close()


def test_launcher_import_detects_a_concurrent_change(world, monkeypatch):
    launcher_world(world)
    from iag.stellaris.mods import launcher
    calls = iter([(1, 1), (1, 2)])
    monkeypatch.setattr(launcher, "_signature", lambda path: next(calls))
    with pytest.raises(LauncherImportError) as error:
        read_launcher_playsets(world.user)
    assert error.value.code == "launcher_database_busy"


def test_launcher_import_reports_missing_and_unsupported_databases(world):
    with pytest.raises(LauncherImportError) as error:
        read_launcher_playsets(world.user)
    assert error.value.code == "launcher_database_missing"
    connection = sqlite3.connect(world.user / "launcher-v2.sqlite")
    connection.executescript("CREATE TABLE playsets (id text); CREATE TABLE mods (id text); "
                             "CREATE TABLE playsets_mods (playsetId text);")
    connection.close()
    with pytest.raises(LauncherImportError) as error:
        read_launcher_playsets(world.user)
    assert error.value.code == "launcher_schema_unsupported"


# -- materialization ----------------------------------------------------------------

def materialized(world, tmp_path, existing=b'{"disabled_dlcs":["dlc/dlc001/dlc001.dlc"],"enabled_mods":["mod/old.mod"]}'):
    world.local_mod("a", "A")
    world.workshop_mod("100", "Registered")
    world.workshop_mod("200", "Generated", library=world.library2, registry=False)
    if existing is not None:
        (world.user / "dlc_load.json").write_bytes(existing)
    service = service_for(world, tmp_path)
    playset = service.create({"name": "P", "mods": ["steam:200", "local:a.mod", {"mod_id": "steam:100", "enabled": False}]})
    return service, playset, service.materialize(playset["playset_id"])


def test_materialize_writes_order_backs_up_and_generates_ogas_descriptors(world, tmp_path):
    original = b'{"disabled_dlcs":["dlc/dlc001/dlc001.dlc"],"enabled_mods":["mod/old.mod"]}'
    user_files = {p.name: p.read_bytes() for p in (world.user / "mod").glob("*.mod")}
    service, playset, record = materialized(world, tmp_path, original)
    written = json.loads((world.user / "dlc_load.json").read_text(encoding="utf-8"))
    assert written == {"disabled_dlcs": ["dlc/dlc001/dlc001.dlc"],
                       "enabled_mods": ["mod/ogas_ugc_200.mod", "mod/a.mod"]}
    assert record["dlc_load_sha256"] == sha(world.user / "dlc_load.json")
    generated = world.user / "mod" / "ogas_ugc_200.mod"
    parsed = parse_descriptor(generated.read_bytes())
    assert parsed.name == "Generated" and parsed.remote_file_id == "200"
    assert parsed.path.endswith("281990/200")
    assert {p.name: p.read_bytes() for p in (world.user / "mod").glob("*.mod") if p.name in user_files} == user_files
    backups = service.materializer.backups()
    assert len(backups) == 1 and backups[0]["sha256"] == hashlib.sha256(original).hexdigest()
    assert service.verify(record) == []
    again = service.materialize(playset["playset_id"])
    assert again["backup_id"] is None and len(service.materializer.backups()) == 1


def test_materialize_blocks_missing_or_invalid_enabled_mods(world, tmp_path):
    world.local_mod("a", "A")
    service = service_for(world, tmp_path)
    playset = service.create({"name": "P", "mods": ["local:a.mod"]})
    (world.user / "mod" / "a.mod").write_text('name="A"\n', encoding="utf-8")
    with pytest.raises(MaterializationError) as error:
        service.materialize(playset["playset_id"])
    assert error.value.code == "playset_unresolved"
    assert error.value.problems[0]["status"] == "descriptor_invalid"
    assert not (world.user / "dlc_load.json").exists()


def test_verify_detects_tampering_of_dlc_load_and_descriptors(world, tmp_path):
    service, _, record = materialized(world, tmp_path)
    (world.user / "dlc_load.json").write_text('{"disabled_dlcs":[],"enabled_mods":[]}', encoding="utf-8")
    (world.user / "mod" / "ogas_ugc_200.mod").write_text("changed", encoding="utf-8")
    paths = sorted(item["path"] for item in service.verify(record))
    assert paths == sorted([str(world.user / "dlc_load.json"), str(world.user / "mod" / "ogas_ugc_200.mod")])


def test_restore_returns_the_original_and_removes_generated_descriptors(world, tmp_path):
    original = b'{"disabled_dlcs":[],"enabled_mods":["mod/old.mod"]}'
    service, _, record = materialized(world, tmp_path, original)
    restored = service.restore({})
    assert (world.user / "dlc_load.json").read_bytes() == original
    assert restored["removed_generated_descriptors"] == ["mod/ogas_ugc_200.mod"]
    assert not (world.user / "mod" / "ogas_ugc_200.mod").exists()
    assert (world.user / "mod" / "a.mod").is_file() and (world.user / "mod" / "ugc_100.mod").is_file()


def test_restore_refuses_to_overwrite_a_later_launcher_rewrite_unless_forced(world, tmp_path):
    original = b'{"disabled_dlcs":[],"enabled_mods":[]}'
    service, _, _ = materialized(world, tmp_path, original)
    (world.user / "dlc_load.json").write_text('{"disabled_dlcs":[],"enabled_mods":["mod/launcher.mod"]}',
                                              encoding="utf-8")
    with pytest.raises(MaterializationError) as error:
        service.restore({})
    assert error.value.code == "restore_conflict"
    assert service.restore({"force": True})["forced"] is True
    assert (world.user / "dlc_load.json").read_bytes() == original


def test_restore_of_an_absent_original_removes_the_ogas_file(world, tmp_path):
    service, _, _ = materialized(world, tmp_path, existing=None)
    assert service.materializer.backups()[0]["existed"] is False
    service.restore({})
    assert not (world.user / "dlc_load.json").exists()


# -- consistency ------------------------------------------------------------------------

def test_save_meta_mod_set_is_compared_by_registry_descriptor_name(world, tmp_path):
    _, _, record = materialized(world, tmp_path)
    # 4.5.4 writes meta.mods sorted by name, not in load order (T-033 order-ab / order-ba).
    meta = 'version="Cygnus v4.5.4"\nmods=\n{\n\t"A"\n\t"Generated"\n}\ndate="2200.01.01"\n'
    assert meta_mods(meta) == ("A", "Generated")
    report = compare_loaded_mods(record, meta_mods(meta), evidence={"kind": "save_meta_mods"})
    assert report["status"] == "consistent" and report["loaded_count"] == 2
    bad = compare_loaded_mods(record, ("A", "Surprise"), evidence={})
    assert (bad["status"], bad["not_loaded"], bad["unexpected"]) == ("inconsistent", ["Generated"], ["Surprise"])
    assert meta_mods('version="x"\ndate="2200.01.01"\n') == ()
