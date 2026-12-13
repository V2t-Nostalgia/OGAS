"""Portable Edition indexes match game data, not publisher paths or playset labels."""
import json
import pytest

from iag.rules.parser import Node
from iag.rules.prebuilt import ARCHIVE, MANIFEST, build_bundle, file_digest
from iag.rules.service import RuleService


class FixtureParser:
    identity = "prebuilt-tests"

    def __init__(self, bridge):
        self.bridge = bridge
        self.calls = []

    def parse(self, text, path=""):
        self.calls.append(path)
        return (Node(text.strip(), children=(Node("value", value="1"),)),)


def install(root, key="base_building"):
    file = root / "common/buildings/base.txt"
    file.parent.mkdir(parents=True)
    file.write_text(key + "\n", encoding="utf-8")
    (root / "checksum_manifest.txt").write_text("fixture manifest", encoding="utf-8")
    (root / "stellaris.exe").write_bytes(b"fixture edition")
    return file


@pytest.fixture
def bundle(tmp_path):
    publisher, scratch = tmp_path / "publisher", tmp_path / "publisher-cache"
    install(publisher)
    bridge = tmp_path / "parser.exe"
    bridge.write_bytes(b"release parser")
    parser = FixtureParser(bridge)
    root = tmp_path / "editions"
    edition = root / "fixture-edition"
    entries = build_bundle(game_root=publisher, game_version="4.6.0",
                           game_executable=publisher / "stellaris.exe", parser=parser,
                           output=edition, scratch=scratch,
                           expected_game_sha256=file_digest(publisher / "stellaris.exe"))
    assert {item["path"] for item in entries} == {MANIFEST, ARCHIVE}
    assert all(item["sha256"] == file_digest(edition / item["path"]) for item in entries)
    return root, edition, bridge


def open_rules(root, parser, cache, editions, **options):
    return RuleService(game_root=root, game_version="4.6.0",
                       game_executable=root / "stellaris.exe", parser=parser,
                       read_launcher_order=False, cache_directory=cache,
                       prebuilt_directory=editions, **options)


def test_portable_hit_uses_local_provenance_and_no_parser(bundle, tmp_path):
    editions, _, bridge = bundle
    game = tmp_path / "players-install"
    local_file = install(game)
    (game / "checksum_manifest.txt").write_text("different install manifest", encoding="utf-8")
    parser = FixtureParser(bridge)
    events = []
    options = (game, parser, tmp_path / "cache", editions)
    with open_rules(*options, progress=lambda *event: events.append(event)) as index:
        assert index.index_source == "prebuilt"
        (definition,) = index.lookup("base_building", family="buildings")
        assert definition.source.absolute_path == str(local_file)
    assert [event[0] for event in events] == ["scanning", "checking_cache", "loading_prebuilt"]
    with open_rules(*options) as index:
        assert index.index_source == "local"
    assert parser.calls == []


def test_lookup_and_candidate_reads_share_decoding_only_in_one_index(bundle, tmp_path, monkeypatch):
    from iag.rules import store

    editions, _, bridge = bundle
    game = tmp_path / "game"
    install(game)
    decode = store.nodes_from_json
    calls = []

    def counted(value):
        calls.append(value)
        return decode(value)

    monkeypatch.setattr(store, "nodes_from_json", counted)
    for source in ("prebuilt", "local"):
        with open_rules(game, FixtureParser(bridge), tmp_path / "cache", editions) as rules:
            assert rules.index_source == source
            calls.clear()
            first = rules.definition_nodes("base_building", "buildings")
            assert first[0].key == "base_building"
            assert rules.definition_nodes("base_building", "buildings") == first
            assert len(calls) == 1


