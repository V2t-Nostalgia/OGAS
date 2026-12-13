"""Synthetic-save tests for the player project assignment hooks (T-231.12).

Fixture shapes are corroborated by the real corpus:

- ``collect_data_fleet_order`` serialization (special_project / sub_order /
  can_reach / order_id / commissioner): exact copy of the order carried by the
  AI science fleet 462 in ``r730-evidence/project/before.sav`` (2215.07).
- Fleet objects keyed by ``ship_class`` (science 1, constructor 2, military 3,
  starbase 4/2225) and ship-level ``leader`` joins: same save.
- Typed project rows (id/type/scope) and debris rows (no type key): same save,
  plus CARAVAN_HULK_PROJECT shape from ``S-2/project-seed-facts.json``.

No player click pair for a ship-assigned project exists in the corpus yet, so
the recorded-order evidence is labeled save-verified only, never click-verified.
"""
from types import SimpleNamespace

import pytest

from iag.stellaris.execution import player_project_assignment as actions
from iag.stellaris.execution.action_registry import builtin_action_registry

OWNER = 0
SCIENCE_FLEET = 1
CONSTRUCTOR_FLEET = 2
MILITARY_FLEET = 3
STARBASE = 4
SHIP = 11
CONSTRUCTOR_SHIP = 12
LEADER = 700
PROJECT = 10


def fleet_block(ship_class, ships, *, current_order="", order=""):
    props = ("station=yes\nvalid_for_combat=yes\norbital_station=yes" if ship_class in
             {"shipclass_starbase", "shipclass_mining_station", "shipclass_research_station"}
             else "civilian=yes\nmobile=yes\nvalid_for_combat=yes")
    lines = [
        "ships={" + " ".join(str(s) for s in ships) + "}",
        "ship_class=" + ship_class,
        "movement_manager={\ncoordinate={\nx=1\ny=1\norigin=110\nrandomized=no\n}\nstate=move_idle\n}",
        f"properties={{\n{props}\n}}",
    ]
    if current_order:
        lines.append(f"current_order={{{current_order}}}")
    if order:
        lines.append(f"order={{{order}}}")
    return "\n".join(lines)


def collect_data_order(project_id, order_id):
    """Exact field shape copied from fleet 462 of the real project/before.sav."""
    return (
        "collect_data_fleet_order={\n"
        f"special_project={project_id}\n"
        "sub_order={\nmove_to_system_point_order={\ncoordinate={\nx=102.2519\ny=-194.98425\norigin=275\n"
        "randomized=no\n}\ncan_reach=yes\ncommissioner=4294967295\n}\n}\n"
        "can_reach=yes\n"
        f"order_id={order_id}\n"
        "commissioner=4294967295\n}"
    )


def typed_project_row(pid=PROJECT, ptype="LYSATOR_PIRATE_TREASURE", scope_type="planet", scope_id=1144):
    return (f"special_project=\n{{\nid={pid}\nspecial_project=\"{ptype}\"\n"
            f"scope=\n{{\ntype={scope_type}\nid={scope_id}\nopener_id=4294967295\n}}\n}}")


def debris_project_row(pid, scope_id=33554432):
    """Debris-shaped instance: no type key, carrier/coordinate sections."""
    return (f"special_project=\n{{\nid={pid}\ndays_left=1521\ndebris={scope_id}\n"
            f"coordinate=\n{{\ntype=5\nid={scope_id}\n}}\ncarrier=\n{{\ntype=planet\nreference=4294967295\n}}\n}}")


