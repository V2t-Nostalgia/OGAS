"""Synthetic-save tests for the player fleet maintenance hooks (T-231.1)."""
from types import SimpleNamespace

import pytest

from iag.stellaris.execution import player_fleet_actions as actions
from iag.stellaris.execution.action_registry import builtin_action_registry

OWNER = 0
FLEET = 3
STARBASE = 0
SYSTEM_HOME = 0
SYSTEM_AWAY = 110
QUEUE = 5
TEMPLATE = 0


def fleet_block(*, ship_class="shipclass_military", ships=(11, 12),
                template=TEMPLATE, current_order="", order="", system=SYSTEM_HOME,
                orbit_starbase=None):
    lines = [
        f"fleet_template={template}" if template is not None else "",
        "ships={%s}" % " ".join(str(ship) for ship in ships),
        f"ship_class={ship_class}",
        ("movement_manager={\ncoordinate={\nx=1\ny=1\norigin=%d\nrandomized=no\n}\nstate=move_idle\n"
         "orbit={\norbitable={\n%s\n}\nindex=0\n}\n}")
        % (system, f"starbase={orbit_starbase}" if orbit_starbase is not None else ""),
    ]
    if current_order:
        lines.append(f"current_order={{{current_order}}}")
    if order:
        lines.append(f"order={{{order}}}")
    return "\n".join(line for line in lines if line)


UPGRADE_ORDER = (
    "upgrade_design_at_orbitable_fleet_order={\norbitable={\nstarbase=%d\n}\n"
    "status={\n{\nship=11\nupgrade_implementation={\ndesign=500\n}\nbuild_queue_item=50\nstatus=upgrade_upgrading\n}\n"
    "{\nship=12\nupgrade_implementation={\ndesign=500\n}\nbuild_queue_item=51\nstatus=upgrade_upgrading\n}\n}\n"
    "queue=%d\nself_upgrading=no\ncan_reach=yes\norder_id=%d\ncommissioner=4294967295\n}"
)
RETURN_ORDER = "return_fleet_order={exclude_allied=no home_base=yes can_reach=yes order_id=%d commissioner=4294967295}"
REPAIR_ORDER = "repair_fleet_order={exclude_allied=no home_base=no can_reach=yes order_id=%d commissioner=4294967295}"


def ship_block(design=36, upgrade=None, hull=100.0, max_hull=100.0):
    impl = f"ship_design_implementation={{design={design}" + (f" upgrade={upgrade}" if upgrade is not None else "") + " growth_stage=0}"
    return f"{impl}\nhitpoints={hull}\nmax_hitpoints={max_hull}"


def template_block(*, fleet=FLEET, target_count=2, design=36, home=STARBASE, queued=()):
    """Fleet template block in the newline-heavy shape of real save files.

    Queued reinforcement is serialized exactly as the r730 player-click save:
    the design row carries an ``items`` list of handles, and ``all_queued``
    nests the real handles inside ``construction_queue_items`` while
    ``upgrade_design_implementations`` repeats design metadata that is NOT a
    queue handle.
    """
    block = (
        f"fleet={fleet}\n"
        f"home_base=\n{{\norbitable=\n{{\nstarbase={home}\n}}\n}}\n"
        f"fleet_template_design=\n{{\n\n{{\nship_design_implementation=\n{{\ndesign={design}\nupgrade=500\ngrowth_stage=0\n}}\n"
        f"count={target_count}\n"
    )
    if queued:
        block += "items=\n{\n%s \n}\n" % " ".join(str(handle) for handle in queued)
    block += "}\n \n}\n"
    if queued:
        block += (
            "all_queued=\n{\nconstruction_queue_items=\n{\n%s \n}\nupgrade_design_implementations=\n{\n\n{\ndesign=%d\nupgrade=500\ngrowth_stage=0\n}\n}\n}\n"
            % (" ".join(str(handle) for handle in queued), design)
        )
    return block


def reinforcement_item(handle, *, queue=QUEUE, paying_country=OWNER, template=TEMPLATE,
                       design=36, upgrade=500, growth_stage=0, extra=None):
    """A real-shaped buildable_ship_reinforcement construction item record."""
    body = (
        f"queue={queue}\npaying_country={paying_country}\nprogress=0\nprogress_needed=60\n"
        "resources=\n{\nalloys=110\n}\n"
        "buildable_ship_reinforcement=\n{\nship_design_implementation=\n{\n"
        f"design={design}\nupgrade={upgrade}\ngrowth_stage={growth_stage}\n}}\n"
        f"fleet_template={template}\norbitable=\n{{\nstarbase={STARBASE}\n}}\n}}"
    )
    return extra if extra is not None else body


class Index:
    """Tiny synthetic WorldStateIndex-shaped fixture."""

    def __init__(self, *, other_owner=None, fleet_ships=(11, 12),
                 ship_class="shipclass_military", current_order="", order="",
                 system=SYSTEM_HOME, orbit_starbase=None, designs=None,
                 hull=100.0, target_count=2, queued_handles=(), starbase_owner=OWNER,
                 queue_owner=OWNER, upgrade_items=(), has_shipyard=True, template=TEMPLATE,
                 reinforce_items=None):
        fleet = fleet_block(ship_class=ship_class, ships=fleet_ships, template=template,
                            current_order=current_order, order=order, system=system,
                            orbit_starbase=orbit_starbase)
        design_rows = designs if designs is not None else {11: (36, 500), 12: (36, 500)}
        ships = {}
        for ship_id in fleet_ships:
            design, upgrade = design_rows.get(ship_id, (36, None))
            ships[ship_id] = ship_block(design=design, upgrade=upgrade, hull=hull)
        ships[STARBASE] = "fleet=99"  # station ship chain for identity resolution
        template_rows = {TEMPLATE: template_block(target_count=target_count, queued=queued_handles)} if template is not None else {}
        self._maps = {
            "country": {
                OWNER: ("fleets_manager={owned_fleets={fleet=3}}\n"
                        "fleet_template_manager={fleet_template={%s}}" % ("0" if template is not None else "")),
                **({other_owner: "fleets_manager={owned_fleets={fleet=3}}"} if other_owner is not None else {}),
            },
            "fleet": {FLEET: fleet, 99: "ships={0}\nship_class=shipclass_starbase"},
            "ships": ships,
            "fleet_template": template_rows,
            "galactic_object": {
                SYSTEM_HOME: "starbases={0}\ncoordinate={x=0 y=0}",
                SYSTEM_AWAY: "coordinate={x=1 y=1}",
            },
        }
        modules = "modules={0=shipyard}" if has_shipyard else "modules={0=starbase_laser_battery}"
        self._starbases = {
            STARBASE: f"station={STARBASE}\nshipyard_build_queue={QUEUE}\nlevel=\"starbase_level_starport\"\n{modules}"
        }
        ship_queue_items = list(upgrade_items) + list(queued_handles)
        self._queues = {QUEUE: f"owner={queue_owner}\ntype=ships\nitems={{%s}}" % " ".join(str(i) for i in ship_queue_items)}
        self._items = {
            item: (f"queue={QUEUE}\npaying_country={OWNER}\n"
                   "buildable_ship_upgrade={\nship_design=500\norbitable={\nstarbase=0\n}\nship=11\n}")
            for item in upgrade_items
        }
        overrides = reinforce_items or {}
        for handle in queued_handles:
            override = overrides.get(handle)
            self._items[handle] = reinforcement_item(handle) if override is None else override
        self._starbase_owner = starbase_owner

    def numeric_map(self, name):
        return dict(self._maps.get(name, {}))

    def optional_numeric_map(self, name):
        return dict(self._maps.get(name, {}))

    def starbases(self):
        return dict(self._starbases)

    def construction_queues(self):
        return dict(self._queues)

    def construction_items(self):
        return dict(self._items)

    def starbase_identities(self):
        return {STARBASE: {"starbase_index": STARBASE, "owner_country_id": self._starbase_owner,
                           "system_id": SYSTEM_HOME, "ownership_status": "resolved"}}


