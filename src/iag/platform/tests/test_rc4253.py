from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from iag.platform.minister_work import civilian_danger
from iag.platform.office_tasks import review_colonies
from iag.plugin import Caller
from iag.plugin.host import PluginHost
from iag.stellaris.state.diplomacy_profiles import institutions
from iag.stellaris.state.expansion_order_facts import disabled_ships, fleet_unavailable
from iag.stellaris.state.state_index import WorldStateIndex


def test_inbox_reads_during_cabinet_and_board_writes(tmp_path):
    host = PluginHost([Path(__file__).resolve().parents[4] / "plugins"],
                      data_dir=tmp_path, emit=lambda *a: None)
    host.load()
    lead = Caller(12, "supreme_leader", "Earth", "2218.12.01", "s", 5)
    office = replace(lead, role="economy")
    plugins = {p.name: p for p in host.active()}
    for caller in (office, lead):
        post = next(t for t in host.tools(caller) if t.name == "post_notice")
        recipients = post.parameters["properties"]["to"]["enum"]
        assert caller.role not in recipients and "all" in recipients and "diplomacy" in recipients
    board = plugins["llm_bulletin_board"]
    cabinet = plugins["cabinet_orders"]

    def tick(i):
        if i % 2:
            for plugin in (board, cabinet):
                list(plugin.pending_work(office))
        else:
            args = {"to": "economy", "text": str(i)}
            board.post_notice(args, lead)
            cabinet.order({"operation": "issue", **args}, lead)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(tick, range(160)))
    for rows in (board._notices(office), cabinet.read(office)):
        assert [r["id"] for r in rows] == list(range(1, 81))
        assert {r["text"] for r in rows} == set(map(str, range(0, 160, 2)))


def test_network_scoping_and_galactic_vote():
    from iag.stellaris.execution.tests.test_subject_terms import game, CHANGE
    state = game(proposed=CHANGE).replace('0={ name="Owner" }', """0=
{
relations_manager={
relation={ country=8 num_favors=3 }
}
borrowed_diplomatic_weight_array={ { resolution=41 favors={ country=8 num_favors=2 } } }
}
""")
    index = WorldStateIndex(state + """
federation={
4=
{
members={ 0 8 } leader=0 federation_progression={ laws={ a=b } proposed_law_votes={ c=2228.06.28 } }
proposed_law_votes_cooldowns={ token=1 }
}
5={ members={ 8 9 } leader=9 }
}
galactic_community={ members={ 0 8 } proposed={ 42 41 } voting=41 }
resolution={
41={ type=first country=0 }
42={ type=second country=8 freeze_date=2231.01.01 }
}
""")
    current = institutions(index, 0)
    assert current["subject_agreements"][0]["pending"] == {"84": CHANGE}
    assert [r["federation_id"] for r in current["federations"]] == [4]
    federation, = current["federations"]
    assert federation["laws"] == {"a":"b"}
    assert federation["proposed_law_votes"] == {"c":"2228.06.28"}
    assert federation["vote_cooldowns"] == [{"token":"1"}]
    floor, queue = current["resolutions"]
    assert floor["favors"] == [{"country_id":8,"available":3,"borrowed":2}]
    assert floor["voting"] and queue["queued"] and queue["freeze_date"] == "2231.01.01"
    outside = institutions(index, 9)
    assert not outside["subject_agreements"] and not outside["resolutions"]


def test_disabled_and_mixed_fleets():
    index = WorldStateIndex("""ships={
1={ disabled_by_event=yes disabled=yes }
2={ disabled=no }
}
""")
    assert disabled_ships(index, [1, 2]) == {1: "disabled_by_event"}
    assert fleet_unavailable(index, "ships={ 1 }")
    assert not fleet_unavailable(index, "ships={ 1 2 }")
    assert not fleet_unavailable(index, "ships={ 2 }")


def test_civilian_combat_goes_to_three_offices():
    raw = """ship_class=shipclass_science_ship
combat={
in_combat_with={
{
fleet=1672
}
}
coordinate={ origin=37 }
}
evade_hostiles_order={ }
"""
    index = NS(numeric_map=lambda section: {0: "fleets_manager={\nowned_fleets={ { fleet=7 } }\n}"},
               optional_numeric_map=lambda section: {7: raw})
    rows = list(civilian_danger(index, 0))
    assert {r[0] for r in rows} == {"military", "economy", "supreme_leader"}
    assert json.loads(rows[0][3])["hostile_fleet_ids"] == [1672]


