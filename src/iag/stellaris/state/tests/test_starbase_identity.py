from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from iag.platform.observation import ObservationSource
from iag.stellaris.state.expansion_profiles import _owned_starbase_profiles
from iag.stellaris.state.fleet_profiles import (
    direct_bare_scalar,
    extract_fleet_profiles,
    starbase_identity_profiles,
)
from iag.stellaris.state.invasion_profiles import _owned_recruitment_starbases
from iag.stellaris.state.planet_profiles import load_gamestate
from iag.stellaris.state.ship_profiles import extract_ship_profiles
from iag.stellaris.state.state_index import WorldStateIndex


@pytest.fixture
def tables():
    return {
        "starbases": {
            7: 'station=100\nlevel="starbase_level_starport"\nbuild_queue=40'
        },
        "ships": {100: "original_owner=0\nfleet=200\ncoordinate={ origin=10 }"},
        "fleets": {
            100: "ships={ 999 }\nship_class=shipclass_mining_station",
            200: "ships={ 100 }\nship_class=shipclass_starbase",
        },
        "countries": {
            0: "fleets_manager={\nowned_fleets={ { fleet=100 } }\n}",
            3: "fleets_manager={\nowned_fleets={ { fleet=200 } }\n}",
        },
        "systems": {10: "starbases={ 7 }\nplanet=123\nplanet=124"},
        "queues": {40: "owner=3\nlocation={ type=0 id=100 }\ntype=starbase"},
    }


def text_for(tables):
    def numeric(values):
        return "\n".join(
            f" {key}=\n {{\n"
            + "\n".join(f"  {line}" for line in value.splitlines())
            + "\n }"
            for key, value in values.items()
        )

    names = {"countries": "country", "fleets": "fleet", "systems": "galactic_object"}
    parts = ['date="2389.10.16"', "player={ { country=0 } }", "fleet_template={ }"]
    for key in ("countries", "fleets", "ships", "systems"):
        parts.append(f"{names.get(key, key)}=\n{{\n{numeric(tables[key])}\n}}")
    parts.append(
        "starbase_mgr={\nstarbases={\n" + numeric(tables["starbases"]) + "\n}\n}"
    )
    parts.append(
        "construction={\nqueue_mgr={\nqueues={\n"
        + numeric(tables["queues"])
        + "\n}\n}\n}"
    )
    parts.append(
        'planets={\nplanet={\n123={ planet_class="pc_g_star" }\n124={ planet_class="pc_barren" }\n}\n}'
    )
    return "\n".join(parts)


def test_cross_type_collision_and_original_owner_do_not_grant_ownership(tables):
    row = starbase_identity_profiles(**tables)[7]
    assert row["station_ship_id"] == 100
    assert row["station_fleet_id"] == 200
    assert row["owner_country_id"] == 3
    profile = extract_fleet_profiles(text_for(tables), owner=0)
    system = profile["systems"][0]
    assert system["owned_by_owner"] is False
    assert system["owned_starbase_indices"] == []
    assert system["ownership_evidence"] == []


@pytest.mark.parametrize("fleet_class", ["shipclass_mining_station", "shipclass_starbase", None])
def test_fleet_class_does_not_read_enemy_combat_history(tables, fleet_class):
    tables["fleets"][100] = (
        "ships={ 999 }\nfleet_stats={ combat_stats={ enemy={ "
        "fleet=42 ship_class=shipclass_military country=3 } } }\n"
        + (f"ship_class={fleet_class}\n" if fleet_class else "")
    )
    profile = extract_fleet_profiles(text_for(tables), owner=0)
    own = next(row for row in profile["fleets"] if row["fleet_id"] == 100)
    assert own["ship_class"] == fleet_class


@pytest.mark.parametrize("fleet_class", ["shipclass_starbase", "shipclass_military"])
def test_owner_uses_typed_chain_not_fleet_class(tables, fleet_class):
    tables["countries"][0] = tables["countries"].pop(3)
    tables["queues"][40] = "owner=0"
    tables["fleets"][200] = f"ships={{ 100 }}\nship_class={fleet_class}"
    row = starbase_identity_profiles(**tables)[7]
    assert row["owner_country_id"] == 0
    system = extract_fleet_profiles(text_for(tables), owner=0)["systems"][0]
    assert system["owned_by_owner"] is True
    assert system["owned_starbase_indices"] == [7]