def saved_fixture(index, *, same_version=True):
    return SimpleNamespace(
        actor=OWNER,
        same_version=same_version,
        visible={"snapshot_id": "test-snapshot", "game_date": "2205.01.01"},
        snapshot=SimpleNamespace(index=index),
    )


def upgrade_target(**changes):
    return {"fleet_id": FLEET, "shipyard_starbase_id": STARBASE, **changes}


class TestValidation:
    def test_upgrade_target_uses_registered_semantic_model(self):
        assert actions.validate_fleet_target("upgrade_fleet", upgrade_target()) == upgrade_target()
        assert builtin_action_registry().get("upgrade_fleet").validate_target(upgrade_target())

    def test_return_target_uses_registered_model_without_fallback(self):
        assert builtin_action_registry().get("return_fleet_to_base").target_model.__name__ == "ReturnFleetToBaseTarget"
        assert actions.validate_fleet_target("return_fleet_to_base", {"fleet_id": 3}) == {"fleet_id": 3}
        for bad in ({"fleet_id": -1}, {"fleet_id": 1, "extra": 2}, {}, {"fleet_id": "3"}):
            with pytest.raises(Exception):
                actions.validate_fleet_target("return_fleet_to_base", bad)


class TestMeasure:
    def test_upgrade_measure_captures_exact_baseline(self):
        before = actions.measure("upgrade_fleet", upgrade_target(), OWNER, Index(orbit_starbase=STARBASE))
        assert before is not None
        assert before["shipyard"]["shipyard_build_queue_id"] == QUEUE
        assert [row["upgrade"] for row in before["upgradeable_ships"]] == [500, 500]
        assert before["orders"] == []

    def test_wrong_owner_and_ambiguous_owner_are_excluded(self):
        # A second country claiming the same fleet invalidates ownership.
        assert actions.measure("upgrade_fleet", upgrade_target(), OWNER, Index(other_owner=7)) is None
        assert actions.measure("repair_fleet", {"fleet_id": FLEET}, 7, Index()) is None

    def test_missing_shipyard_or_unowned_queue_blocks_upgrade_baseline(self):
        assert actions.measure("upgrade_fleet", upgrade_target(), OWNER, Index(has_shipyard=False))["shipyard"] is None
        assert actions.measure("upgrade_fleet", upgrade_target(), OWNER, Index(queue_owner=9))["shipyard"] is None
        assert actions.measure("upgrade_fleet", upgrade_target(), OWNER, Index(starbase_owner=9))["shipyard"] is None

    def test_reinforce_measure_binds_actual_template_and_deficit(self):
        before = actions.measure("reinforce_selected_fleet", {"fleet_template_id": TEMPLATE}, OWNER,
                                 Index(fleet_ships=(11,), target_count=2))
        assert before["deficit"] == 1
        assert before["composition"] == [{"design_id": 36, "target_count": 2, "current_count": 1, "missing_count": 1}]
        full = actions.measure("reinforce_selected_fleet", {"fleet_template_id": TEMPLATE}, OWNER, Index())
        assert full["deficit"] == 0


