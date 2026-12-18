from types import SimpleNamespace

import pytest

from iag.platform import domain_queries as api
from iag.platform.domain_directory import DIRECTORY, directory, tools
from iag.stellaris.state.domain_facts import fields, monthly_orders
from iag.stellaris.execution.windows_department import COMMANDS


def test_shared_directory():
    assert {d["key"] for d in directory()} == set(DIRECTORY)
    assert len(directory()) == len(DIRECTORY)
    for row in directory():
        assert row["zh"] and row["en"]
        assert set(row["actions"]) <= COMMANDS.keys()
        name = "inspect_domain_" + row["key"]
        assert name in {t["name"] for t in tools(row["domain"]) if t["read_only"]}
        assert name not in {t["name"] for t in tools("diplomacy")}


def test_own_monthly_orders():
    data = [('monthly', fields('id=5 amount=10 price=13 trade_data={country=0 resource=food}')),
            ('monthly', fields('id=6 amount=20 price=14 trade_data={country=1 resource=food}'))]
    assert list(monthly_orders([(k, list(d.items())) for k, d in data], 0)) == [
        {"id": "5", "amount": "10", "price": "13", "resource": "food"}]


def service():
    view = dict(country_id=0, snapshot_id="pinned", session_id="same", game_date="2220.10.01",
                game_version="Corona Borealis v4.6.2")
    snapshot = SimpleNamespace(identity=SimpleNamespace(sha256="pinned"))
    return SimpleNamespace(session_id="same", visible_world=lambda _: (view, snapshot), visible=lambda _: view, settings=lambda: {},
                           observations=SimpleNamespace(snapshot=snapshot, world=lambda _: snapshot), _desktop_native=False,
                           bridge=SimpleNamespace(identity=lambda: dict(country_id=0, verified=True)))


def test_player_and_snapshot(monkeypatch):
    subject = service()
    monkeypatch.setattr(api, "records", lambda *_: iter([("feature", 3, {"planet_id": 1}),
                                                        ("feature", 30, {"planet_id": 4})]))
    result = api.desktop(subject, {"key": "planetary_features", "search": "3"})
    assert [row["identity"] for row in result["rows"]] == ["3"]
    assert result["snapshot_id"] == "pinned"
    with pytest.raises(ValueError):
        api.desktop(subject, {"key": "system", "country_id": 7})
    with pytest.raises(ValueError):
        api.query(subject, 1, "system", {})
    subject.observations.snapshot.identity.sha256 = "new"
    with pytest.raises(ValueError):
        api.desktop(subject, {"key": "market"})
    subject.bridge.identity = lambda: None
    with pytest.raises(PermissionError):
        api.desktop(subject)


def test_no_native_grant_or_cross_domain_action():
    subject = service()
    response = api.desktop(subject, {"key": "market", "action": "market_buy_resource"})
    assert response["status"] == "unavailable" and response["rows"] == []
    with pytest.raises(ValueError):
        api.desktop(subject, {"key": "system", "action": "market_buy_resource"})
    with pytest.raises(ValueError):
        api.desktop(subject, {"key": "market", "action": "market_sell_resource", "offset": 5})


def test_scoped_automatic_turn_keeps_read_tools_with_zero_grants(monkeypatch):
    from iag.platform.automatic_planning import PLANNING, SavedTargets
    from iag.platform.service import PlatformTools

    subject = service()
    subject.require_scope = lambda *_: None
    plugin = PlatformTools(subject)
    monkeypatch.setattr(api, "records", lambda *_: iter([("market", 0, {"value": 8})]))
    batch = SimpleNamespace(observation=subject.visible(0), open=lambda: True)
    token = PLANNING.set(SavedTargets(batch=batch, actions=frozenset(), department="economy"))
    try:
        catalog = plugin.contextual_catalog("same", "0")
        assert "inspect_domain_market" in {t["name"] for t in catalog}
        assert all(t["read_only"] and t["domain"] == "economy" for t in catalog)
        args = dict(session_id="same", country_id="0", arguments={})
        assert plugin.invoke(name="inspect_domain_market", **args)["rows"][0]["details"]["value"] == 8
        with pytest.raises(PermissionError):
            plugin.invoke(name="inspect_domain_armies", **args)
    finally:
        PLANNING.reset(token)