@pytest.mark.parametrize(
    "fault",
    [
        "missing_ship",
        "missing_fleet",
        "missing_membership",
        "duplicate_membership",
        "missing_owner",
        "duplicate_owner",
        "queue_conflict",
        "nested_only_fleet",
        "missing_fleet_reference",
        "duplicate_fleet_reference",
    ],
)
def test_incomplete_or_conflicting_identity_is_unknown(tables, fault):
    if fault == "missing_ship":
        tables["ships"].clear()
    elif fault == "missing_fleet":
        del tables["fleets"][200]
    elif fault == "missing_membership":
        tables["fleets"][200] = "ships={ 456 }"
    elif fault == "duplicate_membership":
        tables["fleets"][201] = "ships={ 100 }"
    elif fault == "missing_owner":
        del tables["countries"][3]
    elif fault == "duplicate_owner":
        tables["countries"][4] = tables["countries"][3]
    elif fault == "queue_conflict":
        tables["queues"][40] = "owner=0"
    elif fault == "nested_only_fleet":
        tables["ships"][100] = "source={ fleet=200 }\ncoordinate={ origin=10 }"
    elif fault == "missing_fleet_reference":
        tables["ships"][100] = "original_owner=0\ncoordinate={ origin=10 }"
    else:
        tables["ships"][100] += "\nfleet=200"
    row = starbase_identity_profiles(**tables)[7]
    assert row["owner_country_id"] is None
    assert row["ownership_status"] == "unknown"
    assert row["ownership_evidence"] == []
    system = extract_fleet_profiles(text_for(tables), owner=0)["systems"][0]
    assert system["owned_by_owner"] is None
    assert system["ownership_status"] == "unknown"
    assert system["owned_starbase_indices"] == []


def test_missing_queue_does_not_destroy_complete_typed_ownership(tables):
    tables["queues"].clear()
    assert starbase_identity_profiles(**tables)[7]["owner_country_id"] == 3


@pytest.mark.parametrize(
    "fault", ["different_origin", "missing_origin", "multiple_systems"]
)
def test_asset_ownership_cannot_grant_an_unrelated_system(tables, fault):
    tables["countries"][0] = tables["countries"].pop(3)
    tables["queues"].clear()
    if fault == "different_origin":
        tables["ships"][100] = "fleet=200\ncoordinate={ origin=99 }"
    elif fault == "missing_origin":
        tables["ships"][100] = "fleet=200"
    else:
        tables["systems"][99] = "starbases={ 7 }"
    row = starbase_identity_profiles(**tables)[7]
    assert row["owner_country_id"] == 0
    assert row["system_id"] is None
    for system in extract_fleet_profiles(text_for(tables), owner=0)["systems"]:
        assert system["owned_by_owner"] is None
        assert system["owned_starbase_indices"] == []


def test_multiple_manager_entries_are_independently_resolved(tables):
    tables["starbases"][8] = 'station=101\nlevel="starbase_level_starport"'
    tables["ships"][101] = "fleet=201\ncoordinate={ origin=10 }"
    tables["fleets"][201] = "ships={ 101 }\nship_class=shipclass_military"
    tables["countries"][0] = "fleets_manager={\nowned_fleets={ { fleet=201 } }\n}"
    tables["systems"][10] = "starbases={ 7 8 }"
    rows = starbase_identity_profiles(**tables)
    assert rows[7]["owner_country_id"] == 3
    assert rows[8]["owner_country_id"] == 0
    result = extract_fleet_profiles(text_for(tables), owner=0)["systems"][0]
    assert result["starbase_indices"] == [7, 8]
    assert result["owned_starbase_indices"] == [8]
    assert result["move_destination"] is None  # Existing ambiguous-target guard.


def test_unknown_and_foreign_bases_do_not_enter_recruitment_or_expansion(
    tables, tmp_path
):
    identities = starbase_identity_profiles(**tables)
    assert not _owned_recruitment_starbases(
        owner=0,
        identities=identities,
        starbases=tables["starbases"],
        systems=tables["systems"],
    )
    assert not _owned_starbase_profiles(
        owner=0,
        identities=identities,
        starbases=tables["starbases"],
        systems={},
        queues=tables["queues"],
        known_technologies=set(),
        game_root=tmp_path,
    )


@pytest.mark.parametrize("discovered", [False, True])
@pytest.mark.parametrize("known_owner", [False, True])
def test_actual_observation_filter_does_not_trust_collision(
    tables, tmp_path, discovered, known_owner
):
    if not known_owner:
        del tables["countries"][3]
    if discovered:
        tables["systems"][10] += "\ndiscovery={ 0 }"
    text = text_for(tables)
    index = WorldStateIndex(text)
    observation = ObservationSource(tmp_path)
    observation.snapshot = SimpleNamespace(
        identity=SimpleNamespace(campaign_id="identity-test", sha256="fixture"),
        index=index,
        economy_state=lambda **kwargs: {},
        research_profile=lambda **kwargs: {},
        fleet_profile=lambda **kwargs: extract_fleet_profiles(
            text, owner=0, state_index=index
        ),
    )
    visible = observation.visible(0)["domains"]["military"]["systems"]
    if not discovered:
        assert visible == []
    else:
        assert len(visible) == 1
        assert visible[0]["owned_by_owner"] is (False if known_owner else None)
        for private in (
            "planet_ids",
            "primary_stellar_planet_id",
            "starbase_indices",
            "coordinate_targets",
            "move_destination",
        ):
            assert private not in visible[0]


