from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from iag.rules import (
    Fact,
    LoadOrderError,
    NativeCandidateEvidence,
    NativeConstraintValidator,
    ObjectRef,
    ParameterChoice,
    RuleService,
    RuleToolbox,
    ScopedWorldView,
    Truth,
    World,
    build_rule_toolbox,
)
from iag.rules.load_order import PlaysetOrder, build_load_plan
from iag.rules.parser import Node, default_cwtools_bridge
from iag.stellaris.execution.action_registry import builtin_action_registry

PARSER_EXE = (
    Path(__file__).resolve().parents[2] / "dist" / "rules-parser" / "CwtoolsBridge.exe"
)


def scalar(key: str, value: str, *, operator: str = "=") -> Node:
    return Node(key, operator=operator, value=value)


def block(key: str, *children: Node) -> Node:
    return Node(key, children=tuple(children))


class MatchingNativeValidator:
    def validate(self, candidate) -> NativeCandidateEvidence:
        return NativeCandidateEvidence(
            candidate.session_id,
            candidate.country_id,
            candidate.snapshot_sha256,
            candidate.world_identity,
            candidate.native_game_date,
            candidate.rule_package_fingerprint,
            candidate.candidate_id,
            True,
            "native_valid",
            "fixture IsValid true",
            "fixture-native",
        )


class StructuredFixtureParser:
    """Test-only AST fixtures for layer/override logic.

    Production parsing goes through CWTools; this parser does not attempt to
    interpret Clausewitz syntax.  Each accepted text maps to an explicit AST.
    """

    identity = "structured-fixture-v1"

    def parse(self, text: str, path: str = "fixture.txt") -> tuple[Node, ...]:
        lower = text.lower()
        if path.endswith((".mod", "descriptor.mod")):
            nodes = []
            for key, value in re.findall(
                r'^\s*([A-Za-z_]+)\s*=\s*"?([^"\r\n]+)"?', text, re.MULTILINE
            ):
                nodes.append(scalar(key, value.strip()))
            return tuple(nodes)
        definitions: list[Node] = []
        for wrapper, event_id in re.findall(
            r"(country_event|planet_event)\s*=\s*\{\s*id\s*=\s*([A-Za-z0-9_.-]+)",
            text,
        ):
            definitions.append(
                block(
                    wrapper,
                    scalar("id", event_id),
                    scalar("fixture_source", path),
                )
            )
        if "alpha" in lower:
            definitions.append(block("alpha", scalar("always", "yes")))
        if "vanilla_only" in lower:
            definitions.append(block("vanilla_only", scalar("always", "yes")))
        if "mod_one_only" in lower:
            definitions.append(block("mod_one_only", scalar("always", "yes")))
        if "can_build" in lower:
            definitions.append(
                block(
                    "can_build",
                    block(
                        "potential",
                        scalar("has_technology", "tech_fixture"),
                        scalar("mystery_trigger", "yes"),
                    ),
                )
            )
        if "lab=" in lower:
            definitions.extend([
                scalar("@power", "2"),
                block("lab", block("upkeep", scalar("energy", "@power")),
                      block("prerequisites", Node(None, value="tech_power"))),
            ])
        if "sample=" in lower:
            definitions.append(block("sample", scalar("cost", "1"), scalar("cost", "2")))
        if "ship_speed" in lower:
            definitions.append(
                block(
                    "ship_speed_bonus",
                    block(
                        "modifier", block("ship_speed_mult", scalar("value", "0.25"))
                    ),
                )
            )
        if not definitions:
            definitions.append(block("fixture_root", scalar("always", "yes")))
        return tuple(definitions)

    def close(self) -> None:
        return None


def write_mod(
    root: Path,
    name: str,
    body: str,
    *,
    replace: bool = False,
    file_name: str = "defs.txt",
) -> Path:
    content = root / name
    (content / "common" / "game_rules").mkdir(parents=True)
    (content / "common" / "game_rules" / file_name).write_text(body, encoding="utf-8")
    descriptor = root / f"{name}.mod"
    replacement = 'replace_path="common/game_rules"\n' if replace else ""
    descriptor.write_text(
        f'name="{name}"\npath="{content.as_posix()}"\n{replacement}',
        encoding="utf-8",
    )
    return descriptor


def write_family_mod(
    root: Path,
    name: str,
    families: dict[str, str],
    *,
    file_name: str = "defs.txt",
) -> Path:
    content = root / name
    for family, body in families.items():
        directory = content / "common" / family
        directory.mkdir(parents=True, exist_ok=True)
        (directory / file_name).write_text(body, encoding="utf-8")
    descriptor = root / f"{name}.mod"
    descriptor.write_text(
        f'name="{name}"\npath="{content.as_posix()}"\n',
        encoding="utf-8",
    )
    return descriptor


class RuleServiceFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.game = self.root / "game"
        (self.game / "common" / "game_rules").mkdir(parents=True)
        (self.game / "common" / "game_rules" / "base.txt").write_text(
            "alpha={always=yes}\nvanilla_only={always=yes}\nship_speed={value=0.1}\n",
            encoding="utf-8",
        )
        self.mod1_content = self.root / "mod_one"
        self.mod2_content = self.root / "mod_two"
        self.mod1 = write_mod(
            self.root,
            "mod_one",
            "alpha={always=no}\nmod_one_only={always=yes}\n",
            replace=True,
            file_name="one.txt",
        )
        self.mod2 = write_mod(
            self.root, "mod_two", "alpha={always=yes}\n", file_name="two.txt"
        )
        (self.mod2_content / "common" / "game_rules" / "speed.txt").write_text(
            "ship_speed_bonus={modifier={ship_speed_mult={value=0.25}}}",
            encoding="utf-8",
        )

    def service(self, order: tuple[Path, ...] | None = None) -> RuleService:
        service = RuleService(
            game_root=self.game,
            enabled_mods=order or (self.mod1, self.mod2),
            game_version="4.5.2",
            parser=StructuredFixtureParser(),
            capability_registry=builtin_action_registry(),
        )
        self.addCleanup(service.close)
        return service

    def test_replace_path_and_later_layer_key_override_keep_provenance(self) -> None:
        service = self.service()
        effective = service.lookup("alpha")
        self.assertEqual(len(effective), 1)
        self.assertEqual(effective[0].source.layer_name, "mod_two")
        self.assertEqual(service.lookup("vanilla_only"), ())
        self.assertIn(
            "common/game_rules/one.txt",
            {item["shadowed_path"] for item in service.overrides("alpha")},
        )
        self.assertTrue(
            any(item.reason == "replace_path" for item in service.load_plan.shadows)
        )

    def test_fingerprint_changes_with_order_and_file_content(self) -> None:
        first = self.service().package.fingerprint
        second = self.service((self.mod2, self.mod1)).package.fingerprint
        self.assertNotEqual(first, second)
        (self.mod2_content / "common" / "game_rules" / "two.txt").write_text(
            "alpha={always=no}\n", encoding="utf-8"
        )
        third = self.service().package.fingerprint
        self.assertNotEqual(first, third)

    def test_ranked_text_exact_conditions_source_and_nodes(self) -> None:
        service = self.service()
        hits = service.search("ship speed")
        self.assertEqual(hits[0].key, "ship_speed_bonus")
        self.assertNotEqual(hits[0].score, 0.0)
        source = service.source("alpha", context_lines=1)
        self.assertIn("alpha", source["text"])
        self.assertEqual(source["source"]["layer_name"], "mod_two")
        nodes = service.query_nodes(key="always", value="yes")
        self.assertTrue(nodes)
        self.assertTrue(all(item.role == "effective" for item in nodes))

    def test_unknown_trigger_is_explicit_and_never_dispatchable(self) -> None:
        service = self.service()
        (self.mod2_content / "common" / "game_rules" / "conditions.txt").write_text(
            "can_build={potential={has_technology=tech_fixture mystery_trigger=yes}}",
            encoding="utf-8",
        )
        # Rebuild because the fixture deliberately changed its source.
        service.close()
        service = self.service()
        country = ObjectRef("Country", 7)
        world = World(
            facts={
                country: {
                    "technologies": Fact(frozenset({"tech_fixture"}), "fixture save")
                }
            }
        )
        scoped = ScopedWorldView(
            "session-a",
            7,
            "a" * 64,
            "2200.01.01",
            parameter_options={
                "colony_id": (ParameterChoice(1, "save", "planet", "Planet", 1),),
                "zone_id": (ParameterChoice(2, "save", "planet", "Zone", 2),),
            },
            objects={"Planet": frozenset({1}), "Zone": frozenset({2})},
            constraint_world=world,
            world_identity=99,
            native_game_date=100,
        )
        resolution = service.resolve_candidates(
            "build_building",
            world=scoped,
            parameters={
                "colony_id": 1,
                "zone_id": 2,
                "building_id": "building_fixture",
            },
            rule_keys=("can_build",),
        )
        self.assertTrue(resolution.candidates)
        candidate = resolution.candidates[0]
        self.assertEqual(candidate.condition_truth, Truth.UNKNOWN)
        self.assertIn("fact:mystery_trigger", candidate.uncertainties)
        self.assertFalse(candidate.as_dict()["dispatch_eligible"])
        self.assertTrue(candidate.native_validation_required)

    def test_missing_parameter_options_are_not_randomly_filled(self) -> None:
        service = self.service()
        world = ScopedWorldView(
            "session",
            1,
            "b" * 64,
            "2200.01.01",
            parameter_options={
                "colony_id": (ParameterChoice(1, "save", "planet", "Planet", 1),)
            },
            objects={"Planet": frozenset({1})},
        )
        result = service.resolve_candidates("build_building", world=world)
        self.assertTrue(result.available)
        self.assertEqual(result.candidates, ())
        self.assertTrue(any("zone_id" in item for item in result.unresolved))

    def test_native_stub_identity_gate(self) -> None:
        service = self.service()
        world = ScopedWorldView(
            "session",
            1,
            "c" * 64,
            "2200.01.01",
            world_identity=41,
            native_game_date=52,
        )
        result = service.resolve_candidates(
            "build_building",
            world=world,
            parameters={
                "colony_id": 1,
                "zone_id": 2,
                "building_id": "building_fixture",
            },
        )
        candidate = result.candidates[0]

        class TrueValidator:
            def validate(self, item):
                return NativeCandidateEvidence(
                    item.session_id,
                    item.country_id,
                    item.snapshot_sha256,
                    item.world_identity,
                    item.native_game_date,
                    item.rule_package_fingerprint,
                    item.candidate_id,
                    True,
                    "native_valid",
                    "fixture IsValid true",
                    "fixture-native",
                )

        class WrongSessionValidator(TrueValidator):
            def validate(self, item):
                result = super().validate(item)
                return NativeCandidateEvidence(
                    **{**result.as_dict(), "session_id": "different-session"}
                )

        self.assertFalse(
            service.validate_candidate(
                candidate, WrongSessionValidator()
            ).dispatch_eligible
        )
        self.assertTrue(
            service.validate_candidate(candidate, TrueValidator()).dispatch_eligible
        )
        self.assertTrue(
            service.validate_candidate(
                candidate, TrueValidator().validate
            ).dispatch_eligible
        )

    def test_native_constraint_adapter_uses_exact_candidate_context(self) -> None:
        service = self.service()
        world = ScopedWorldView(
            "session-adapter",
            8,
            "9" * 64,
            "2200.01.01",
            world_identity=811,
            native_game_date=912,
        )
        result = service.resolve_candidates(
            "build_building",
            world=world,
            parameters={
                "colony_id": 1,
                "zone_id": 2,
                "building_id": "building_fixture",
            },
        )
        candidate = result.candidates[0]

        class Client:
            def __init__(self):
                self.called = None

            def validate_constraint_candidate(self, **kwargs):
                self.called = kwargs
                return SimpleNamespace(
                    native_is_valid=True,
                    status="native_valid",
                    native_reason="fixture",
                    reason="",
                    build_id="fixture-build",
                )

        client = Client()
        catalog = SimpleNamespace(sdk_fingerprint="a" * 64)
        adapter = NativeConstraintValidator(
            client,
            catalog,
            command_name="fixture_command",
            bindings_factory=lambda item: ("typed-binding",),
        )
        checked = service.validate_candidate(candidate, adapter)
        self.assertTrue(checked.dispatch_eligible)
        self.assertEqual(client.called["expected_world"], 811)
        self.assertEqual(client.called["expected_date"], 912)
        self.assertEqual(client.called["country_id"], 8)
        self.assertEqual(client.called["candidate_identity"], candidate.candidate_id)

    def test_single_field_and_reverse_lookup(self) -> None:
        service = self.service()
        toolbox = build_rule_toolbox(service)
        q = {"family": "game_rules", "key": "ship_speed_bonus"}
        page = toolbox.call("rules_catalog", {"family": "game_rules", "prefix": "ship_"})["result"]
        self.assertEqual(page["keys"], [q["key"]])
        root = toolbox.call("rules_field", q)["result"]
        self.assertEqual(root["children"][0]["field"], "modifier")
        self.assertNotIn("children", root["children"][0])
        path = ["modifier", "ship_speed_mult", "value"]
        leaf = toolbox.call("rules_field", dict(q, path=path))["result"]
        self.assertEqual(leaf["value"], "0.25")
        self.assertNotIn("children", leaf)
        self.assertNotIn("ast", leaf)
        self.assertEqual(leaf["layer"], root["layer"])
        self.assertFalse(toolbox.call("rules_field", dict(q, path=["missing"]))["ok"])
        hits = toolbox.call("rules_references", {"field": "value", "value": "0.25"})["result"]
        self.assertEqual([r["key"] for r in hits["matches"]], [q["key"]])
        self.assertIsNone(hits["next"])
        self.assertFalse(toolbox.call("rules_references", {})["ok"])
        self.assertEqual(service.references(field="value", family="buildings")["matches"], [])
        rows = service.references(field="always", limit=1)
        tail = service.references(field="always", after=rows["next"])
        self.assertEqual(sorted(r["key"] for r in rows["matches"] + tail["matches"]),
                         ["alpha", "mod_one_only"])

    def test_field_declaration_and_list_references(self) -> None:
        (self.mod2_content / "common" / "game_rules" / "lab.txt").write_text(
            "@power=2 lab={upkeep={energy=@power} prerequisites={tech_power}}", encoding="utf-8")
        service = self.service()
        field = service.field("lab", path=["upkeep", "energy"])
        self.assertEqual(field["value"], "@power")
        self.assertEqual(field["declaration"]["value"], "2")
        self.assertEqual(field["file"], field["declaration"]["file"])
        refs = service.references(value="tech_power")["matches"]
        self.assertEqual([r["key"] for r in refs], ["lab"])
        self.assertEqual(service.field("lab", path=["prerequisites", 0])["value"], "tech_power")

    def test_ordered_fields_and_family_pages(self) -> None:
        (self.mod2_content / "common" / "buildings").mkdir()
        (self.mod2_content / "common" / "buildings" / "sample.txt").write_text(
            "sample={cost=1 cost=2}", encoding="utf-8")
        service = self.service()
        first = service.catalog(limit=1)
        second = service.catalog(limit=1, after=first["next"])
        self.assertEqual(first["families"], {"buildings": 1})
        self.assertIn("game_rules", second["families"])
        self.assertIsNone(second["next"])
        entry = service.field("sample", limit=1)
        self.assertEqual(entry["children"][0]["value"], "1")
        entry = service.field("sample", offset=entry["next"])
        self.assertEqual(entry["children"][0]["index"], 1)
        self.assertEqual(service.field("sample", path=[1])["value"], "2")
        self.assertIsNone(entry["next"])
        with self.assertRaisesRegex(ValueError, "Repeated field"):
            service.field("sample", path=["cost"])

    def test_dynamic_toolbox_returns_uncertainty_and_candidate_requests(self) -> None:
        service = self.service()
        world = ScopedWorldView("session", 1, "d" * 64, "2200.01.01")
        toolbox = build_rule_toolbox(service, world_provider=lambda: world)
        self.assertIsInstance(toolbox, RuleToolbox)
        self.assertEqual({t["function"]["name"] for t in toolbox.schemas()}, {
            "rules_field", "rules_references", "rules_catalog", "rules_lookup", "rules_search",
            "rules_conditions", "rules_source", "rules_resolve_candidates", "rules_validate_candidate",
        })
        catalog = toolbox.call("rules_catalog", {})["result"]
        self.assertEqual(catalog["version"], service.package.game_version)
        family = max(catalog["families"], key=catalog["families"].get)
        keys = []
        args = {"family": family, "limit": 1}
        for _ in range(catalog["families"][family]):
            page = toolbox.call("rules_catalog", args)["result"]
            keys.extend(page["keys"])
            args["after"] = page["next"]
        self.assertIsNone(args["after"])
        self.assertEqual(len(set(keys)), catalog["families"][family])
        self.assertEqual(keys, sorted(keys))
        self.assertTrue(service.lookup(keys[0], family=family))
        response = toolbox.call("rules_search", {"text": "ship speed"})
        self.assertTrue(response["ok"])
        response = toolbox.call(
            "rules_resolve_candidates", {"capability": "build_building"}
        )
        self.assertTrue(response["ok"])
        self.assertTrue(response["result"]["native_validation_required"])

    def test_validate_candidate_tool_is_unsupported_or_proven_only(self) -> None:
        service = self.service()
        world = ScopedWorldView(
            "session",
            1,
            "1" * 64,
            "2200.01.01",
            parameter_options={},
            world_identity=41,
            native_game_date=52,
        )
        resolution = service.resolve_candidates(
            "build_building",
            world=world,
            parameters={
                "colony_id": 1,
                "zone_id": 2,
                "building_id": "building_fixture",
            },
        )
        candidate_id = resolution.candidates[0].candidate_id
        unsupported = build_rule_toolbox(service, world_provider=lambda: world).call(
            "rules_validate_candidate", {"candidate_id": candidate_id}
        )
        self.assertEqual(unsupported["status"], "unsupported")
        self.assertFalse(unsupported["dispatch_eligible"])

        service.register_native_validator(
            "build_building", MatchingNativeValidator(), source="test.native"
        )
        supported = build_rule_toolbox(service, world_provider=lambda: world).call(
            "rules_validate_candidate", {"candidate_id": candidate_id}
        )
        self.assertEqual(supported["status"], "native_valid")
        self.assertTrue(supported["dispatch_eligible"])
        self.assertEqual(supported["validator_source"], "test.native")
        stale = build_rule_toolbox(
            service,
            world_provider=lambda: ScopedWorldView(
                "session", 1, "1" * 64, "2200.01.01", current=lambda: False
            ),
        ).call("rules_validate_candidate", {"candidate_id": candidate_id})
        self.assertEqual(stale["status"], "unknown")
        self.assertFalse(stale["dispatch_eligible"])

    def test_observation_adapter_and_broker_facade(self) -> None:
        class BrokerFacade:
            registry = builtin_action_registry()

        service = RuleService(
            game_root=self.game,
            enabled_mods=(self.mod1, self.mod2),
            parser=StructuredFixtureParser(),
            capability_registry=BrokerFacade(),
        )
        self.addCleanup(service.close)
        world = ScopedWorldView.from_observation(
            {
                "session_id": "session",
                "country_id": 4,
                "game_date": "2200.01.01",
                "revision": 3,
                "timeline": "timeline",
                "snapshot_id": "f" * 64,
                "domains": {"economy": {"credits": 10}},
                "visibility": {"economy": {"errors": []}},
                "errors": {"research": "unavailable"},
            },
            parameter_options={},
        )
        self.assertEqual(world.session_id, "session")
        self.assertEqual(world.revision, 3)
        self.assertIn("research: unavailable", world.errors)
        self.assertIsNotNone(service._capabilities.resolve("build_building"))

    def test_from_config_uses_explicit_order_and_domain_database(self) -> None:
        database = self.root / "rules.sqlite3"
        service = RuleService.from_config(
            {
                "rules": {
                    "game_root": str(self.game),
                    "enabled_mods": [str(self.mod1), str(self.mod2)],
                    "game_version": "4.5.2",
                    "parser": StructuredFixtureParser(),
                    "database_path": str(database),
                    "capability_registry": builtin_action_registry(),
                }
            }
        )
        self.addCleanup(service.close)
        self.assertTrue(database.is_file())
        self.assertEqual(service.load_plan.order_source, "enabled_mods")
        self.assertEqual(service.lookup("alpha")[0].source.layer_name, "mod_two")

    def test_launcher_enabled_mods_order_is_discovered_without_guessing(self) -> None:
        (self.root / "dlc_load.json").write_text(
            '{"enabled_mods": ["mod_one.mod", "mod_two.mod"]}',
            encoding="utf-8",
        )
        os.environ["IAG_STELLARIS_USER_DATA"] = str(self.root)
        self.addCleanup(os.environ.pop, "IAG_STELLARIS_USER_DATA", None)
        service = RuleService(
            game_root=self.game,
            game_version="4.5.2",
            parser=StructuredFixtureParser(),
            capability_registry=builtin_action_registry(),
        )
        self.addCleanup(service.close)
        self.assertIn("dlc_load.json", service.load_plan.order_source)
        self.assertEqual(
            [layer.name for layer in service.load_plan.layers[1:]],
            ["mod_one", "mod_two"],
        )
        self.assertEqual(service.lookup("alpha")[0].source.layer_name, "mod_two")

    def playset(self, *entries: str) -> PlaysetOrder:
        return PlaysetOrder(playset_id="p1", revision=3, dlc_load_sha256="ab" * 32,
                            user_data_dir=self.root, entries=entries)

    def test_ogas_playset_is_the_load_order_authority_over_dlc_load(self) -> None:
        (self.root / "dlc_load.json").write_text(
            '{"enabled_mods": ["mod_two.mod", "mod_one.mod"]}', encoding="utf-8")
        for order, winner in ((("mod_one.mod", "mod_two.mod"), "mod_two"),
                              (("mod_two.mod", "mod_one.mod"), "mod_one")):
            service = RuleService(game_root=self.game, game_version="4.5.4",
                                  parser=StructuredFixtureParser(), playset=self.playset(*order))
            self.addCleanup(service.close)
            plan = service.load_plan
            self.assertEqual(plan.order_source, "ogas_playset:p1@r3#dlc_load_sha256=" + "ab" * 32)
            self.assertEqual([layer.name for layer in plan.layers[1:]], [Path(e).stem for e in order])
            self.assertEqual(service.lookup("alpha")[0].source.layer_name, winner)

    def test_configured_mods_must_agree_with_the_session_playset(self) -> None:
        with self.assertRaises(LoadOrderError):
            build_load_plan(self.game, StructuredFixtureParser(), enabled_mods=[self.mod2],
                            playset=self.playset("mod_one.mod"))

    def test_same_relative_path_later_playset_entry_wins_as_measured_on_454(self) -> None:
        # T-033 Headless 4.5.4: enabled_mods [A, B] loaded B's file, [B, A] loaded A's file.
        write_mod(self.root, "same_a", "alpha={always=no}", file_name="same.txt")
        write_mod(self.root, "same_b", "alpha={always=yes}", file_name="same.txt")
        for order in (("same_a.mod", "same_b.mod"), ("same_b.mod", "same_a.mod")):
            plan = build_load_plan(self.game, StructuredFixtureParser(), playset=self.playset(*order))
            effective = {f.relative_path: f.layer_name for f in plan.files}
            self.assertEqual(effective["common/game_rules/same.txt"], Path(order[-1]).stem)
            self.assertEqual([s.by_layer_name for s in plan.shadows
                              if s.shadowed.relative_path == "common/game_rules/same.txt"], [Path(order[-1]).stem])

    def test_launcher_order_rejects_dependency_inversion(self) -> None:
        descriptor = self.mod2.read_text(encoding="utf-8")
        self.mod2.write_text(descriptor + "dependencies=mod_one\n", encoding="utf-8")
        (self.root / "dlc_load.json").write_text(
            '{"enabled_mods": ["mod_two.mod", "mod_one.mod"]}',
            encoding="utf-8",
        )
        with self.assertRaises(LoadOrderError):
            RuleService(
                game_root=self.game,
                user_data_dir=self.root,
                parser=StructuredFixtureParser(),
            )

    def test_event_ids_are_identity_and_later_mod_override_wins(self) -> None:
        base_events = self.game / "events"
        base_events.mkdir()
        (base_events / "distinct.txt").write_text(
            "country_event={id=fixture.one}\nplanet_event={id=fixture.two}\n",
            encoding="utf-8",
        )
        self.mod1_content.joinpath("events").mkdir()
        self.mod1_content.joinpath("events", "shared_one.txt").write_text(
            "country_event={id=fixture.shared}\n", encoding="utf-8"
        )
        self.mod2_content.joinpath("events").mkdir()
        self.mod2_content.joinpath("events", "shared_two.txt").write_text(
            "country_event={id=fixture.shared}\n", encoding="utf-8"
        )

        service = self.service()
        first = service.lookup("fixture.one")
        second = service.lookup("fixture.two")
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertEqual(first[0].definition_type, "country_event")
        self.assertEqual(second[0].definition_type, "planet_event")

        shared = service.lookup("fixture.shared", include_shadowed=True)
        self.assertEqual(len(shared), 2)
        effective = tuple(item for item in shared if item.effective)
        self.assertEqual(len(effective), 1)
        self.assertEqual(effective[0].source.layer_name, "mod_two")
        self.assertEqual(effective[0].definition_type, "country_event")
        self.assertTrue(any(item.source.layer_name == "mod_one" for item in shared))
        nodes = service.query_nodes(
            definition_key="fixture.shared", key="fixture_source"
        )
        self.assertEqual(len(nodes), 1)
        self.assertTrue(nodes[0].path.startswith("fixture.shared."))

    def test_stale_world_provider_refuses_candidate_generation(self) -> None:
        service = self.service()
        world = ScopedWorldView(
            "session", 1, "e" * 64, "2200.01.01", current=lambda: False
        )
        result = service.resolve_candidates("build_building", world=world)
        self.assertFalse(result.available)
        self.assertIn("world snapshot is stale", result.unresolved)


