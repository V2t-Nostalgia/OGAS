"""Synthetic-save tests for the player science hooks (T-231.2).

Fixture shapes are corroborated by the real corpus: research_anomaly_order
(return-to-base fleet 1), excavate_archaeological_site_fleet_order
(build-colony-ship), country.special_project rows (build-colony-ship) and
leader/ship staffing (return-to-base ship 1 / leader 352321541). Anomaly
completion-by-removal and project start via days_left lack real click capture;
they are labeled provisional in evidence output.
"""
from types import SimpleNamespace

import pytest

from iag.stellaris.execution import player_science_actions as actions
from iag.stellaris.execution.action_registry import builtin_action_registry

OWNER = 0
FLEET = 1
SHIP = 11
LEADER = 700
PLANET = 107
ANOMALY_PLANET = 3097
SITE = 5
PROJECT = 10


def science_fleet_block(*, current_order="", order=""):
    lines = [
        f"ships={{{SHIP}}}",
        "ship_class=shipclass_science_ship",
        "movement_manager={\ncoordinate={\nx=1\ny=1\norigin=110\nrandomized=no\n}\nstate=move_idle\n}",
    ]
    if current_order:
        lines.append(f"current_order={{{current_order}}}")
    if order:
        lines.append(f"order={{{order}}}")
    return "\n".join(lines)


ANOMALY_ORDER = (
    "research_anomaly_order={\nplanet=%d\nprogress=0\ncan_reach=yes\norder_id=%d\ncommissioner=4294967295\n}"
)
EXCAVATE_ORDER = (
    "excavate_archaeological_site_fleet_order={\ncan_reach=yes\norder_id=%d\ncommissioner=4294967295\n"
    "archaeological_site=%d\nprogress=0\n}"
)


def leader_block(*, cls="scientist", country=OWNER):
    return f'class="{cls}"\ncountry={country}'


def project_row(*, pid=PROJECT, ptype="LYSATOR_PIRATE_TREASURE", days_left=None, scope_type="planet", scope_id=1144):
    days = f"\ndays_left={days_left}" if days_left is not None else ""
    return (f"special_project=\n{{\nid={pid}\nspecial_project=\"{ptype}\"{days}\n"
            f"scope=\n{{\ntype={scope_type}\nid={scope_id}\nopener_id=4294967295\n}}\n}}")


class Index:
    """Tiny synthetic WorldStateIndex fixture corroborated by real saves."""

    def __init__(self, *, leader_cls="scientist", leader_country=OWNER, leader_on_ship=True,
                 anomaly=True, surveyed_by=OWNER, current_order="", order="",
                 sites=None, projects=None, other_owner=None, second_fleet_order="", project_queue=()):
        fleet = science_fleet_block(current_order=current_order, order=order)
        fleet2 = science_fleet_block(current_order=second_fleet_order) if second_fleet_order else None
        country_rows = ("fleets_manager={owned_fleets={fleet=1" + (" fleet=2" if fleet2 else "") + "}}\n")
        if projects is not None:
            country_rows += "\n".join(projects)
        if project_queue:
            country_rows += "\ntech_status={\nphysics_queue={\n" + "".join(
                "{\nspecial_project=" + str(pid) + "\n}\n" for pid in project_queue) + "}\n}"
        self._maps = {
            "country": {
                OWNER: country_rows,
                **({other_owner: "fleets_manager={owned_fleets={fleet=1}}"} if other_owner is not None else {}),
            },
            "fleet": {FLEET: fleet, **({2: fleet2} if fleet2 else {})},
            "ships": {SHIP: f"leader={LEADER if leader_on_ship else 4294967295}"},
            "leaders": {LEADER: leader_block(cls=leader_cls, country=leader_country)},
            "galactic_object": {110: f"planet={ANOMALY_PLANET}\nplanet={PLANET}"},
        }
        self._planets = {
            ANOMALY_PLANET: ("anomaly=\"STORMS_PREC_ONE\"\n" if anomaly else "") + f"surveyed_by={surveyed_by}",
            PLANET: f"surveyed_by={surveyed_by}",
        }
        self._sites = dict(sites) if sites is not None else {
            SITE: ("location={\ntype=2\nid=%d\n}\nlast_excavator_country=4294967295\nexcavator_fleet=4294967295\n"
                   "type=\"site_debris_belt\"\nindex=0\nclues=0\ndays_left=90\ndifficulty=3" % PLANET)
        }

    def numeric_map(self, name):
        return dict(self._maps.get(name, {}))

    def optional_numeric_map(self, name):
        return dict(self._maps.get(name, {}))

    def planets(self):
        return dict(self._planets)

    def optional_section(self, name, allow_indent=False):
        if name == "archaeological_sites" and self._sites is not None:
            rows = "\n".join(f"{sid}=\n{{\n{blk}\n}}" for sid, blk in self._sites.items())
            return f"sites=\n{{\n{rows}\n}}"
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
    def test_targets_use_registered_models(self):
        assert actions.validate_science_target("research_anomaly", {"fleet_id": 1, "planet_id": 107}) == \
            {"fleet_id": 1, "planet_id": 107}
        assert actions.validate_science_target("excavate_archaeological_site",
                                               {"fleet_id": 1, "archaeological_site_id": 5})
        assert actions.validate_science_target("start_special_project", {"special_project_id": 10})
        assert builtin_action_registry().get("research_anomaly").target_model.__name__ == "ResearchAnomalyTarget"