@pytest.mark.parametrize("change", ["same-size text", "exe", "parser", "mod"])
def test_effective_content_and_exact_binaries_control_portable_hit(bundle, tmp_path, change):
    editions, _, bridge = bundle
    game = tmp_path / "players-install"
    local_file = install(game)
    options = {}
    key = "base_building"
    if change == "same-size text":
        key = "edit_building"
        local_file.write_text(key + "\n", encoding="utf-8")
    elif change == "exe":
        (game / "stellaris.exe").write_bytes(b"newer edition")
    elif change == "parser":
        bridge.write_bytes(b"newer parser")
    else:
        mod = tmp_path / "mod"
        key = "mod_building"
        install(mod, key)
        options["enabled_mods"] = [mod]
    parser = FixtureParser(bridge)
    cache = tmp_path / "cache"
    with open_rules(game, parser, cache, editions, **options) as index:
        assert index.index_source == "built"
        assert index.lookup(key, family="buildings")
    assert len(parser.calls) == 1
    if change == "mod":
        with open_rules(game, parser, cache, editions) as index:
            assert index.index_source == "prebuilt"
            assert index.lookup("base_building", family="buildings")
        with open_rules(game, parser, cache, editions, **options) as index:
            assert index.index_source == "local"
            assert index.lookup("mod_building", family="buildings")


@pytest.mark.parametrize("damage", ["bad compressed hash", "bad gzip", "wrong schema"])
def test_damaged_seed_rebuilds_without_publishing_bad_sqlite(bundle, tmp_path, damage):
    editions, edition, bridge = bundle
    archive = edition / ARCHIVE
    manifest_path = edition / MANIFEST
    manifest = json.loads(manifest_path.read_text("utf-8"))
    if damage == "wrong schema":
        manifest["database_schema"] = "unrecognized"
    else:
        archive.write_bytes(archive.read_bytes()[:-8] + b"\x00" * 8)
        if damage == "bad gzip":
            manifest["archive_sha256"] = file_digest(archive)
    manifest_path.write_text(json.dumps(manifest), "utf-8")
    game = tmp_path / "players-install"
    install(game)
    parser = FixtureParser(bridge)
    cache = tmp_path / "cache"
    with open_rules(game, parser, cache, editions) as index:
        assert index.index_source == "built"
        assert index.lookup("base_building", family="buildings")
    assert len(parser.calls) == 1
    assert len(list(cache.iterdir())) == 1
    with open_rules(game, parser, cache, editions) as index:
        assert index.index_source == "local"


def test_shared_edition_is_unpacked_once_across_installations(bundle, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    editions, _, bridge = bundle
    shared = tmp_path / "shared"
    monkeypatch.setenv("IAG_RULES_SHARED_CACHE", str(shared))
    ready = Barrier(2)

    def start(instance):
        root = tmp_path / instance
        source = install(root)
        parser = FixtureParser(bridge)
        ready.wait(timeout=10)
        with open_rules(root, parser, root / "private-cache", editions) as rules:
            definition, = rules.lookup("base_building", family="buildings")
            assert definition.source.absolute_path == str(source)
            assert not parser.calls
            return rules.index_source

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(start, ("one", "two"))) == ["local", "prebuilt"]
    assert len(list(shared.glob("*.sqlite3"))) == 1


def test_shared_modded_cache_keeps_effective_source_identity(tmp_path, monkeypatch):
    root, mod = tmp_path / "game", tmp_path / "mod"
    install(root)
    file = install(mod, "mod_building")
    bridge = tmp_path / "parser.exe"
    bridge.write_bytes(b"release parser")
    monkeypatch.setenv("IAG_RULES_SHARED_CACHE", str(tmp_path / "shared"))
    for instance, expected in (("one", "built"), ("two", "local")):
        with open_rules(root, FixtureParser(bridge), tmp_path / instance,
                        tmp_path / "editions", enabled_mods=[mod]) as rules:
            assert rules.index_source == expected
            definition, = rules.lookup("mod_building", family="buildings")
            assert definition.source.absolute_path == str(file)

    file.write_text("new_building\n", encoding="utf8")
    with open_rules(root, FixtureParser(bridge), tmp_path / "three",
                    tmp_path / "editions", enabled_mods=[mod]) as rules:
        assert rules.index_source == "built"
        assert rules.lookup("new_building", family="buildings")