def test_partial_colony_read_keeps_other_work():
    store = Mock()
    store.items.return_value = {}
    store.get.return_value = None
    service = NS(session_id="world", observations=NS(timeline=5), store=store)
    router = Mock(buckets={"economy": NS(attractor=0, config=NS(spike_threshold=3))})
    colonies = [{"colony_id": i, "planet_id": 100+i, "build_queue_id": i+4,
                 "construction": {"queue_depth": 0}} for i in (1, 2)]
    colonies.append({"colony_id": 3, "planet_id": 103, "build_queue_id": 7,
                     "construction": {"queue_depth": 1, "queued_item_ids": [10]},
                     "metrics": {"free_housing_raw": -1}})
    review_colonies(service, 0, {"country": {}, "planets": colonies}, router, "2227.06.01",
                    unresolved=[{"type": "CPlanet", "id": 16780207},
                                {"type": "CConstructionQueue", "id": 5},
                                {"type": "CConstructionQueueItem", "id": 10}])
    assert [r[1] for r in router.observe.call_args.args[1]] == ["build/2"]
    assert not router.observe.call_args.kwargs["complete"]


def test_steward_zone_lookup_in_monty():
    from iag.agent.python_tool import python_tool
    from iag.agent.tools import ToolCall
    call = ToolCall("s", "t", "q", "run_python", lambda: False)
    code = """
zones = [{"type": "zone_default", "zone_id": 42}]
zid = next((z["zone_id"] for z in zones if z["type"] == "zone_default"), None)
empty = next((z for z in zones if z["type"] == "missing"), None)
result = [zid, empty, next(z for z in [3])]
"""
    assert python_tool(lambda: []).handler({"code": code}, call)["result"] == [42, None, 3]


def test_colony_filter_runs_before_building_validation(monkeypatch):
    from iag.applications import native_discovery as discovery
    from iag.core.tool_timing import batch

    world = Mock()
    world.construction_positions.return_value = [
        {"colony": cid, "building": "a", "index": i} for i, cid in enumerate([2, 87, 84, 87])]
    client = NS(construction_slot_batch=2, unavailable_construction_slots=lambda country, ids: {1})
    quote = Mock(return_value={"evaluated": 1, "instances": [
        {"parameters": {"colony_id": 87, "building_id": "a", "zone_id": 25}, "instance_id": "offer"}]})
    service = NS(provider=NS(world=world, native_suspended=False), authority=NS(actor_country_id=12),
                 client=client, available_instances=quote)
    monkeypatch.setattr(discovery, "_same_frame", lambda *a: None)

    def query():
        result = {"instances": [], "rejected": [], "coverage": dict(validated=0, validation_attempts=0, gaps=[])}
        return discovery._colony_buildings(service, {}, {"colony_id": {"eq": 87}}, 16, [], result)
    token = batch.set({})
    try:
        assert query()["instances"][0]["instance_id"] == "offer"
        assert query()["coverage"]["enumerated"] == 2
        assert quote.call_count == 1 and quote.call_args.kwargs["indices"] == (3,)
        batch.get().clear()
        query()
        assert quote.call_count == 2
    finally:
        batch.reset(token)


def test_pre_post_refusal_requires_the_same_candidate_and_no_transfer():
    from iag.stellaris.execution.windows_department import _matched
    candidate = NS(candidate_id="id", command_name="diplo_action_propose_command",
                   class_name="CDiploActionProposeCommand", actor_country_id=12, context=NS(build_id="b"))
    body = dict(status="submission_blocked", ownership_transferred=False, post_invoked=False,
                command_name=candidate.command_name, class_name=candidate.class_name,
                native_is_valid=True, candidate_identity="id", country_id=12, build_id="b",
                world_identity="world", game_date_before=10, game_date_after=10)

    def blocked(**updates):
        reply = {"response": {"outcome": "confirmed"}, "payload": {**body, **updates}}
        return _matched(reply, candidate, {"world_identity": "world"}, False, status="submission_blocked")

    assert blocked()
    assert not blocked(country_id=0)
    assert not blocked(candidate_identity="different")
    assert not blocked(game_date_after=11)
    assert not blocked(post_invoked=True)
    assert not blocked(ownership_transferred=True)


def test_monthly_quote_can_resolve_id_zero_but_never_change_price_or_explicit_id(monkeypatch):
    import pytest
    from iag.applications import native_discovery
    from iag.harness.native import NativeHarnessAdapter
    from iag.stellaris.execution.monthly_trade_t378 import MonthlyTradeTargetT378

    args = dict(resource_key="alloys", direction="buy", amount=10, price_limit=200)
    quoted = dict(args, trade_id=0)
    service = Mock()
    service.broker.registry.get.return_value.validate_target.side_effect = MonthlyTradeTargetT378.model_validate
    current = service._offer_action.return_value
    current.action_type = "set_monthly_trade"
    current.target = MonthlyTradeTargetT378(**quoted)
    adapter = NS(service=lambda *a: service)
    action = NS(arguments=args, action_type="set_monthly_trade", model_copy=lambda update: update)
    monkeypatch.setattr(native_discovery, "query_native_actions", lambda *a, **kw: {
        "status": "native_valid", "instances": [{"instance_id": "order", "parameters": quoted}]})
    prepare = NativeHarnessAdapter.prepare_action
    assert prepare(adapter, "s", 0, action)["arguments"] == {"instance_id": "order"}
    for mismatch in ({"price_limit": 50}, {"trade_id": 2}):
        action.arguments = {**args, **mismatch}
        with pytest.raises(ValueError, match="Exact offer differs"):
            prepare(adapter, "s", 0, action)