class TestCandidates:
    def test_anomaly_candidates_require_staffed_scientist(self):
        rows = actions.candidates("research_anomaly", saved_fixture(Index()))["candidates"]
        assert [row["parameters"] for row in rows] == [{"fleet_id": FLEET, "planet_id": ANOMALY_PLANET}]
        # Wrong class leader: not a scientist.
        assert actions.candidates("research_anomaly", saved_fixture(Index(leader_cls="official")))["candidates"] == []
        # Foreign leader country.
        assert actions.candidates("research_anomaly", saved_fixture(Index(leader_country=9)))["candidates"] == []
        # No assigned leader.
        assert actions.candidates("research_anomaly", saved_fixture(Index(leader_on_ship=False)))["candidates"] == []

    def test_anomaly_candidates_require_surveyed_anomaly(self):
        assert actions.candidates("research_anomaly", saved_fixture(Index(anomaly=False)))["candidates"] == []
        assert actions.candidates("research_anomaly", saved_fixture(Index(surveyed_by=16777219)))["candidates"] == []

    def test_anomaly_in_progress_excluded(self):
        index = Index(second_fleet_order=ANOMALY_ORDER % (ANOMALY_PLANET, 40))
        assert actions.candidates("research_anomaly", saved_fixture(index))["candidates"] == []
        # Fleet itself already researching anything: no second anomaly order.
        index = Index(current_order=ANOMALY_ORDER % (PLANET, 40))
        assert actions.candidates("research_anomaly", saved_fixture(index))["candidates"] == []

    def test_wrong_owner_and_ambiguous_owner_excluded(self):
        assert actions.candidates("research_anomaly", saved_fixture(Index()), )["candidates"]
        assert actions.candidates("research_anomaly", saved_fixture(Index(other_owner=7)))["candidates"] == []

    def test_excavate_candidates_bind_site_and_fleet(self):
        rows = actions.candidates("excavate_archaeological_site", saved_fixture(Index()))["candidates"]
        assert [row["parameters"] for row in rows] == [{"fleet_id": FLEET, "archaeological_site_id": SITE}]
        assert rows[0]["evidence"]["site_type"] == "site_debris_belt"

    def test_excavate_in_progress_excluded(self):
        index = Index(second_fleet_order=EXCAVATE_ORDER % (50, SITE))
        assert actions.candidates("excavate_archaeological_site", saved_fixture(index))["candidates"] == []

    def test_excavate_unsurveyed_location_excluded(self):
        assert actions.candidates("excavate_archaeological_site",
                                  saved_fixture(Index(surveyed_by=16777219)))["candidates"] == []

    def test_special_project_candidates_only_unstarted(self):
        projects = [project_row(pid=PROJECT, days_left=None), project_row(pid=12, ptype="CARAVAN_HULK_PROJECT", days_left=3240)]
        rows = actions.candidates("start_special_project", saved_fixture(Index(projects=projects)))["candidates"]
        assert [row["parameters"] for row in rows] == [{"special_project_id": PROJECT}, {"special_project_id": 12}]
        active = actions.candidates("start_special_project", saved_fixture(
            Index(projects=projects, project_queue=(PROJECT,))))["candidates"]
        assert [row["parameters"] for row in active] == [{"special_project_id": 12}]
        assert rows[0]["evidence"]["project_type"] == "LYSATOR_PIRATE_TREASURE"
        assert rows[0]["evidence"]["availability_basis"] == "absent_from_owned_technology_research_queues"

    def test_exact_target_enumerated_before_limit(self):
        target = {"fleet_id": FLEET, "planet_id": ANOMALY_PLANET}
        result = actions.candidates("research_anomaly", saved_fixture(Index()), limit=1, target=target)
        assert [row["parameters"] for row in result["candidates"]] == [target]
        assert result["schema"] == "saved_department_candidates.v1"
        assert result["authority"] == "saved_candidate_requires_current_native_validation"