def test_direct_scalar_ignores_nested_fields_and_quoted_references():
    assert direct_bare_scalar("location={ type=0 }\ntype=ships", "type") == "ships"
    assert direct_bare_scalar('name="fleet=100"\nfleet=200', "fleet") == "200"
    assert direct_bare_scalar("source={ fleet=100 }", "fleet") is None


def test_index_caches_typed_identity_without_mutating_inputs(tables):
    before = deepcopy(tables)
    index = WorldStateIndex(text_for(tables))
    assert index.starbase_identities() is index.starbase_identities()
    assert index.starbase_identities()[7]["owner_country_id"] == 3
    assert tables == before


def test_current_owner_mapping_is_snapshot_local(tables):
    first = WorldStateIndex(text_for(tables))
    assert first.starbase_identities()[7]["owner_country_id"] == 3
    tables["countries"][0] = tables["countries"].pop(3)
    tables["queues"][40] = "owner=0"
    second = WorldStateIndex(text_for(tables))
    assert second.starbase_identities()[7]["owner_country_id"] == 0
    assert first.starbase_identities()[7]["owner_country_id"] == 3


@pytest.mark.parametrize(
    "fault", [None, "wrong_namespace", "duplicate_queue", "foreign_owner"]
)
def test_symbolic_ship_queue_uses_station_ship_not_manager_index(tables, fault):
    tables["countries"][0] = tables["countries"].pop(3)
    tables["starbases"][7] += "\nshipyard_build_queue=41\nmodules={ 0=shipyard }"
    tables["queues"][40] = "owner=0"
    tables["queues"][41] = "owner=0\nlocation={ type=0 id=100 }\ntype=ships\nitems={ }"
    if fault == "wrong_namespace":
        tables["queues"][41] = tables["queues"][41].replace("id=100", "id=7")
    elif fault == "duplicate_queue":
        tables["starbases"][8] = "station=100\nshipyard_build_queue=41"
    elif fault == "foreign_owner":
        tables["countries"][3] = tables["countries"].pop(0)
        tables["countries"][0] = "fleets_manager={ owned_fleets={ } }"
    text = text_for(tables) + "\nship_design={ }"
    result = extract_ship_profiles(
        text, owner=0, research_profile={"known_technologies": []}
    )
    if fault:
        assert result["shipyards"] == []
    else:
        row = result["shipyards"][0]
        assert row["starbase_index"] == 7
        assert row["station_ship_id"] == 100
        assert row["station_fleet_id"] == 200
        assert row["queue_type"] == "ships"


REAL_SAVE = (
    Path(__file__).resolve().parents[5]
    / ".runtime-evidence/starbase-identity-20261113/source.sav"
)


@pytest.mark.skipif(
    not REAL_SAVE.exists(),
    reason="Retained 4.5.2 read-only acceptance save not installed",
)
def test_real_seven_cases_and_complete_sample():
    index = WorldStateIndex(load_gamestate(REAL_SAVE))
    rows = index.starbase_identities()
    expected = {
        156: (2, 16778684, 831, 16777225),
        85: (29, 2284, 16777779, 3),
        365: (139, 3699, 1665, 0),
        76: (224, 2231, 527, 60),
        223: (263, 16780001, 1132, 16777221),
        482: (377, 33556246, 2188, 3),
        640: (377, 33558777, 16780166, 3),
        344: (507, 16778523, 1595, 16777225),
    }
    for key, values in expected.items():
        assert (
            tuple(
                rows[key][field]
                for field in (
                    "system_id",
                    "station_ship_id",
                    "station_fleet_id",
                    "owner_country_id",
                )
            )
            == values
        )
    assert len(rows) == 659
    assert all(row["ownership_status"] == "resolved" for row in rows.values())
    assert sum(row["owner_country_id"] == 0 for row in rows.values()) == 50
    result = extract_fleet_profiles(index.text, owner=0, state_index=index)
    systems = {row["system_id"]: row for row in result["systems"]}
    assert sum(len(row["owned_starbase_indices"]) for row in systems.values()) == 50
    for system_id in (2, 29, 224, 263, 377, 507):
        assert systems[system_id]["owned_by_owner"] is False
        assert systems[system_id]["owned_starbase_indices"] == []
    assert systems[139]["owned_starbase_indices"] == [365]
    assert len(result["shipyards"]) == 2
    shipyards = extract_ship_profiles(index.text, owner=0, state_index=index)[
        "shipyards"
    ]
    assert {
        (row["starbase_index"], row["station_ship_id"], row["build_queue_id"])
        for row in shipyards
    } == {
        (321, 3557, 6688),
        (492, 33558714, 6900),
    }