class Index:
    """Tiny synthetic WorldStateIndex fixture corroborated by real saves."""

    def __init__(self, *, science_order="", constructor_order="", leader_country=OWNER,
                 leader_cls="scientist", leader_on_ship=True, projects=None, project_queue=(),
                 other_owner=None, extra_fleets=None):
        science = fleet_block("shipclass_science_ship", [SHIP], current_order=science_order)
        constructor = fleet_block("shipclass_constructor", [CONSTRUCTOR_SHIP], current_order=constructor_order)
        military = fleet_block("shipclass_military", [13])
        starbase = fleet_block("shipclass_starbase", [])
        fleet_map = {SCIENCE_FLEET: science, CONSTRUCTOR_FLEET: constructor,
                     MILITARY_FLEET: military, STARBASE: starbase}
        owned = [SCIENCE_FLEET, CONSTRUCTOR_FLEET, MILITARY_FLEET, STARBASE]
        if extra_fleets:
            fleet_map.update(extra_fleets)
            owned.extend(sorted(extra_fleets))
        country_rows = "fleets_manager={owned_fleets={" + " ".join(f"fleet={f}" for f in owned) + "}}\n"
        if projects is not None:
            country_rows += "\n".join(projects)
        if project_queue:
            country_rows += "\ntech_status={\nphysics_queue={\n" + "".join(
                "{\nspecial_project=" + str(pid) + "\n}\n" for pid in project_queue) + "}\n}"
        self._maps = {
            "country": {
                OWNER: country_rows,
                **({other_owner: "fleets_manager={owned_fleets={fleet=1 fleet=2}}"}
                   if other_owner is not None else {}),
            },
            "fleet": fleet_map,
            "ships": {
                SHIP: f"leader={LEADER if leader_on_ship else 4294967295}",
                CONSTRUCTOR_SHIP: "leader=4294967295",
                13: "leader=4294967295",
            },
            "leaders": {LEADER: f'class="{leader_cls}"\ncountry={leader_country}'},
            "galactic_object": {},
        }

    def numeric_map(self, name):
        return dict(self._maps.get(name, {}))

    def optional_numeric_map(self, name):
        return dict(self._maps.get(name, {}))

    def planets(self):
        return {}

    def optional_section(self, name, allow_indent=False):
        return ""


def saved_fixture(index, *, same_version=True):
    return SimpleNamespace(
        actor=OWNER,
        same_version=same_version,
        visible={"snapshot_id": "test-snapshot", "game_date": "2205.01.01"},
        snapshot=SimpleNamespace(index=index),
    )


def post_and_save(before, *, post_date="2205.01.01", save_date="2205.02.01"):
    return ({"game_date": post_date, "department_effect_basis": {"before": before}},
            {"name": "month.sav", "sha256": "test", "date": save_date, "gamestate": ""})


class TestValidation:
    def test_target_uses_registered_model(self):
        assert actions.validate_assignment_target(
            "assign_special_project", {"fleet_id": 1, "special_project_id": 10}
        ) == {"fleet_id": 1, "special_project_id": 10}
        assert builtin_action_registry().get("assign_special_project").target_model.__name__ == \
            "AssignSpecialProjectTarget"