def test_base_rules_preserve_variable_sources_without_inventing_modified_values(tmp_path):
    from iag.stellaris.state.domain_facts import base_rules, component_rules

    common = tmp_path / "common"
    for family, data in {
        "species_archetypes": "@quota=8 BIOLOGICAL={ species_trait_points=@quota species_max_traits=6 }",
        "scripted_variables": "@amount=65",
        "component_templates": 'utility_component_template={ key="plate" modifier={ ship_armor_add=@amount } }',
        "defines": "NEmpire={ GOVERNMENT_COOLDOWN_YEARS=25 GOVERNMENT_CIVIC_POINTS_BASE=4 }",
        "static_modifiers": "empire_base={ country_edict_fund_add=15 }",
    }.items():
        folder = common / family
        folder.mkdir(parents=True)
        (folder / "rules.txt").write_text(data, encoding="utf8")
    rules = base_rules(tmp_path)
    assert rules["archetypes"]["BIOLOGICAL"] == {"species_trait_points": 8, "species_max_traits": 6}
    assert rules["government_cooldown_years"] == 25
    assert rules["empire_base_edict_fund"] == 15
    assert dict(dict(component_rules(tmp_path)["plate"])["modifier"])["ship_armor_add"] == "65"


def test_template_command_does_not_imply_editor_access(monkeypatch):
    monkeypatch.setattr(api, "_native", lambda *_: ([{"details": {"eligible": True}}], False))
    response = api.desktop(service(), {"key": "species_modification_info", "action": "create_species_template"})
    details = response["rows"][0]["details"]
    assert details["native_command_valid"] is True and details["eligible"] is None
    assert details["reason"] == "template_editor_availability_unknown"


def test_strategic_map_before_discovery(monkeypatch):
    from iag.platform.observation import ObservationSource, _map_systems

    raw = {342: 'coordinate={ x=301 y=67 }', 385: 'coordinate={ x=312 y=99 }',
           426: 'coordinate={ x=276 y=83 }\nstar_class="sc_black_hole"\nbypasses={ 12 }',
           500: 'coordinate={ x=271 y=86 }\nstar_class="sc_black_hole"\nbypasses={ 13 }'}
    tables = {"galactic_object": raw, "bypasses": {12: 'type="lgate"', 13: 'type="lgate"'}}
    index = SimpleNamespace(optional_numeric_map=tables.get)
    profiles = [dict(system_id=i, map_known=i != 500, discovered_by_owner=i == 342,
                     name_key="key", saved_name={}, star_class="sc_black_hole", planet_ids=[11],
                     galactic_position={"x": 301, "y": 67}, hyperlane_neighbors=[385, 426] if i == 342 else [342])
                for i in raw]
    systems = list(_map_systems(index, profiles))
    systems[0]["survey_status"] = "surveyed"
    assert [row["system_id"] for row in systems] == [342, 385, 426]
    assert "planet_ids" not in systems[2]
    view = dict(domains={"military": {"systems": systems}}, source="save", game_date="2218.06.01", snapshot_id="save")
    obs = SimpleNamespace(visible_snapshot=lambda *a, **kw: (view, SimpleNamespace(index=index)))
    target, = ObservationSource.galaxy_map(obs, 0, adjacent_to=342, direction="SE")["systems"]
    from iag.platform.office_brief import reply
    assert reply("galaxy_map", ObservationSource.galaxy_map(obs, 0, feature="lgate"))["systems"][0]["id"] == 426
    assert target["id"] == 426 and target["map_features"] == ["lgate"] and not target["discovered"]
    assert [r["id"] for r in ObservationSource.galaxy_map(obs, 0, feature="lgate")["systems"]] == [426]
    hidden = ObservationSource.galaxy_map(obs, 0)["systems"][-1]
    assert not hidden["name"] and not hidden["star_class"] and "map_features" not in hidden
    monkeypatch.setattr(api, "records", lambda *_: iter([("system", 426, systems[2])]))
    for word in ("L-Gate", "L 星门", "l_gate"):
        assert api.query(service(), 0, "system", {"search": word})["rows"][0]["identity"] == "426"