@unittest.skipUnless(default_cwtools_bridge(), "Optional CWTools bridge unavailable")
class CwtoolsRuleServiceTests(unittest.TestCase):
    def test_spaced_inline_arithmetic_preserves_opaque_expression_and_range(self):
        from iag.rules.parser import make_parser

        expression = "@[( first - second ) * 0.3 + first ]"
        line = f"\tsituation_progress >= {expression} next=yes"
        text = 'rule={\n' + line + '\n\tlabel="[ first " # @[ ignored ]\n}\n'
        with make_parser() as parser:
            rule, = parser.parse(text, "situation.txt")
        progress, following, label = rule.children
        self.assertEqual((progress.key, progress.operator, progress.value, progress.quoted),
                         ("situation_progress", ">=", expression, False))
        self.assertEqual((progress.line, progress.column, progress.end_column),
                         (2, 1, line.index(" next")))
        self.assertEqual((following.key, following.column), ("next", line.index("next")))
        self.assertEqual((label.value, label.quoted), ("[ first ", True))

    def test_vanilla_prose_is_not_indexed_and_mod_filename_remains_usable(self):
        import hashlib
        from unittest.mock import patch

        from iag.rules.load_order import VANILLA_SCRIPT_DOCUMENTATION

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            game, mod = root / "game", root / "mod"
            relative = "common/edicts/99_README_EDICTS.txt"
            (game / relative).parent.mkdir(parents=True)
            prose = b"Special variables for Edicts (Country and Empire):\n"
            (game / relative).write_bytes(prose)
            (mod / relative).parent.mkdir(parents=True)
            (mod / relative).write_text("edict_fixture={ cost=100 }\n")
            with patch.dict(VANILLA_SCRIPT_DOCUMENTATION, {relative: hashlib.sha256(prose).hexdigest()}):
                with RuleService(
                    game_root=game, parser=default_cwtools_bridge(), read_launcher_order=False
                ) as service:
                    self.assertEqual(service.package.parse_errors, ())
                    self.assertEqual(service.package.files, 0)
                with RuleService(game_root=game, enabled_mods=[mod], parser=default_cwtools_bridge()) as service:
                    hit, = service.lookup("edict_fixture", family="edicts")
                    self.assertEqual(hit.source.layer_name, "mod")

    def test_project_build_diagnostics_are_not_protocol_messages(self):
        import shutil

        from iag.rules.parser import CwtoolsParser

        project = Path(__file__).resolve().parents[2] / "services/stellaris_native_runtime/tools/script_candidates/parser/CwtoolsBridge.csproj"
        if not project.is_file() or not shutil.which("dotnet"):
            self.skipTest("CWTools development project unavailable")
        with CwtoolsParser(project) as parser:
            nodes = parser.parse("alpha={always=yes}", "cold-start.txt")
            self.assertEqual(nodes[0].key, "alpha")
            self.assertEqual(nodes[0].children[0].value, "yes")

    @unittest.skipUnless(
        os.name == "nt" and PARSER_EXE.is_file(), "Win-x64 parser package absent"
    )
    def test_self_contained_exe_is_preferred(self) -> None:
        self.assertEqual(default_cwtools_bridge().resolve(), PARSER_EXE.resolve())

    def test_real_parser_replace_path_and_key_override(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            game = root / "game"
            (game / "common" / "game_rules").mkdir(parents=True)
            (game / "common" / "game_rules" / "base.txt").write_text(
                "alpha={always=no}\nvanilla_only={always=yes}\n", encoding="utf-8"
            )
            mod1 = write_mod(
                root,
                "mod_real",
                "alpha={always=no}\n",
                replace=True,
                file_name="one.txt",
            )
            mod2 = write_mod(
                root,
                "mod_later",
                "alpha={always=yes value=42}\n",
                file_name="two.txt",
            )
            with RuleService(
                game_root=game,
                enabled_mods=(mod1, mod2),
                game_version="4.5.2",
                parser=default_cwtools_bridge(),
            ) as service:
                self.assertEqual(service.package.status, "ready")
                self.assertEqual(
                    service.lookup("alpha")[0].source.layer_name, "mod_later"
                )
                self.assertEqual(service.lookup("vanilla_only"), ())
                found = service.query_nodes(key="value", value="42")
                self.assertEqual(found[0].definition_key, "alpha")

    def test_family_identities_are_distinct_and_overrides_keep_wrapper_ast(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            game = root / "game"
            base = {
                "component_templates": (
                    "weapon_component_template={key=weapon_a "
                    "fixture_marker=base id=decoy}\n"
                    "weapon_component_template={key=weapon_b "
                    "fixture_marker=base}\n"
                    "utility_component_template={key=utility_a "
                    "fixture_marker=base}\n"
                    "weapon_component_template={fixture_marker=component_dynamic "
                    "inline_script={script=dynamic/key TYPE=one}}\n"
                    "weapon_component_template={fixture_marker=component_dynamic "
                    "inline_script={script=dynamic/key TYPE=two}}\n"
                ),
                "section_templates": (
                    "ship_section_template={key=section_a fixture_marker=base}\n"
                    "ship_section_template={key=section_b fixture_marker=base}\n"
                ),
                "component_sets": (
                    "component_set={key=set_a fixture_marker=base}\n"
                    "component_set={key=set_b fixture_marker=base}\n"
                ),
                "special_projects": (
                    "special_project={key=special_a fixture_marker=base}\n"
                    "special_project={key=special_b fixture_marker=base}\n"
                    "special_project={KEY=special_upper fixture_marker=base}\n"
                    "special_project={fixture_marker=special_dynamic "
                    "inline_script={script=dynamic/project TYPE=one}}\n"
                    "special_project={fixture_marker=special_dynamic "
                    "inline_script={script=dynamic/project TYPE=two}}\n"
                ),
                "global_ship_designs": (
                    "ship_design={name=ship_a fixture_marker=base}\n"
                    "ship_design={name=ship_b fixture_marker=base}\n"
                ),
                "scripted_loc": (
                    "defined_text={name=loc_a fixture_marker=base "
                    "text={localization_key=A}}\n"
                    "define_text={name=loc_b fixture_marker=base "
                    "text={localization_key=B}}\n"
                    "defined_txt={name=loc_c fixture_marker=base "
                    "text={localization_key=C}}\n"
                    "UnknownLocWrapper={name=loc_unknown "
                    "fixture_marker=loc_unknown}\n"
                    "UnknownLocWrapper={name=loc_unknown "
                    "fixture_marker=loc_unknown}\n"
                ),
                "message_types": (
                    "message_type={key=message_a fixture_marker=base}\n"
                    "message_type={key=message_b fixture_marker=base}\n"
                    "message_type={key=$DYNAMIC_MESSAGE$ "
                    "fixture_marker=message_dynamic}\n"
                    "message_type={key=$DYNAMIC_MESSAGE$ "
                    "fixture_marker=message_dynamic}\n"
                    "inline_script={script=dynamic/message fixture_marker=inline}\n"
                    "inline_script={script=dynamic/message fixture_marker=inline}\n"
                ),
            }
            for family, body in base.items():
                directory = game / "common" / family
                directory.mkdir(parents=True)
                (directory / "base.txt").write_text(body, encoding="utf-8")

            overrides = {
                "component_templates": (
                    "weapon_component_template={key=weapon_a fixture_marker=override}\n"
                ),
                "section_templates": (
                    "ship_section_template={key=section_a fixture_marker=override}\n"
                ),
                "component_sets": (
                    "component_set={key=set_a fixture_marker=override}\n"
                ),
                "special_projects": (
                    "special_project={key=special_a fixture_marker=override}\n"
                ),
                "global_ship_designs": (
                    "ship_design={name=ship_a fixture_marker=override}\n"
                ),
                "scripted_loc": (
                    "defined_text={name=loc_a fixture_marker=override "
                    "text={localization_key=A}}\n"
                ),
                "message_types": (
                    "message_type={key=message_a fixture_marker=override}\n"
                ),
            }
            mod = write_family_mod(root, "identity_override", overrides)

            with RuleService(
                game_root=game,
                enabled_mods=(mod,),
                game_version="4.5.2",
                parser=default_cwtools_bridge(),
            ) as service:
                cases = (
                    (
                        "component_templates",
                        "weapon_a",
                        "weapon_component_template",
                        "weapon_b",
                    ),
                    (
                        "section_templates",
                        "section_a",
                        "ship_section_template",
                        "section_b",
                    ),
                    ("component_sets", "set_a", "component_set", "set_b"),
                    (
                        "special_projects",
                        "special_a",
                        "special_project",
                        "special_b",
                    ),
                    ("global_ship_designs", "ship_a", "ship_design", "ship_b"),
                    ("scripted_loc", "loc_a", "defined_text", "loc_b"),
                    ("message_types", "message_a", "message_type", "message_b"),
                )
                for family, identity, wrapper, distinct in cases:
                    with self.subTest(family=family, identity=identity):
                        active = service.lookup(identity, family=family)
                        self.assertEqual(len(active), 1)
                        self.assertTrue(active[0].effective)
                        self.assertEqual(active[0].definition_type, wrapper)
                        self.assertEqual(
                            active[0].source.layer_name, "identity_override"
                        )
                        versions = service.lookup(
                            identity, family=family, include_shadowed=True
                        )
                        self.assertEqual(
                            {item.source.layer_name for item in versions},
                            {"game", "identity_override"},
                        )
                        self.assertEqual(
                            len(service.overrides(identity, family=family)), 1
                        )
                        marker = service.query_nodes(
                            key="fixture_marker", definition_key=identity
                        )
                        self.assertEqual([item.value for item in marker], ["override"])
                        self.assertTrue(marker[0].path.startswith(identity + "."))
                        source = service.source(identity, family=family)
                        self.assertIn(wrapper, source["text"])
                        self.assertEqual(
                            len(service.lookup(distinct, family=family)), 1
                        )

                self.assertEqual(
                    len(service.lookup("special_upper", family="special_projects")), 1
                )
                self.assertEqual(len(service.lookup("loc_c", family="scripted_loc")), 1)

                unresolved = (
                    ("component_templates", "fixture_marker", "component_dynamic", 2),
                    ("special_projects", "fixture_marker", "special_dynamic", 2),
                    ("scripted_loc", "fixture_marker", "loc_unknown", 2),
                    ("message_types", "fixture_marker", "message_dynamic", 2),
                    ("message_types", "fixture_marker", "inline", 2),
                )
                for family, key, value, expected in unresolved:
                    with self.subTest(family=family, unresolved=value):
                        nodes = service.query_nodes(key=key, value=value, family=family)
                        self.assertEqual(len(nodes), expected)
                        self.assertEqual(len({item.definition_id for item in nodes}), 2)

                self.assertEqual(service.package.definitions, 34)
                self.assertEqual(service.package.effective_definitions, 27)


if __name__ == "__main__":
    unittest.main()