def test_shipyard_upgrade_queue_separates_waiting_from_progress():
    from iag.stellaris.state.fleet_profiles import describe_queue_position
    for position, slots, progress, status in (
        (1, 1, 0, "no_progress"), (1, 1, 1, "has_progress"),
        (2, 1, 0, "waiting"), (2, 2, 1, "has_progress"),
        (2, None, None, "unknown"),
    ):
        item = {"progress": progress}
        describe_queue_position(item, position, slots)
        assert (item["queue_position"], item["simultaneous"], item["queue_status"]) == (position, slots, status)

def test_civilian_battle_outcome_survives_delivery_and_resolves_once():
    from iag.plugin.event import EventRouter
    from iag.platform.minister_work import observe_civilian_battles
    router = EventRouter(("military", "economy", "supreme_leader"), Mock())
    records = {}
    service = NS(session_id="test", observations=NS(timeline="A"),
                 store=NS(get=lambda book,k,d: records.get((book,k), d),
                          put=lambda book,k,v: records.update({(book,k):v})))
    raw = "ship_class=shipclass_science_ship\nships={ 32 }\nevade_hostiles_order={ }"
    fleets = {7:raw}
    idx = NS(numeric_map=lambda section:{0:"fleets_manager={\nowned_fleets={ { fleet=7 } { fleet=8 } }\n}"},
             optional_numeric_map=lambda section:fleets)
    observe_civilian_battles(service, 0, router, idx, "2229.02.01")
    for role in router.buckets:
        router.resolve(role, "civilian_combat/7")
    fleets.clear()
    for day in ("2229.03.01", "2229.03.02"):
        observe_civilian_battles(service, 0, router, idx, day)
    for bucket in router.buckets.values():
        result, = bucket.bucket
        assert result.event_name == "civilian_missing_after_battle"
        assert json.loads(result.detail)["missing_ship_ids"] == [32]

def test_menu_batch_shares_contacts_only():
    from iag.platform.service import PlatformTools
    from iag.core.tool_timing import batch
    service = Mock()
    service.observations.timeline = "one"
    service._in_diplomacy_dialogue.return_value = False
    tools = PlatformTools(service)
    def menu(country, target):
        tools.invoke(session_id="world", country_id=country, name="etc__inspect_diplomatic_menu",
                     arguments={"target_country_id":target})
    token = batch.set({})
    try:
        for cid in range(1,14):
            menu(0, cid)
        service.read_now.assert_called_once_with(0, {"relations"}, share=True)
        assert service.native_ports.invoke.call_count == 13
        batch.get().clear()
        menu(0, 1)
        menu(12, 1)
        service.observations.timeline = "two"
        menu(12, 1)
        assert service.read_now.call_count == 4
    finally:
        batch.reset(token)


def test_scripted_terraform_is_visible_without_a_cancellation_order():
    from iag.stellaris.execution.terraforming_actions_t378 import _state, bindings, CANCEL
    import pytest
    index = NS(planets=lambda:{81: 'owner=12 planet_class="pc_arid" scripted_terraform_process={ who=12 progress=10.8 total=20 planet_class="pc_volcanic" }'})
    assert _state(index, 0, 81) is None
    state = _state(index, 12, 81)["process"]
    assert state["scripted"] and state["progress"] == "10.8" and state["total"] == "20"
    with pytest.raises(ValueError):
        bindings(CANCEL, {"planet_id":81,"expected_target_class":"pc_volcanic"},12,index)


def test_system_pages_share_records_only_within_the_pinned_empire(monkeypatch):
    from iag.core.tool_timing import batch
    from iag.platform import domain_queries
    source = Mock(side_effect=lambda *args: [("system", args[2]["country_id"], {})])
    monkeypatch.setattr(domain_queries, "records", source)
    first, second, query = object(), object(), NS(key="system")
    token = batch.set({"world":first})
    try:
        for world, owner in ((first, 0), (first, 0), (second, 0), (second, 12)):
            batch.get()["world"] = world
            rows = domain_queries._records(query, world, {"country_id":owner}, None)
            assert rows[0][1] == owner
        assert source.call_count == 3
    finally:
        batch.reset(token)