class TestBindings:
    def test_single_anomaly_uses_exact_planet_and_catalog_click_queue(self):
        target = {"fleet_id": FLEET, "planet_id": ANOMALY_PLANET}
        with pytest.raises(ValueError, match="queue mode"):
            actions.bindings("research_anomaly", target, OWNER, Index())
        catalog = type("Catalog", (), {"player_order_queue_defaults": {"anomaly": 0}})()
        rows = {r.field: r for r in actions.bindings("research_anomaly", target, OWNER, Index(), catalog)}
        assert rows["planet"].reference_type == "CPlanet" and rows["planet"].value == ANOMALY_PLANET
        assert rows["queue"].value == 0
        assert "galactic_object" not in rows

    def test_excavate_bindings_follow_sdk_fields(self):
        rows = {row.field: row for row in actions.bindings("excavate_archaeological_site",
                                                           {"fleet_id": FLEET, "archaeological_site_id": SITE}, OWNER, Index(),
                                                           catalog=type("Catalog", (), {"excavate_queue_default": 7})())}
        assert rows["archaeological_site"].reference_type == "CArchaeologicalSite"
        assert rows["archaeological_site"].value == SITE
        assert rows["queue"].value == 7

    def test_excavate_requires_recovered_queue_default(self):
        with pytest.raises(ValueError, match="queue default"):
            actions.bindings("excavate_archaeological_site",
                            {"fleet_id": FLEET, "archaeological_site_id": SITE}, OWNER, Index())

    def test_bindings_reject_unstaffed_or_foreign_fleets(self):
        with pytest.raises(ValueError):
            actions.bindings("research_anomaly", {"fleet_id": FLEET, "planet_id": ANOMALY_PLANET}, OWNER,
                             Index(leader_cls="official"))
        with pytest.raises(ValueError):
            actions.bindings("research_anomaly", {"fleet_id": FLEET, "planet_id": ANOMALY_PLANET}, OWNER,
                             Index(other_owner=7))

    def test_country_project_binds_owned_local_id_and_country(self):
        rows = {r.field: r for r in actions.bindings(
            "start_special_project", {"special_project_id": PROJECT}, OWNER, Index(projects=[project_row()]))}
        assert rows["country"].value == OWNER
        assert rows["special_project"].value == PROJECT
        with pytest.raises(ValueError, match="owned country"):
            actions.bindings("start_special_project", {"special_project_id": PROJECT}, 9, Index())