class TestCandidates:
    def test_upgrade_candidates_require_saved_upgrade_designs(self):
        rows = actions.candidates("upgrade_fleet",
                                  saved_fixture(Index(designs={11: (36, None), 12: (36, None)})))["candidates"]
        assert rows == []

    def test_upgrade_candidate_pairs_fleet_with_each_shipyard(self):
        rows = actions.candidates("upgrade_fleet", saved_fixture(Index()))["candidates"]
        assert len(rows) == 1
        assert rows[0]["parameters"] == upgrade_target()
        assert rows[0]["evidence"]["eligibility"] == "owned_save_target_requires_current_native_validation"

    def test_exact_target_is_enumerated_before_limit(self):
        result = actions.candidates("upgrade_fleet", saved_fixture(Index()), limit=1, target=upgrade_target())
        assert result["schema"] == "saved_department_candidates.v1"
        assert result["authority"] == "saved_candidate_requires_current_native_validation"
        assert [row["parameters"] for row in result["candidates"]] == [upgrade_target()]

    def test_disabled_fleet_is_not_a_repair_target(self):
        index = Index(hull=40.0)
        for ship in (11, 12):
            index._maps["ships"][ship] += "\ndisabled=yes"
        target = {"fleet_id": FLEET}
        assert not actions.candidates("repair_fleet", saved_fixture(index), target=target)["candidates"]
        with pytest.raises(ValueError, match="disabled"):
            actions.bindings("repair_fleet", target, OWNER, index)

    def test_repair_requires_observed_damage(self):
        assert actions.candidates("repair_fleet", saved_fixture(Index(hull=100.0)))["candidates"] == []
        assert actions.candidates("repair_fleet", saved_fixture(Index(hull=100.0)),
                                  target={"fleet_id": FLEET})["candidates"]
        rows = actions.candidates("repair_fleet", saved_fixture(Index(hull=40.0)))["candidates"]
        assert [row["parameters"] for row in rows] == [{"fleet_id": FLEET}]
        assert rows[0]["evidence"]["damaged_layers"] == ["hull"]

    def test_duplicate_maintenance_order_excludes_candidates(self):
        index = Index(hull=40.0, current_order=UPGRADE_ORDER % (0, QUEUE, 61))
        assert actions.candidates("repair_fleet", saved_fixture(index))["candidates"] == []
        index = Index(order=RETURN_ORDER % 62, hull=40.0)
        assert actions.candidates("repair_fleet", saved_fixture(index))["candidates"] == []
        index = Index(order=REPAIR_ORDER % 62, hull=40.0)
        assert actions.candidates("repair_fleet", saved_fixture(index))["candidates"] == []

    def test_return_excludes_home_orbit_but_allows_travel_within_home_system(self):
        assert actions.candidates("return_fleet_to_base", saved_fixture(Index(system=SYSTEM_HOME, orbit_starbase=STARBASE)))["candidates"] == []
        within_system = actions.candidates("return_fleet_to_base", saved_fixture(Index(system=SYSTEM_HOME)))["candidates"]
        assert within_system[0]["parameters"] == {"fleet_id": FLEET}
        rows = actions.candidates("return_fleet_to_base", saved_fixture(Index(system=SYSTEM_AWAY)))["candidates"]
        assert [row["parameters"] for row in rows] == [{"fleet_id": FLEET}]
        assert rows[0]["evidence"]["home_starbase_index"] == STARBASE
        assert rows[0]["evidence"]["home_base_source"] == "fleet_template.home_base.orbitable.starbase"

    def test_return_templateless_fleet_is_candidate_without_invented_home(self):
        # Real player-click reference: fleet 1 (science ship, no fleet template)
        # accepts Return Home — the engine picks the nearest allied starbase.
        # The fleet stays a candidate, but no destination is ever fabricated.
        rows = actions.candidates("return_fleet_to_base",
                                  saved_fixture(Index(system=SYSTEM_AWAY, template=None)))["candidates"]
        assert [row["parameters"] for row in rows] == [{"fleet_id": FLEET}]
        evidence = rows[0]["evidence"]
        assert evidence["home_starbase_index"] is None
        assert evidence["home_system_id"] is None
        assert evidence["home_base_source"] == "unresolved_no_save_backed_home_base"
        # A template-less fleet already orbiting a starbase is still a candidate:
        # the at-home exclusion is unverifiable without a home base and native
        # IsValid remains the final filter.
        rows = actions.candidates(
            "return_fleet_to_base",
            saved_fixture(Index(system=SYSTEM_HOME, orbit_starbase=STARBASE, template=None)))["candidates"]
        assert [row["parameters"] for row in rows] == [{"fleet_id": FLEET}]
        # A templated fleet already orbiting its home remains excluded.
        assert actions.candidates("return_fleet_to_base",
                                  saved_fixture(Index(system=SYSTEM_HOME, orbit_starbase=STARBASE)))["candidates"] == []

    def test_reinforce_candidates_bind_template_deficits_only(self):
        rows = actions.candidates("reinforce_selected_fleet",
                                  saved_fixture(Index(fleet_ships=(11,), target_count=2)))["candidates"]
        assert [row["parameters"] for row in rows] == [{"fleet_template_id": TEMPLATE}]
        assert rows[0]["evidence"]["deficit"] == 1
        assert actions.candidates("reinforce_selected_fleet", saved_fixture(Index()))["candidates"] == []
        queued = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,))
        assert actions.candidates("reinforce_selected_fleet", saved_fixture(queued))["candidates"] == []

    def test_version_mismatch_reports_no_observation(self):
        result = actions.candidates("repair_fleet", saved_fixture(Index(hull=10.0), same_version=False))
        assert result["status"] == "rules_version_mismatch"
        assert result["candidates"] == []

    def test_ambiguous_second_owner_excludes_all_fleet_candidates(self):
        index = Index(other_owner=7, hull=40.0, system=SYSTEM_AWAY)
        for action in ("upgrade_fleet", "repair_fleet", "return_fleet_to_base"):
            assert actions.candidates(action, saved_fixture(index))["candidates"] == []


class TestBindings:
    def test_upgrade_bindings_follow_recovered_sdk_fields(self):
        rows = {row.field: row for row in actions.bindings("upgrade_fleet", upgrade_target(), OWNER, Index())}
        assert rows["country"].reference_type == "CCountry" and rows["country"].value == OWNER
        assert rows["fleet"].reference_type == "CFleet" and rows["fleet"].value == FLEET
        assert rows["construction_queue"].reference_type == "CConstructionQueue"
        assert rows["construction_queue"].value == QUEUE
        assert rows["queue"].storage_kind == "bool" and rows["queue"].value == 0
        assert rows["queue_to_front"].storage_kind == "bool"

    def test_upgrade_bindings_reject_wrong_owner(self):
        with pytest.raises(ValueError):
            actions.bindings("upgrade_fleet", upgrade_target(), 9, Index())
        with pytest.raises(ValueError):
            actions.bindings("upgrade_fleet", upgrade_target(), OWNER, Index(other_owner=7))

    def test_reinforce_bindings_follow_recovered_sdk_fields(self):
        rows = {row.field: row for row in actions.bindings("reinforce_selected_fleet",
                                                           {"fleet_template_id": TEMPLATE}, OWNER, Index())}
        assert rows["country"].reference_type == "CCountry"
        assert rows["fleet_template"].reference_type == "CFleetTemplate"
        assert rows["fleet_template"].value == TEMPLATE

    def test_repair_and_return_require_current_runtime_click_modes(self):
        for action, target in (("repair_fleet", {"fleet_id": FLEET}),
                               ("return_fleet_to_base", {"fleet_id": FLEET})):
            with pytest.raises(ValueError):
                actions.bindings(action, target, OWNER, Index())
            from types import SimpleNamespace
            operation = "repair" if action == "repair_fleet" else "return"
            catalog = SimpleNamespace(player_order_queue_defaults={operation: 2})
            rows = {r.field: r for r in actions.bindings(action, target, OWNER, Index(), catalog)}
            assert rows["fleet"].value == FLEET and rows["country"].value == OWNER
            assert rows["queue"].value == 2
            assert rows["fleet_order"].storage_kind == "fleet_order_producer"
            assert rows["fleet_order"].text_value == operation
            with pytest.raises(ValueError, match="owned fleets"):
                actions.bindings(action, target, 9, Index(), catalog)


def post_and_save(before, *, post_date="2205.01.01", save_date="2205.02.01"):
    return ({"game_date": post_date, "department_effect_basis": {"before": before}},
            {"name": "month.sav", "sha256": "test", "date": save_date, "gamestate": ""})