class TestCandidates:
    PROJECTS = [typed_project_row(PROJECT), typed_project_row(12, ptype="CARAVAN_HULK_PROJECT",
                                                              scope_type="ambient_object", scope_id=83886308)]

    def test_mobile_fleets_of_any_class_pair_with_unassigned_projects(self):
        stations = {40: fleet_block("shipclass_mining_station", []), 41: fleet_block("shipclass_research_station", [])}
        rows = actions.candidates("assign_special_project",
                                  saved_fixture(Index(projects=self.PROJECTS, extra_fleets=stations)))["candidates"]
        pairs = [(row["parameters"]["fleet_id"], row["parameters"]["special_project_id"]) for row in rows]
        assert (SCIENCE_FLEET, PROJECT) in pairs
        assert (CONSTRUCTOR_FLEET, PROJECT) in pairs
        assert (MILITARY_FLEET, 12) in pairs
        # Starbases and mining/research stations serialize as fleet objects but
        # carry properties.station=yes: never candidates.
        assert all(fleet_id not in {STARBASE, 40, 41} for fleet_id, _ in pairs)
        science = next(row for row in rows if row["parameters"]["fleet_id"] == SCIENCE_FLEET)
        assert science["evidence"]["project_type"] == "LYSATOR_PIRATE_TREASURE"
        assert science["evidence"]["fleet_ship_class"] == "shipclass_science_ship"
        assert science["evidence"]["scientist_crewed"] is True
        assert science["evidence"]["ship_requirement_classification"] == "unresolved_no_runtime_definition_index"
        constructor = next(row for row in rows if row["parameters"]["fleet_id"] == CONSTRUCTOR_FLEET)
        assert constructor["evidence"]["scientist_crewed"] is False  # No leader is plain evidence, not a rejection.

    def test_unstaffed_science_is_excluded_but_constructor_remains(self):
        rows = actions.candidates("assign_special_project",
            saved_fixture(Index(projects=self.PROJECTS, leader_on_ship=False)))["candidates"]
        assert all(row["parameters"]["fleet_id"] != SCIENCE_FLEET for row in rows)
        assert any(row["parameters"]["fleet_id"] == CONSTRUCTOR_FLEET for row in rows)

    def test_project_with_existing_owned_assignment_order_excluded(self):
        index = Index(projects=self.PROJECTS, constructor_order=collect_data_order(PROJECT, 40))
        rows = actions.candidates("assign_special_project", saved_fixture(index))["candidates"]
        assert all(row["parameters"]["special_project_id"] != PROJECT for row in rows)
        # The constructor fleet itself is busy on the project: no rows from it at all.
        assert all(row["parameters"]["fleet_id"] != CONSTRUCTOR_FLEET for row in rows)
        assert rows  # The other project remains for the other fleets.

    def test_country_research_queue_project_excluded(self):
        index = Index(projects=self.PROJECTS, project_queue=(PROJECT,))
        rows = actions.candidates("assign_special_project", saved_fixture(index))["candidates"]
        assert all(row["parameters"]["special_project_id"] != PROJECT for row in rows)
        assert any(row["parameters"]["special_project_id"] == 12 for row in rows)

    def test_foreign_or_ambiguous_fleet_excluded(self):
        index = Index(projects=self.PROJECTS, other_owner=7)
        rows = actions.candidates("assign_special_project", saved_fixture(index))["candidates"]
        # Ambiguously-claimed science and constructor fleets drop out entirely;
        # the unambiguously owned military fleet stays.
        assert rows
        assert all(row["parameters"]["fleet_id"] == MILITARY_FLEET for row in rows)

    def test_rules_version_mismatch_yields_no_rows(self):
        result = actions.candidates("assign_special_project",
                                    saved_fixture(Index(projects=self.PROJECTS), same_version=False))
        assert result["candidates"] == []
        assert result["status"] == "rules_version_mismatch"

    def test_exact_target_enumerated_before_limit(self):
        target = {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": 12}
        result = actions.candidates("assign_special_project", saved_fixture(Index(projects=self.PROJECTS)),
                                    limit=1, target=target)
        assert [row["parameters"] for row in result["candidates"]] == [target]
        assert result["schema"] == "saved_department_candidates.v1"
        assert result["authority"] == "saved_candidate_requires_current_native_validation"

    def test_debris_project_without_type_key_remains_candidate_with_null_type(self):
        index = Index(projects=[debris_project_row(3)])
        rows = actions.candidates("assign_special_project", saved_fixture(index))["candidates"]
        assert rows
        assert rows[0]["evidence"]["project_type"] is None
        assert rows[0]["evidence"]["scope_type"] is None  # No invented scope for debris rows.


class TestBindings:
    def test_exact_layout_without_galactic_object(self):
        catalog = SimpleNamespace(player_order_queue_defaults={"project": 2})
        rows = {row.field: row for row in actions.bindings(
            "assign_special_project", {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": PROJECT},
            OWNER, Index(projects=[typed_project_row()]), catalog)}
        assert rows["fleet"].storage_kind == "ref" and rows["fleet"].reference_type == "CFleet"
        assert rows["fleet"].value == CONSTRUCTOR_FLEET
        assert rows["id"].storage_kind == "u32" and rows["id"].value == PROJECT
        assert rows["queue"].storage_kind == "i32" and rows["queue"].value == 2
        assert len(rows) == 3
        assert "galactic_object" not in rows
        assert "country" not in rows

    def test_missing_catalog_default_refuses_instead_of_constant(self):
        with pytest.raises(ValueError, match="queue mode"):
            actions.bindings("assign_special_project", {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": PROJECT},
                             OWNER, Index(projects=[typed_project_row()]))
        with pytest.raises(ValueError, match="queue mode"):
            actions.bindings("assign_special_project", {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": PROJECT},
                             OWNER, Index(projects=[typed_project_row()]),
                             SimpleNamespace(player_order_queue_defaults={"repair": 2}))

    def test_foreign_or_missing_fleet_rejected(self):
        catalog = SimpleNamespace(player_order_queue_defaults={"project": 2})
        target = {"fleet_id": SCIENCE_FLEET, "special_project_id": PROJECT}
        with pytest.raises(ValueError):
            actions.bindings("assign_special_project", target, OWNER, Index(other_owner=7,
                                                                            projects=[typed_project_row()]), catalog)
        with pytest.raises(ValueError):
            actions.bindings("assign_special_project", {"fleet_id": 999, "special_project_id": PROJECT},
                             OWNER, Index(projects=[typed_project_row()]), catalog)

    def test_foreign_or_absent_project_rejected(self):
        catalog = SimpleNamespace(player_order_queue_defaults={"project": 2})
        # A fleet the actor does not own is rejected at the ownership gate.
        with pytest.raises(ValueError, match="owned fleets"):
            actions.bindings("assign_special_project", {"fleet_id": SCIENCE_FLEET, "special_project_id": PROJECT},
                             9, Index(projects=[typed_project_row()]), catalog)
        with pytest.raises(ValueError, match="owned country"):
            actions.bindings("assign_special_project", {"fleet_id": SCIENCE_FLEET, "special_project_id": 77},
                             OWNER, Index(projects=[typed_project_row()]), catalog)


class TestMeasure:
    def test_baseline_records_orders_project_identity_and_crew(self):
        index = Index(projects=[typed_project_row()], science_order=collect_data_order(5, 20))
        result = actions.measure("assign_special_project", {"fleet_id": SCIENCE_FLEET, "special_project_id": PROJECT},
                                 OWNER, index)
        assert result["ship_class"] == "shipclass_science_ship"
        assert result["scientist_crewed"] is True
        assert result["project"]["type"] == "LYSATOR_PIRATE_TREASURE"
        assert result["project"]["scope_type"] == "planet"
        assert result["project"]["scope_id"] == 1144
        tokens = [(row["token"], row["order_id"]) for row in result["orders"]]
        assert ("collect_data_fleet_order", 20) in tokens

    def test_constructor_without_leader_measures_normally(self):
        index = Index(projects=[typed_project_row()])
        result = actions.measure("assign_special_project",
                                 {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": PROJECT}, OWNER, index)
        assert result["ship_class"] == "shipclass_constructor"
        assert result["scientist_crewed"] is False

    def test_absent_project_keeps_measurement_with_null_project(self):
        index = Index(projects=[typed_project_row()])
        result = actions.measure("assign_special_project", {"fleet_id": SCIENCE_FLEET, "special_project_id": 99},
                                 OWNER, index)
        assert result is not None
        assert result["project"] is None

    def test_foreign_fleet_measures_nothing(self):
        assert actions.measure("assign_special_project", {"fleet_id": SCIENCE_FLEET, "special_project_id": PROJECT},
                               OWNER, Index(other_owner=7, projects=[typed_project_row()])) is None


class TestEffects:
    def _read(self, monkeypatch, target, before_index, after_index):
        before = actions.measure("assign_special_project", target, OWNER, before_index)
        posted, save = post_and_save(before)
        monkeypatch.setattr(actions, "WorldStateIndex", lambda _: after_index)
        return actions.read_effect("assign_special_project", target, OWNER, save, posted)

    def test_new_matching_order_records(self, monkeypatch):
        target = {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": PROJECT}
        before_index = Index(projects=[typed_project_row()])
        after_index = Index(projects=[typed_project_row()], constructor_order=collect_data_order(PROJECT, 55))
        result = self._read(monkeypatch, target, before_index, after_index)
        assert result["verified"] is True
        assert result["effect_stage"] == "order_recorded"
        assert result["observed"]["new_order_ids"] == [55]
        assert result["observed"]["order_token_status"] == \
            "4_6_0_player_click_constructor_project12_order97"

    def test_preexisting_same_order_never_confirms(self, monkeypatch):
        target = {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": PROJECT}
        ordered = Index(projects=[typed_project_row()], constructor_order=collect_data_order(PROJECT, 55))
        result = self._read(monkeypatch, target, ordered, ordered)
        assert result["verified"] is None
        assert result["reason"] == "department_effect_remains_unconfirmed"

    def test_order_for_other_project_never_confirms(self, monkeypatch):
        target = {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": PROJECT}
        before_index = Index(projects=[typed_project_row()])
        wrong = Index(projects=[typed_project_row()], constructor_order=collect_data_order(12, 56))
        result = self._read(monkeypatch, target, before_index, wrong)
        assert result["verified"] is None
        assert result["reason"] == "department_effect_remains_unconfirmed"

    def test_project_type_swap_under_same_local_id_never_confirms(self, monkeypatch):
        target = {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": PROJECT}
        before_index = Index(projects=[typed_project_row()])
        swapped = Index(projects=[typed_project_row(PROJECT, ptype="CARAVAN_HULK_PROJECT",
                                                    scope_type="ambient_object", scope_id=83886308)],
                        constructor_order=collect_data_order(PROJECT, 57))
        result = self._read(monkeypatch, target, before_index, swapped)
        assert result["verified"] is None
        assert result["reason"] == "department_effect_remains_unconfirmed"
        assert result["observed"].get("project_identity_changed") is True

    def test_project_scope_change_never_confirms(self, monkeypatch):
        target = {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": PROJECT}
        before_index = Index(projects=[typed_project_row()])
        rescoped = Index(projects=[typed_project_row(PROJECT, scope_id=9999)],
                         constructor_order=collect_data_order(PROJECT, 58))
        result = self._read(monkeypatch, target, before_index, rescoped)
        assert result["verified"] is None
        assert result["reason"] == "department_effect_remains_unconfirmed"

    def test_debris_target_replaced_under_same_id_cannot_confirm(self, monkeypatch):
        target = {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": 3}
        before_index = Index(projects=[debris_project_row(3, scope_id=33554432)])
        replaced = Index(projects=[debris_project_row(3, scope_id=33554433)],
            constructor_order=collect_data_order(3, 59))
        result = self._read(monkeypatch, target, before_index, replaced)
        assert result["verified"] is None
        assert result["reason"] == "department_effect_remains_unconfirmed"
        assert result["observed"]["project_identity_changed"] is True

    def test_project_disappearance_stays_unconfirmed_not_completed(self, monkeypatch):
        target = {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": PROJECT}
        before_index = Index(projects=[typed_project_row()])
        gone = Index(projects=[], constructor_order=collect_data_order(PROJECT, 59))
        result = self._read(monkeypatch, target, before_index, gone)
        assert result["verified"] is not True
        assert result.get("effect_stage") is None
        assert result["observed"]["project_absent"] is True

    def test_days_left_timeout_never_marks_start_or_completion(self, monkeypatch):
        # days_left exists on debris rows; a bare timeout countdown never
        # influences the verdict either way.
        target = {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": 3}
        before_index = Index(projects=[debris_project_row(3)])
        unchanged = Index(projects=[debris_project_row(3)])
        result = self._read(monkeypatch, target, before_index, unchanged)
        assert result["verified"] is None
        assert result["reason"] == "department_effect_remains_unconfirmed"

    def test_unrelated_fleet_orders_never_confirm(self, monkeypatch):
        target = {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": PROJECT}
        before_index = Index(projects=[typed_project_row()])
        # The science fleet gets the order instead of the constructor target.
        wrong_fleet = Index(projects=[typed_project_row()], science_order=collect_data_order(PROJECT, 60))
        result = self._read(monkeypatch, target, before_index, wrong_fleet)
        assert result["verified"] is None
        assert result["reason"] == "department_effect_remains_unconfirmed"

    def test_no_change_stays_unknown_after_later_save(self, monkeypatch):
        target = {"fleet_id": CONSTRUCTOR_FLEET, "special_project_id": PROJECT}
        before_index = Index(projects=[typed_project_row()])
        result = self._read(monkeypatch, target, before_index, Index(projects=[typed_project_row()]))
        assert result["verified"] is None
        assert result["reason"] == "department_effect_remains_unconfirmed"