class TestEffects:
    def _read(self, monkeypatch, action, target, before_index, after_index):
        before = actions.measure(action, target, OWNER, before_index)
        posted, save = post_and_save(before)
        monkeypatch.setattr(actions, "WorldStateIndex", lambda _: after_index)
        return actions.read_effect(action, target, OWNER, save, posted)

    def test_anomaly_new_order_records_preexisting_does_not(self, monkeypatch):
        before_index = Index()
        ordered = Index(current_order=ANOMALY_ORDER % (ANOMALY_PLANET, 60))
        target = {"fleet_id": FLEET, "planet_id": ANOMALY_PLANET}
        result = self._read(monkeypatch, "research_anomaly", target, before_index, ordered)
        assert result["verified"] is True
        assert result["effect_stage"] == "order_recorded"
        result = self._read(monkeypatch, "research_anomaly", target, ordered, ordered)
        assert result["verified"] is None

    def test_anomaly_order_for_other_planet_does_not_confirm(self, monkeypatch):
        before_index = Index()
        wrong = Index(current_order=ANOMALY_ORDER % (PLANET, 61))
        target = {"fleet_id": FLEET, "planet_id": ANOMALY_PLANET}
        result = self._read(monkeypatch, "research_anomaly", target, before_index, wrong)
        assert result["verified"] is None

    def test_anomaly_completion_removal_provisional(self, monkeypatch):
        before_index = Index()
        cleared = Index(anomaly=False)
        target = {"fleet_id": FLEET, "planet_id": ANOMALY_PLANET}
        result = self._read(monkeypatch, "research_anomaly", target, before_index, cleared)
        assert result["verified"] is True
        assert result["effect_stage"] == "anomaly_completed"
        assert result["observed"]["completion_evidence"] == "anomaly_key_removed_provisional_not_click_verified"

    def test_excavate_new_order_records_and_other_site_does_not(self, monkeypatch):
        target = {"fleet_id": FLEET, "archaeological_site_id": SITE}
        ordered = Index(current_order=EXCAVATE_ORDER % (70, SITE))
        result = self._read(monkeypatch, "excavate_archaeological_site", target, Index(), ordered)
        assert result["verified"] is True
        assert result["effect_stage"] == "order_recorded"
        wrong = Index(current_order=EXCAVATE_ORDER % (70, 99))
        result = self._read(monkeypatch, "excavate_archaeological_site", target, Index(), wrong)
        assert result["verified"] is None

    def test_excavate_partial_progress_requires_owned_excavator(self, monkeypatch):
        target = {"fleet_id": FLEET, "archaeological_site_id": SITE}
        before_index = Index()
        progressed = Index(sites={SITE: (
            "location={\ntype=2\nid=%d\n}\nlast_excavator_country=0\nexcavator_fleet=%d\n"
            "type=\"site_debris_belt\"\nindex=0\nclues=1\ndays_left=60\ndifficulty=3" % (PLANET, FLEET))})
        result = self._read(monkeypatch, "excavate_archaeological_site", target, before_index, progressed)
        assert result.get("effect_stage") == "excavation_partial"
        foreign = Index(sites={SITE: (
            "location={\ntype=2\nid=%d\n}\nlast_excavator_country=0\nexcavator_fleet=999\n"
            "type=\"site_debris_belt\"\nindex=0\nclues=1\ndays_left=60\ndifficulty=3" % PLANET)})
        result = self._read(monkeypatch, "excavate_archaeological_site", target, before_index, foreign)
        assert result.get("effect_stage") != "excavation_partial"

    def test_project_start_requires_owned_research_queue_head(self, monkeypatch):
        target = {"special_project_id": PROJECT}
        before_index = Index(projects=[project_row(pid=PROJECT, days_left=None)])
        started = Index(projects=[project_row(pid=PROJECT, days_left=None)], project_queue=(PROJECT,))
        result = self._read(monkeypatch, "start_special_project", target, before_index, started)
        assert result["verified"] is True
        assert result["effect_stage"] == "project_started"
        assert result["observed"]["start_evidence"] == "owned_project_added_at_technology_queue_head_real_click_t231"
        deadline = Index(projects=[project_row(pid=PROJECT, days_left=3000)])
        assert self._read(monkeypatch, "start_special_project", target, before_index, deadline)["verified"] is not True
        other = Index(projects=[project_row(pid=PROJECT)], project_queue=(PROJECT + 1,))
        assert self._read(monkeypatch, "start_special_project", target, before_index, other)["verified"] is not True

    def test_project_absence_stays_unconfirmed(self, monkeypatch):
        target = {"special_project_id": PROJECT}
        before_index = Index(projects=[project_row(pid=PROJECT, days_left=None)])
        gone = Index(projects=[])
        result = self._read(monkeypatch, "start_special_project", target, before_index, gone)
        assert result["verified"] is not True
        assert result.get("effect_stage") is None

    def test_unrelated_changes_do_not_confirm(self, monkeypatch):
        target = {"fleet_id": FLEET, "planet_id": ANOMALY_PLANET}
        unchanged = Index()
        result = self._read(monkeypatch, "research_anomaly", target, Index(), unchanged)
        assert result["verified"] is None