class TestEffects:
    def _read(self, monkeypatch, action, target, before_index, after_index):
        before = actions.measure(action, target, OWNER, before_index)
        posted, save = post_and_save(before)
        monkeypatch.setattr(actions, "WorldStateIndex", lambda _: after_index)
        return actions.read_effect(action, target, OWNER, save, posted)

    def test_upgrade_new_order_records_and_preexisting_does_not(self, monkeypatch):
        before_index = Index()
        ordered = Index(current_order=UPGRADE_ORDER % (0, QUEUE, 61))
        result = self._read(monkeypatch, "upgrade_fleet", upgrade_target(), before_index, ordered)
        assert result["verified"] is True
        assert result["effect_stage"] == "order_recorded"
        result = self._read(monkeypatch, "upgrade_fleet", upgrade_target(), ordered, ordered)
        assert result["verified"] is None
        assert result.get("effect_stage") is None

    def test_upgrade_partial_then_complete(self, monkeypatch):
        before_index = Index()
        partial = Index(designs={11: (500, None), 12: (36, 500)})
        result = self._read(monkeypatch, "upgrade_fleet", upgrade_target(), before_index, partial)
        assert result["verified"] is None  # partial progress remains unconfirmed
        assert result["effect_stage"] == "upgrade_partial"
        complete = Index(designs={11: (500, 600), 12: (500, 600)})
        result = self._read(monkeypatch, "upgrade_fleet", upgrade_target(), before_index, complete)
        assert result["verified"] is True
        assert result["effect_stage"] == "upgrade_completed"

    def test_upgrade_queue_items_for_foreign_ship_do_not_confirm(self, monkeypatch):
        before_index = Index()
        foreign_item_index = Index()
        foreign_item_index._queues[QUEUE] = f"owner={OWNER}\ntype=ships\nitems={{70}}"
        foreign_item_index._items[70] = (f"queue={QUEUE}\npaying_country={OWNER}\n"
                                         "buildable_ship_upgrade={\nship_design=500\norbitable={\nstarbase=0\n}\nship=77\n}")
        result = self._read(monkeypatch, "upgrade_fleet", upgrade_target(), before_index, foreign_item_index)
        assert result["verified"] is None

    def test_upgrade_wrong_design_or_wrong_starbase_items_do_not_confirm(self, monkeypatch):
        before_index = Index()
        wrong_design = Index()
        wrong_design._queues[QUEUE] = f"owner={OWNER}\ntype=ships\nitems={{70}}"
        wrong_design._items[70] = (f"queue={QUEUE}\npaying_country={OWNER}\n"
                                   "buildable_ship_upgrade={\nship_design=999\norbitable={\nstarbase=0\n}\nship=11\n}")
        result = self._read(monkeypatch, "upgrade_fleet", upgrade_target(), before_index, wrong_design)
        assert result["verified"] is None
        wrong_starbase = Index()
        wrong_starbase._queues[QUEUE] = f"owner={OWNER}\ntype=ships\nitems={{70}}"
        wrong_starbase._items[70] = (f"queue={QUEUE}\npaying_country={OWNER}\n"
                                     "buildable_ship_upgrade={\nship_design=500\norbitable={\nstarbase=3\n}\nship=11\n}")
        result = self._read(monkeypatch, "upgrade_fleet", upgrade_target(), before_index, wrong_starbase)
        assert result["verified"] is None

    def test_upgrade_order_with_unmatched_status_rows_does_not_record(self, monkeypatch):
        before_index = Index()
        bad_order = UPGRADE_ORDER.replace("design=500", "design=999")
        result = self._read(monkeypatch, "upgrade_fleet", upgrade_target(), before_index,
                            Index(current_order=bad_order % (0, QUEUE, 61)))
        assert result["verified"] is None

    def test_missing_ship_never_completes_upgrade(self, monkeypatch):
        before_index = Index()
        shrunk = Index(fleet_ships=(11,), designs={11: (500, 600)})
        result = self._read(monkeypatch, "upgrade_fleet", upgrade_target(), before_index, shrunk)
        assert result.get("effect_stage") != "upgrade_completed"
        assert result["verified"] is not True

    def test_upgrade_queue_items_for_own_ship_record_order(self, monkeypatch):
        before_index = Index()
        result = self._read(monkeypatch, "upgrade_fleet", upgrade_target(), before_index, Index(upgrade_items=(50,)))
        assert result["verified"] is True
        assert result["effect_stage"] == "order_recorded"

    def test_repair_shield_only_recharge_cannot_complete(self, monkeypatch):
        # Hull undamaged in the baseline: a shield-only change proves nothing.
        before_index = Index(hull=100.0)
        result = self._read(monkeypatch, "repair_fleet", {"fleet_id": FLEET}, before_index, Index(hull=100.0))
        assert result["verified"] is None

    def test_repair_replacement_ship_cannot_complete(self, monkeypatch):
        # A damaged baseline ship leaves the fleet and a fresh ship joins: the
        # damaged hull was never repaired in place.
        before_index = Index(fleet_ships=(11, 12), hull=40.0)
        replaced = Index(fleet_ships=(12, 13), hull=100.0, designs={12: (36, 500), 13: (36, 500)})
        result = self._read(monkeypatch, "repair_fleet", {"fleet_id": FLEET}, before_index, replaced)
        assert result.get("effect_stage") != "repair_completed"
        assert result["verified"] is not True

    def test_repair_missing_after_health_cannot_confirm_completion(self, monkeypatch):
        before_index=Index(hull=40.0)
        after=Index(hull=100.0)
        for ship in (11,12):
            after._maps["ships"][ship]=after._maps["ships"][ship].replace("max_hitpoints=100.0","")
        result=self._read(monkeypatch,"repair_fleet",{"fleet_id":FLEET},before_index,after)
        assert result["verified"] is not True
        assert result.get("effect_stage")!="repair_completed"

    def test_reinforce_changed_targets_with_new_handles_do_not_confirm(self,monkeypatch):
        before_index=Index(fleet_ships=(11,),target_count=2)
        changed=Index(fleet_ships=(11,),target_count=1,queued_handles=(77,))
        result=self._read(monkeypatch,"reinforce_selected_fleet",{"fleet_template_id":TEMPLATE},before_index,changed)
        assert result["verified"] is not True
        assert result.get("effect_stage")!="order_recorded"

    def test_repair_partial_damage_stays_unconfirmed(self, monkeypatch):
        before_index = Index(hull=40.0)
        result = self._read(monkeypatch, "repair_fleet", {"fleet_id": FLEET}, before_index, Index(hull=80.0))
        assert result.get("effect_stage") != "repair_completed"

    def test_reinforce_lowered_target_count_cannot_confirm(self, monkeypatch):
        before_index = Index(fleet_ships=(11,), target_count=2)
        lowered = Index(fleet_ships=(11,), target_count=1)
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE},
                            before_index, lowered)
        assert result.get("effect_stage") != "reinforcement_completed"
        assert result["verified"] is not True

    def test_return_already_home_baseline_cannot_confirm(self, monkeypatch):
        before_index = Index(system=SYSTEM_HOME, orbit_starbase=STARBASE)
        still_home = Index(system=SYSTEM_HOME, orbit_starbase=STARBASE)
        result = self._read(monkeypatch, "return_fleet_to_base", {"fleet_id": FLEET}, before_index, still_home)
        assert result.get("effect_stage") != "return_completed"

    def test_repair_order_recorded_then_completed(self, monkeypatch):
        before_index = Index(hull=40.0)
        ordered = Index(hull=40.0, order=REPAIR_ORDER % 63)
        result = self._read(monkeypatch, "repair_fleet", {"fleet_id": FLEET}, before_index, ordered)
        assert result["verified"] is True
        assert result["effect_stage"] == "order_recorded"
        healed = Index(hull=100.0)
        result = self._read(monkeypatch, "repair_fleet", {"fleet_id": FLEET}, before_index, healed)
        assert result["verified"] is True
        assert result["effect_stage"] == "repair_completed"
        healthy = Index(hull=100.0)
        result = self._read(monkeypatch, "repair_fleet", {"fleet_id": FLEET}, healthy,
                            Index(hull=100.0, order=REPAIR_ORDER % 63))
        assert result["verified"] is True
        assert result["effect_stage"] == "order_recorded"

    def test_repair_completed_survives_persisted_json_baseline(self, monkeypatch):
        import json
        before = json.loads(json.dumps(actions.measure(
            "repair_fleet", {"fleet_id": FLEET}, OWNER, Index(hull=40.0))))
        assert all(isinstance(ship_id, str) for ship_id in before["per_ship_durability"])
        monkeypatch.setattr(actions, "WorldStateIndex", lambda _: Index(hull=100.0))
        posted, save = post_and_save(before)
        result = actions.read_effect("repair_fleet", {"fleet_id": FLEET}, OWNER, save, posted)
        assert result["verified"] is True and result["effect_stage"] == "repair_completed"

    def test_repair_return_order_token_does_not_record_repair(self, monkeypatch):
        # return_fleet_order is a distinct token: a return order never confirms
        # a repair request (real r730 reference: repair writes repair_fleet_order).
        before_index = Index(hull=40.0)
        ordered = Index(hull=40.0, order=RETURN_ORDER % 63)
        result = self._read(monkeypatch, "repair_fleet", {"fleet_id": FLEET}, before_index, ordered)
        assert result["verified"] is not True
        assert result.get("effect_stage") != "order_recorded"

    def test_reinforce_queued_then_completed(self, monkeypatch):
        before_index = Index(fleet_ships=(11,), target_count=2)
        queued = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,))
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE}, before_index, queued)
        assert result["verified"] is True
        assert result["effect_stage"] == "order_recorded"
        consumed = Index(fleet_ships=(11, 12), target_count=2)
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE}, queued, consumed)
        assert result["verified"] is True
        assert result["effect_stage"] == "reinforcement_completed"
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE}, queued, queued)
        assert result["verified"] is None

    def test_reinforce_growth_while_order_still_queued_is_not_completed(self, monkeypatch):
        # Requirement-3 fix: a same-design ship joining the fleet while the
        # reinforcement item is still queued or in progress is manual-merge /
        # unrelated growth. The order was never consumed, so completion must
        # not be attributed to it.
        before_index = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,))
        merged = Index(fleet_ships=(11, 12), target_count=2, queued_handles=(77,))
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE},
                            before_index, merged)
        assert result["verified"] is not True
        assert result.get("effect_stage") not in ("reinforcement_completed", "order_recorded")

    def test_reinforce_manual_growth_without_any_queue_is_not_completed(self, monkeypatch):
        before_index = Index(fleet_ships=(11,), target_count=2)
        merged = Index(fleet_ships=(11, 12), target_count=2)
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE},
                            before_index, merged)
        assert result["verified"] is not True
        assert result.get("effect_stage") != "reinforcement_completed"

    def test_reinforce_design_metadata_without_item_is_not_order(self, monkeypatch):
        # The nested upgrade_design_implementations integers (design/upgrade/
        # growth_stage) are metadata. A handle list containing only those
        # numbers must never record an order; only construction_queue_items
        # handles count.
        before_index = Index(fleet_ships=(11,), target_count=2)
        metadata_only = Index(fleet_ships=(11,), target_count=2)
        block = metadata_only._maps["fleet_template"][TEMPLATE]
        block = block.replace("fleet_template_design=",
                              "all_queued=\n{\nupgrade_design_implementations=\n{\n\n{\ndesign=36\nupgrade=500\ngrowth_stage=0\n}\n}\n}\nfleet_template_design=")
        metadata_only._maps["fleet_template"][TEMPLATE] = block
        measured = actions.measure("reinforce_selected_fleet", {"fleet_template_id": TEMPLATE}, OWNER, metadata_only)
        assert measured is not None
        assert measured["queued_item_handles"] == []
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE},
                            before_index, metadata_only)
        assert result["verified"] is not True
        assert result.get("effect_stage") != "order_recorded"

    def test_reinforce_foreign_country_same_number_is_not_order(self, monkeypatch):
        # A colliding item number paid by a foreign country in a foreign queue
        # never confirms the player's reinforcement order.
        before_index = Index(fleet_ships=(11,), target_count=2)
        foreign = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,),
                        reinforce_items={77: reinforcement_item(77, queue=52, paying_country=8)})
        foreign._queues[52] = "owner=8\ntype=ships\nitems={77}"
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE},
                            before_index, foreign)
        assert result["verified"] is not True
        assert result.get("effect_stage") != "order_recorded"

    def test_reinforce_foreign_owned_queue_same_number_is_not_order(self, monkeypatch):
        # Same number, player's own paying country, but the queue belongs to a
        # foreign owner: attribution must fail on the queue side as well.
        before_index = Index(fleet_ships=(11,), target_count=2)
        foreign_queue = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,),
                              reinforce_items={77: reinforcement_item(77)})
        foreign_queue._queues[QUEUE] = "owner=9\ntype=ships\nitems={77}"
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE},
                            before_index, foreign_queue)
        assert result["verified"] is not True
        assert result.get("effect_stage") != "order_recorded"

    def test_reinforce_item_for_other_template_is_not_order(self, monkeypatch):
        before_index = Index(fleet_ships=(11,), target_count=2)
        wrong_template = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,),
                               reinforce_items={77: reinforcement_item(77, template=4)})
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE},
                            before_index, wrong_template)
        assert result["verified"] is not True
        assert result.get("effect_stage") != "order_recorded"

    def test_reinforce_item_with_untargeted_design_is_not_order(self, monkeypatch):
        before_index = Index(fleet_ships=(11,), target_count=2)
        wrong_design = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,),
                             reinforce_items={77: reinforcement_item(77, design=99)})
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE},
                            before_index, wrong_design)
        assert result["verified"] is not True
        assert result.get("effect_stage") != "order_recorded"

    def test_reinforce_item_missing_record_or_row_listing_is_not_order(self, monkeypatch):
        before_index = Index(fleet_ships=(11,), target_count=2)
        # Item never appears in the item manager: the bare handle proves nothing.
        no_record = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,))
        del no_record._items[77]
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE},
                            before_index, no_record)
        assert result["verified"] is not True
        assert result.get("effect_stage") != "order_recorded"
        # Item exists but the design row never lists the handle.
        unlisted = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,))
        unlisted._maps["fleet_template"][TEMPLATE] = unlisted._maps["fleet_template"][TEMPLATE].replace(
            "items=\n{\n77 \n}\n", "")
        assert "items=" not in unlisted._maps["fleet_template"][TEMPLATE]
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE},
                            before_index, unlisted)
        assert result["verified"] is not True
        assert result.get("effect_stage") != "order_recorded"

    def test_reinforce_preexisting_item_is_not_new_effect(self, monkeypatch):
        # An item already queued in the baseline never confirms a new request,
        # even when fully attributed.
        before_index = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,))
        same = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,))
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE},
                            before_index, same)
        assert result["verified"] is not True
        assert result.get("effect_stage") != "order_recorded"

    def test_reinforce_candidates_skip_already_queued_real_handles_only(self):
        # The candidate exclusion must follow the exact construction_queue_items
        # handles, not the flattened metadata integers of the shared contract.
        queued = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,))
        assert actions.candidates("reinforce_selected_fleet", saved_fixture(queued))["candidates"] == []
        metadata_only = Index(fleet_ships=(11,), target_count=2)
        block = metadata_only._maps["fleet_template"][TEMPLATE]
        block = block.replace("fleet_template_design=",
                              "all_queued=\n{\nupgrade_design_implementations=\n{\n\n{\ndesign=36\nupgrade=500\ngrowth_stage=0\n}\n}\n}\nfleet_template_design=")
        metadata_only._maps["fleet_template"][TEMPLATE] = block
        rows = actions.candidates("reinforce_selected_fleet", saved_fixture(metadata_only))["candidates"]
        assert [row["parameters"] for row in rows] == [{"fleet_template_id": TEMPLATE}]

    def test_reinforce_measure_preserves_raw_all_queued_and_metadata(self):
        index = Index(fleet_ships=(11,), target_count=2, queued_handles=(77,))
        measured = actions.measure("reinforce_selected_fleet", {"fleet_template_id": TEMPLATE}, OWNER, index)
        assert measured["queued_item_handles"] == [77]
        assert measured["all_queued_raw"]
        assert measured["queued_upgrade_implementations"] == [{"design": 36, "upgrade": 500, "growth_stage": 0}]
        rows = measured["queued_items"]
        assert len(rows) == 1
        row = rows[0]
        assert row["attributed"] is True
        assert row["paying_country"] == OWNER
        assert row["fleet_template"] == TEMPLATE
        assert row["design"] == 36
        assert row["design_row_listed"] is True
        assert row["resources"].get("alloys") == 110.0

    def test_reinforce_design_zero_row_lists_the_handle(self, monkeypatch):
        # Regression: design 0 is a legitimate design id. The design-row items
        # lookup must not collapse it onto the absent-key sentinel (-1).
        before_index = Index(fleet_ships=(11,), target_count=2, designs={11: (0, 500)})
        before_index._maps["fleet_template"][TEMPLATE] = template_block(target_count=2, design=0)
        design0 = Index(fleet_ships=(11,), target_count=2, designs={11: (0, 500)}, queued_handles=(77,))
        design0._maps["fleet_template"][TEMPLATE] = template_block(target_count=2, design=0, queued=(77,))
        design0._items[77] = reinforcement_item(77, design=0)
        measured = actions.measure("reinforce_selected_fleet", {"fleet_template_id": TEMPLATE}, OWNER, design0)
        assert measured["queued_item_handles"] == [77]
        row = measured["queued_items"][0]
        assert row["design"] == 0
        assert row["design_row_listed"] is True
        assert row["attributed"] is True
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE},
                            before_index, design0)
        assert result["verified"] is True
        assert result["effect_stage"] == "order_recorded"

    def test_reinforce_unrelated_ship_growth_does_not_complete(self, monkeypatch):
        # A ship joins whose design is outside every template design row: the
        # deficit never moves, so nothing about reinforcement is attributed.
        before_index = Index(fleet_ships=(11,), target_count=2)
        grown = Index(fleet_ships=(11, 12), target_count=2, designs={11: (36, 500), 12: (99, None)})
        result = self._read(monkeypatch, "reinforce_selected_fleet", {"fleet_template_id": TEMPLATE}, before_index, grown)
        assert result.get("effect_stage") not in ("reinforcement_completed", "reinforcement_partial")
        assert result["verified"] is None

    def test_return_order_recorded_then_completed(self, monkeypatch):
        before_index = Index(system=SYSTEM_AWAY)
        ordered = Index(system=SYSTEM_AWAY, order=RETURN_ORDER % 64)
        result = self._read(monkeypatch, "return_fleet_to_base", {"fleet_id": FLEET}, before_index, ordered)
        assert result["verified"] is True
        assert result["effect_stage"] == "order_recorded"
        arrived = Index(system=SYSTEM_HOME, orbit_starbase=STARBASE)
        result = self._read(monkeypatch, "return_fleet_to_base", {"fleet_id": FLEET}, before_index, arrived)
        assert result["verified"] is True
        assert result["effect_stage"] == "return_completed"

    def test_return_unknown_home_arrival_at_starbase_cannot_complete(self, monkeypatch):
        # A template-less fleet (home unknown) confirms the new order, but
        # arrival at any starbase never proves completion — the destination
        # cannot be confirmed without a save-backed home base.
        before_index = Index(system=SYSTEM_AWAY, template=None)
        ordered = Index(system=SYSTEM_AWAY, template=None, order=RETURN_ORDER % 64)
        result = self._read(monkeypatch, "return_fleet_to_base", {"fleet_id": FLEET}, before_index, ordered)
        assert result["verified"] is True
        assert result["effect_stage"] == "order_recorded"
        arrived = Index(system=SYSTEM_HOME, orbit_starbase=STARBASE, template=None)
        result = self._read(monkeypatch, "return_fleet_to_base", {"fleet_id": FLEET}, before_index, arrived)
        assert result.get("effect_stage") != "return_completed"
        assert result["verified"] is not True

    def test_same_day_save_stays_unconfirmed(self, monkeypatch):
        before = actions.measure("upgrade_fleet", upgrade_target(), OWNER, Index())
        posted, save = post_and_save(before, save_date="2205.01.01")
        monkeypatch.setattr(actions, "WorldStateIndex", lambda _: Index())
        result = actions.read_effect("upgrade_fleet", upgrade_target(), OWNER, save, posted)
        assert result["verified"] is None
        assert result["reason"] == "department_effect_remains_unconfirmed"

    def test_missing_basis_stays_unconfirmed(self, monkeypatch):
        monkeypatch.setattr(actions, "WorldStateIndex", lambda _: Index())
        save = {"name": "month.sav", "sha256": "test", "date": "2205.02.01", "gamestate": ""}
        result = actions.read_effect("upgrade_fleet", upgrade_target(), OWNER, save, {"game_date": "2205.01.01"})
        assert result["verified"] is None