def test_contact_flags_request_only_the_owned_contact_table():
    from iag.platform.observation import action_domains
    for action in ("pin_first_contact", "track_first_contact"):
        assert action_domains("etc", action) == {"first_contacts"}
    assert action_domains("etc", "establish_spy_network") == {"diplomacy"}


def test_revolt_countdown_uses_rules_and_positive_rate_only(monkeypatch):
    from iag.platform.minister_work import situation_work
    from iag.stellaris.state import domain_facts
    raw = """country=12
type="situation_planetary_revolt"
target={ type=planet id=687 }
progress=95.25
last_month_progress=8.25
approach=approach_revolt_do_nothing"""
    monkeypatch.setattr(domain_facts, "nested", lambda *args:{1:raw,2:raw.replace("country=12","country=1")})
    index = NS(planets=lambda:{687:"colony=24"})
    rules = NS(situation_ends={"situation_planetary_revolt":100}, situation_approaches={})
    rows = list(situation_work(index,12,rules))
    assert {x[0] for x in rows} == {"economy","supreme_leader"}
    assert len(rows)==2
    detail = json.loads(rows[0][-1])
    assert detail["estimated_months_at_last_rate"] == 1
    assert detail["check_eligibility"]["arguments"]["where"] == {"situation_id":1}
    raw = raw.replace("8.25","-1")
    assert "estimated_months_at_last_rate" not in json.loads(next(situation_work(index,12,rules))[-1])


def test_research_reads_cross_day_only_in_same_session():
    from iag.stellaris.execution.native_domain import NativeDomainProvider
    state = dict(country_id=0, instance_id=8, world_identity=1, game_date=300)
    fields = {area:dict(queue_observation="observed", queue=[]) for area in ("society","physics","engineering")}
    fields["engineering"]["queue"] = [{"technology_id":"tech_destroyers"}]
    world = NS(country_id=0, world_identity=1, native_game_date=301, domain_timestamps={"research":{"status":"read"}},
               research_profile=lambda **kw:{"fields":fields})
    for end, valid in ((dict(game_date=302),True),(dict(game_date=302,instance_id=9),False),
                       (dict(game_date=302,world_identity=2),False),(dict(game_date=300),False)):
        provider = NS(_state=Mock(side_effect=[state,{**state,**end}]), live_research_source=lambda *a,**k:NS(snapshot=world))
        actual = NativeDomainProvider.research_frame(provider, 0)
        if valid:
            assert actual["game_date"]==301
            assert actual["research_state"] == [{"area":2,"technology":"tech_destroyers"}]
        else:
            assert "research_state" not in actual


def test_revolt_preview_is_scoped_to_the_bound_managed_empire(monkeypatch):
    from iag.platform.domain_queries import _native
    import pytest
    from iag.stellaris.execution import domain_observer, native_runtime
    from iag.platform import session_policy
    monkeypatch.setattr(session_policy, "native_player", lambda *args: False)
    monkeypatch.setattr(native_runtime, "NativeRuntimeClient", lambda pipe:"client")
    observe = Mock(return_value=([], False))
    monkeypatch.setattr(domain_observer, "observe", observe)
    service = Mock(session_id="world", _session_launch={"pipe":"pipe"})
    controller = service._managed_controller.return_value
    controller.bind.return_value = ({"country_id":12}, None)
    view = {"country_id":12}
    _native(service, view, "set_situation_approach", {"situation_id":3}, 5)
    assert observe.call_args.kwargs["context"] == {"country_id":12}
    assert controller.bind.call_count == 2
    controller.bind.side_effect = [({"country_id":12}, None), ({"country_id":8}, None)]
    with pytest.raises(ValueError, match="managed_claim_changed"):
        _native(service, view, "set_situation_approach", {"situation_id":3}, 5)


def test_exact_research_offer_reads_missing_queue_and_checks_managed_actor():
    from iag.applications.native_discovery import _windows_exact
    target = dict(area="engineering", technology_id="tech_destroyers", expected_current_technology_id=None)
    for country in (0, 12):
        frame = dict(country_id=0, game_date=300, research_state=None if country == 0 else [])
        actor = NS(research_frame=Mock(return_value={"research_state":[{"area":2,"special_project_id":2}]}))
        service = NS(authority=NS(actor_country_id=country), provider=NS(native_domain_provider=actor),
                     _frame=lambda:frame, available_instances=Mock(return_value={"instances":[{"parameters":target}]}))
        result = _windows_exact(service, frame, "start_research", target, {"coverage":{}})
        assert result["reason"] == "current_research_project_changed"
        actor.research_frame.assert_called_once_with(country)
        service.available_instances.assert_not_called()
        actor.research_frame.return_value = {"research_state":[{"area":0,"technology":"tech_hyper_drive_2"}]}
        assert _windows_exact(service, frame, "start_research", target, {"coverage":{}})["status"] == "native_valid"
