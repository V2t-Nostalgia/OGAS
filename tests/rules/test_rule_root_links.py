"""Windows installation junctions must preserve the rules layer boundary."""

import hashlib
import json
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from iag.rules import RuleService
from iag.rules.load_order import ContentPathOutsideLayerError
from iag.stellaris.empires.tests._rule_fixtures import FixtureParser

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows directory junctions")


@contextmanager
def directory_link(path: Path, target: Path):
    subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(path), str(target)],
        check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        assert path.resolve(strict=True) == target.resolve(strict=True)
        yield
    finally:
        path.rmdir()


@pytest.fixture
def test_root():
    with TemporaryDirectory(prefix="ogas_x_t336_rules_") as directory:
        yield Path(directory).resolve(strict=True)


def write_rule(root: Path) -> Path:
    rule = root / "test.txt"
    root.mkdir(parents=True)
    rule.write_text("rule_from_fixture = { always = yes }\n", encoding="utf-8")
    return rule


def open_rules(root: Path) -> RuleService:
    return RuleService(
        game_root=root, game_version="4.6.2", parser=FixtureParser(),
        read_launcher_order=False,
    )


def test_whole_install_directory_alias_builds_the_same_index(test_root):
    game = test_root / "physical-game"
    alias = test_root / "steam-library-alias"
    rule = write_rule(game / "common" / "game_rules")
    with directory_link(alias, game), open_rules(alias) as linked, open_rules(game) as physical:
        hits = linked.lookup("rule_from_fixture")
        assert len(hits) == 1
        assert linked.package.fingerprint == physical.package.fingerprint
        assert linked.load_plan.layers[0].root == game
        assert linked.load_plan.files[0].absolute_path == rule
        print(json.dumps({
            "alias": str(alias), "resolved_root": str(game), "lookup": hits[0].key,
            "fixture": str(rule), "bytes": rule.stat().st_size,
            "sha256": hashlib.sha256(rule.read_bytes()).hexdigest(),
            "fingerprint": linked.package.fingerprint,
        }))


@pytest.mark.parametrize("subdirectory", ["common", "common/game_rules"])
def test_link_inside_install_to_external_content_is_rejected(test_root, subdirectory):
    game = test_root / "physical-game"
    link = game / subdirectory
    external = test_root / "external"
    rule = write_rule(external / "game_rules" if subdirectory == "common" else external)
    link.parent.mkdir(parents=True)
    with directory_link(link, external):
        with pytest.raises(ContentPathOutsideLayerError, match="Content symlink escapes layer root"):
            with open_rules(game):
                pytest.fail("rules index admitted an out-of-layer directory link")
        print(json.dumps({
            "physical_root": str(game), "alias": str(link), "external": str(external),
            "fixture": str(rule), "bytes": rule.stat().st_size,
            "sha256": hashlib.sha256(rule.read_bytes()).hexdigest(),
            "result": "ContentPathOutsideLayerError",
        }))