REAL_BEFORE_SHA256 = "578bb59f314625489d76b74eebef249c1f46c4faba90dc8ddc665b40ebe32b92"
REAL_AFTER_SHA256 = "aee8a2a79c67c6323896aa1f4f7abfc8ed86487f0f989250c822b2f95e19a5da"
REAL_REINFORCE_HANDLE = 117440512
REAL_REPAIR_BEFORE_SHA256 = "c2662c63c59bfc0dc92b3a833c3a693212bba2bb0d442270914f6b7545e7b202"
REAL_REPAIR_AFTER_SHA256 = "70ea3a2c7bc533c1d41c0d26736cbfd6bdf81570ace638c6371a5b1296dfd71e"
REAL_RETURN_BEFORE_SHA256 = "d0572cca862e941e1495bba0dd4420482221e47e1bed3e5db4407431bcaf3b82"
REAL_RETURN_AFTER_SHA256 = "f356b055da9c9dc7935747171f0a119037cc846610cc773f93b3ded4bc8f08be"
REAL_RETURN_RESULT_SHA256 = "90e67083c66de3412401b8d30a78d3f3545dc6ea02ee1c067afa92f5c256c435"


def _real_reinforce_corpus():
    """Locate the read-only r730 player-click reinforcement reference pair."""
    import os
    from pathlib import Path

    roots = []
    env = os.environ.get("OGAS_T231_EVIDENCE_ROOT")
    if env:
        roots.append(Path(env))
    here = Path(__file__).resolve()
    for ancestor in here.parents:
        candidate = ancestor / ".ogas-team" / "theaters" / "actions" / "S-2" / "r730-evidence" / "reinforce"
        if (candidate / "before.sav").exists() and (candidate / "after.sav").exists():
            roots.append(candidate.parent.parent)
            break
    for root in roots:
        pair = root / "r730-evidence" / "reinforce"
        if (pair / "before.sav").exists() and (pair / "after.sav").exists():
            return pair
    return None


@pytest.fixture(scope="module")
def real_reinforce_saves():
    from iag.stellaris.execution.save_reconciliation import read_save

    pair = _real_reinforce_corpus()
    if pair is None:
        pytest.skip("r730 reinforce evidence corpus is unavailable")
    before = read_save(pair / "before.sav")
    after = read_save(pair / "after.sav")
    assert before["sha256"] == REAL_BEFORE_SHA256
    assert after["sha256"] == REAL_AFTER_SHA256
    return before, after


class TestRealReinforceReference:
    """Offline real-save regression from the r730 player reinforcement click.

    before/after are the exact zip saves whose hashes are recorded in
    S-2/reinforce-reference-facts.json; the test is skipped when the corpus is
    absent and never fabricates a stand-in.
    """

    def test_before_measure_has_exactly_no_queued_handles(self, real_reinforce_saves):
        before, _ = real_reinforce_saves
        index = actions.WorldStateIndex(before["gamestate"])
        measured = actions.measure("reinforce_selected_fleet", {"fleet_template_id": 0}, 0, index)
        assert measured is not None
        assert measured["fleet_id"] == 3
        assert measured["deficit"] == 1
        assert measured["queued_item_handles"] == []
        assert measured["queued_items"] == []

    def test_after_measure_exactly_one_handle_attributed_to_player_template(self, real_reinforce_saves):
        _, after = real_reinforce_saves
        index = actions.WorldStateIndex(after["gamestate"])
        measured = actions.measure("reinforce_selected_fleet", {"fleet_template_id": 0}, 0, index)
        assert measured is not None
        # Exactly one queue handle: the nested design metadata 36/1849/0 of
        # all_queued.upgrade_design_implementations must not enter the list.
        assert measured["queued_item_handles"] == [REAL_REINFORCE_HANDLE]
        assert measured["queued_upgrade_implementations"] == [
            {"design": 36, "upgrade": 1849, "growth_stage": 0}]
        assert measured["all_queued_raw"]
        rows = measured["queued_items"]
        assert len(rows) == 1
        row = rows[0]
        assert row["attributed"] is True
        assert row["paying_country"] == 0
        assert row["queue_owner"] == 0
        assert row["queue_listed"] is True
        assert row["fleet_template"] == 0
        assert row["design"] == 36
        assert row["upgrade"] == 1849
        assert row["growth_stage"] == 0
        assert row["design_row_listed"] is True
        assert row["resources"].get("alloys") == 110.0

    def test_real_click_transition_records_exactly_one_new_handle(self, real_reinforce_saves):
        before, after = real_reinforce_saves
        before_index = actions.WorldStateIndex(before["gamestate"])
        basis = actions.measure("reinforce_selected_fleet", {"fleet_template_id": 0}, 0, before_index)
        assert basis is not None
        posted = {"game_date": before["date"], "department_effect_basis": {"before": basis}}
        evidence = actions.read_effect("reinforce_selected_fleet", {"fleet_template_id": 0}, 0, after, posted)
        assert evidence["verified"] is True
        assert evidence["effect_stage"] == "order_recorded"
        after_rows = evidence["observed"]["after"]
        assert after_rows["queued_item_handles"] == [REAL_REINFORCE_HANDLE]


def _s2_repair_pair():
    """Locate the read-only r730 repair reference pair under S-2."""
    import os
    from pathlib import Path

    env = os.environ.get("OGAS_T231_EVIDENCE_ROOT")
    candidates = []
    if env:
        candidates.append(Path(env) / "r730-evidence" / "repair")
    here = Path(__file__).resolve()
    for ancestor in here.parents:
        candidate = ancestor / ".ogas-team" / "theaters" / "actions" / "S-2" / "r730-evidence" / "repair"
        if (candidate / "before.sav").exists() and (candidate / "after.sav").exists():
            candidates.append(candidate)
            break
    for pair in candidates:
        if (pair / "before.sav").exists() and (pair / "after.sav").exists():
            return pair
    return None


def _shared_click_reference(name):
    """Locate the shared player-click reference directory by action name."""
    from pathlib import Path

    here = Path(__file__).resolve()
    for ancestor in here.parents:
        candidate = ancestor / ".ogas-team" / "shared" / "player-click-reference" / name
        if (candidate / "before.sav").exists():
            return candidate
    return None


@pytest.fixture(scope="module")
def real_repair_saves():
    from iag.stellaris.execution.save_reconciliation import read_save

    pair = _s2_repair_pair()
    if pair is None:
        pytest.skip("r730 repair evidence corpus is unavailable")
    before = read_save(pair / "before.sav")
    after = read_save(pair / "after.sav")
    assert before["sha256"] == REAL_REPAIR_BEFORE_SHA256
    assert after["sha256"] == REAL_REPAIR_AFTER_SHA256
    return before, after


@pytest.fixture(scope="module")
def real_return_saves():
    from iag.stellaris.execution.save_reconciliation import read_save

    reference = _shared_click_reference("return-to-base")
    if reference is None or not (reference / "result.sav").exists():
        pytest.skip("shared return-to-base player-click reference is unavailable")
    before = read_save(reference / "before.sav")
    after = read_save(reference / "after.sav")
    result = read_save(reference / "result.sav")
    assert before["sha256"] == REAL_RETURN_BEFORE_SHA256
    assert after["sha256"] == REAL_RETURN_AFTER_SHA256
    assert result["sha256"] == REAL_RETURN_RESULT_SHA256
    return before, after, result


class TestRealRepairReference:
    """Offline real-save regression from the r730 player repair click.

    Fleet 3 (ships 3/4/5, hull 190/240 each) after a real Repair Fleet click:
    current_order.repair_fleet_order {exclude_allied=no home_base=no
    can_reach=yes order_id=62 commissioner=4294967295}. No destination field:
    the engine itself chooses the nearest friendly starbase. Facts are pinned
    in S-2/repair-reference-facts.json.
    """

    def test_after_measure_exactly_one_new_repair_order(self, real_repair_saves):
        before, after = real_repair_saves
        after_index = actions.WorldStateIndex(after["gamestate"])
        measured = actions.measure("repair_fleet", {"fleet_id": 3}, 0, after_index)
        assert measured is not None
        orders = [(row["location"], row["token"], row["order_id"]) for row in measured["orders"]]
        assert orders == [("current", "repair_fleet_order", 62)]
        fields = measured["orders"][0]["fields"]
        assert fields == {"exclude_allied": "no", "home_base": "no", "can_reach": "yes",
                          "order_id": "62", "commissioner": "4294967295"}
        before_index = actions.WorldStateIndex(before["gamestate"])
        baseline = actions.measure("repair_fleet", {"fleet_id": 3}, 0, before_index)
        assert baseline is not None
        assert baseline["orders"] == []
        assert all(row["hull_ratio"] is not None and row["hull_ratio"] < 1.0
                   for row in baseline["per_ship_durability"].values())

    def test_real_click_transition_records_order_not_completion(self, real_repair_saves):
        before, after = real_repair_saves
        before_index = actions.WorldStateIndex(before["gamestate"])
        basis = actions.measure("repair_fleet", {"fleet_id": 3}, 0, before_index)
        assert basis is not None
        posted = {"game_date": before["date"], "department_effect_basis": {"before": basis}}
        evidence = actions.read_effect("repair_fleet", {"fleet_id": 3}, 0, after, posted)
        assert evidence["verified"] is True
        assert evidence["effect_stage"] == "order_recorded"
        assert evidence["observed"].get("new_order_ids") == [62]
        # Hull ratios are unchanged in the after save (repair takes time), so
        # completion is never claimed from this pair.

    def test_repair_candidates_emit_real_damaged_fleet(self, real_repair_saves):
        before, _ = real_repair_saves
        saved = SimpleNamespace(
            actor=0, same_version=True,
            visible={"snapshot_id": "real-repair", "game_date": before["date"]},
            snapshot=SimpleNamespace(index=actions.WorldStateIndex(before["gamestate"])),
        )
        rows = actions.candidates("repair_fleet", saved)["candidates"]
        assert {"fleet_id": 3} in [row["parameters"] for row in rows]
        proof = next(row["evidence"] for row in rows if row["parameters"] == {"fleet_id": 3})
        assert "hull" in proof["damaged_layers"]
        # The after save carries the repair order: the fleet is no longer a
        # duplicate-maintenance candidate.
        _, after = real_repair_saves
        saved_after = SimpleNamespace(
            actor=0, same_version=True,
            visible={"snapshot_id": "real-repair-after", "game_date": after["date"]},
            snapshot=SimpleNamespace(index=actions.WorldStateIndex(after["gamestate"])),
        )
        rows_after = actions.candidates("repair_fleet", saved_after)["candidates"]
        assert {"fleet_id": 3} not in [row["parameters"] for row in rows_after]


class TestRealReturnReference:
    """Offline real-save regression from the shared return-to-base reference.

    Fleet 1 is a science ship with NO fleet template and no save-backed home
    base. The real click writes a queued return_fleet_order (order_id 21) with
    home_base=yes and no destination field. The result save shows the fleet
    orbiting starbase 0 — but with home unknown, completion must never be
    confirmed from arrival alone.
    """

    def test_templateless_fleet_measures_and_candidates_emit(self, real_return_saves):
        before, _, _ = real_return_saves
        index = actions.WorldStateIndex(before["gamestate"])
        measured = actions.measure("return_fleet_to_base", {"fleet_id": 1}, 0, index)
        assert measured is not None
        assert measured["fleet_template_id"] is None
        assert measured["home_starbase_index"] is None
        assert measured["ship_class"] == "shipclass_science_ship"
        saved = SimpleNamespace(
            actor=0, same_version=True,
            visible={"snapshot_id": "real-return", "game_date": before["date"]},
            snapshot=SimpleNamespace(index=index),
        )
        rows = actions.candidates("return_fleet_to_base", saved)["candidates"]
        assert {"fleet_id": 1} in [row["parameters"] for row in rows]
        proof = next(row["evidence"] for row in rows if row["parameters"] == {"fleet_id": 1})
        assert proof["home_starbase_index"] is None
        assert proof["home_base_source"] == "unresolved_no_save_backed_home_base"

    def test_real_click_transition_records_queued_return_order(self, real_return_saves):
        before, after, _ = real_return_saves
        before_index = actions.WorldStateIndex(before["gamestate"])
        basis = actions.measure("return_fleet_to_base", {"fleet_id": 1}, 0, before_index)
        assert basis is not None
        posted = {"game_date": before["date"], "department_effect_basis": {"before": basis}}
        evidence = actions.read_effect("return_fleet_to_base", {"fleet_id": 1}, 0, after, posted)
        assert evidence["verified"] is True
        assert evidence["effect_stage"] == "order_recorded"
        assert evidence["observed"].get("new_order_ids") == [21]
        after_index = actions.WorldStateIndex(after["gamestate"])
        after_measure = actions.measure("return_fleet_to_base", {"fleet_id": 1}, 0, after_index)
        tokens = [(row["location"], row["token"], row["order_id"]) for row in after_measure["orders"]]
        assert ("queued", "return_fleet_order", 21) in tokens

    def test_real_result_arrival_cannot_confirm_completion(self, real_return_saves):
        before, _, result = real_return_saves
        before_index = actions.WorldStateIndex(before["gamestate"])
        basis = actions.measure("return_fleet_to_base", {"fleet_id": 1}, 0, before_index)
        assert basis is not None
        posted = {"game_date": before["date"], "department_effect_basis": {"before": basis}}
        evidence = actions.read_effect("return_fleet_to_base", {"fleet_id": 1}, 0, result, posted)
        assert evidence.get("effect_stage") != "return_completed"
        result_index = actions.WorldStateIndex(result["gamestate"])
        result_measure = actions.measure("return_fleet_to_base", {"fleet_id": 1}, 0, result_index)
        assert result_measure["movement"]["orbit_starbase_index"] == 0
        assert result_measure["movement"]["current_system_id"] == 0


def test_repair_and_return_orders_do_not_share_validation_contracts():
    from iag.stellaris.execution.windows_department import COMMANDS, scope_for

    assert COMMANDS["repair_fleet"] == COMMANDS["return_fleet_to_base"]
    assert scope_for("repair_fleet") != scope_for("return_fleet_to_base")
