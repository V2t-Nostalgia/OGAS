"""Long campaign regressions. Preserve the witness that distinguishes an order from its effect."""
import os
import threading
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace as NS

from iag.platform.agents import PlatformAgents
from iag.platform.observation import ObservationSource
from iag.platform.office_tasks import record_run, review, choice_lock
from iag.platform.receipt_history import eligible_receipts
from iag.platform.tests.test_shared_live_reading import Reader
from iag.plugin.event import EventMessage, EventRouter
from iag.stellaris.execution.event_product import classify_event, choice_department, event_departments
from iag.stellaris.execution.native_runtime import NativeRuntimeError


def point_reader():
    from pathlib import Path
    from iag.stellaris.execution.live_world_reader import LiveWorldReader, SnapshotIdentity
    client = NS(session_identity=lambda **kw: dict(world_identity=8, game_date=9, paused=False),
                inspect_campaign_identity=lambda: dict(galaxy_uuid="game", date="2220.02.03"))
    reader = LiveWorldReader(client)
    reader._catalog = NS(instance_id=3, native_object_query_max_bytes=10000)
    reader._world_key = (8, 0)
    reader._tokens[(8, 3, 0)] = "read"
    base = NS(country_id=0, world_identity=8, world_generation=0, native_game_date=8,
              tables={"country": {0: "old", 12: "old"}}, galaxy_uuid="game",
              index=NS(_roots={}, player_slots=lambda: (0,)), game_version="4.6.2",
              player_country_id=0, ironman=False, domain_timestamps={},
              identity=SnapshotIdentity(path=Path("live"), size=0, modified_ns=1, sha256="old",
                                        campaign_id="game", revision=1))
    return reader, base


def test_building_search_follows_owned_queues_without_reading_jobs_or_deposits(monkeypatch):
    from iag.stellaris.execution.live_world_reader import LiveWorldReader
    reader, base = point_reader()
    base.tables.update(colony={}, planets={}, construction_queues={}, construction_items={99: "old"})
    raw = {("CCountry", 0): "owned_planets={63 76}",
           ("CColony", 63): "carrier={\ntype=planet\nreference=100\n}",
           ("CColony", 76): "carrier={\ntype=planet\nreference=101\n}",
           ("CPlanet", 100): "owner=0\ncolony=63\nbuild_queue=55",
           ("CPlanet", 101): "owner=0\ncolony=76\nbuild_queue=77",
           ("CConstructionQueue", 55): "items={33}",
           ("CConstructionQueue", 77): "items={44}",
           ("CConstructionQueueItem", 33): "paying_country=0",
           ("CConstructionQueueItem", 44): "paying_country=0"}

    def read(self, *, requests, **kw):
        if ("CConstructionQueueItem", 33) in requests:
            raw["CConstructionQueue", 55] = "items={}"
        return {key: raw[key] for key in requests}

    monkeypatch.setattr(LiveWorldReader, "_fetch_objects", read)
    point = reader.building_queues_snapshot(base)
    assert set(point.index.construction_items()) == {44}
    assert set(point.index.construction_queues()) == {55, 77}
    assert base.tables["construction_items"] == {99: "old"}


def test_proposal_witness_reads_only_current_contacts_without_publishing(monkeypatch):
    import pytest
    from iag.stellaris.execution.live_world_reader import LiveWorldReader
    reader, base = point_reader()
    seen = []
    def read(self, *, requests, **kw):
        seen.extend(requests)
        raw = "relations_manager={relation={country=12 communications=yes}}"
        return {key: raw if key[1] == 0 else "fresh" for key in requests}

    monkeypatch.setattr(LiveWorldReader, "_fetch_objects", read)
    point = reader.proposal_snapshot(base, 12)
    assert point.index.numeric_map("country")[12] == "fresh"
    assert base.tables["country"][12] == "old"
    with pytest.raises(ValueError, match="No diplomatic contact"):
        reader.proposal_snapshot(base, 13)
    assert seen == [("CCountry", 0), ("CCountry", 12), ("CCountry", 0)]


def test_managed_read_failure_does_not_cancel_player_or_revive_old_slot(tmp_path):
    reader = Reader()
    source = ObservationSource(tmp_path)
    source.attach_live_reader(reader)
    source.renew_live()
    source.refresh_live(12)
    old = reader.read_world
    roster = {0, 12}
    def read(country=None, **kw):
        if country == 12:
            raise NativeRuntimeError("actor_control_identity_changed")
        world = old(country, **kw)
        world.country_refs = frozenset(roster)
        return world
    reader.read_world = read
    reader.day = 2
    assert source.renew_live().game_date == "2200.01.02"
    assert 12 in source.failed_countries and 12 not in source._live_world
    roster.remove(12)
    roster.add(67108876)
    reader.day = 3
    assert source.renew_live().game_date == "2200.01.03"
    assert source.failed_countries == {12: "absent_from_roster"}
    assert set(source._live_world) == {0}
    reader.read_world = old
    source.renew_live()
    assert not source.failed_countries and source.world(12).country_id == 12


def test_only_current_orders_and_pre_fork_ancestors_can_settle():
    cut = datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()
    def row(timeline, seconds):
        return dict(payload=dict(timeline=timeline), created_at=datetime.fromtimestamp(cut + seconds, timezone.utc).isoformat())
    rows = {"play-a": row(1,-1), "play-b": row(1,1), "play-c": row(3,-10), "play-d": row(4,2)}
    svc = NS(agent_history=NS(receipt_cut=lambda: (4, {1: int(cut*1e9)})), session_id="s",
             store=NS(execution=lambda k: rows.get(k.removeprefix("agent-s-12-"))))
    eligible = eligible_receipts(svc, 12)
    assert [r for r in [*rows, "play-orphan"] if eligible(r)] == ["play-a", "play-d"]
    svc.agent_history.receipt_cut = lambda: (0, {})
    assert not eligible_receipts(svc, 12)("play-orphan")


def test_archived_month_survives_rotation_before_next_tick(tmp_path):
    history = NS(timeline=0, confirm=lambda *a, **kw: 0)
    source = ObservationSource(tmp_path / "archive", history=history)
    save = tmp_path / "saves" / "rotate.sav"
    save.parent.mkdir()
    def write(month):
        with zipfile.ZipFile(save, "w") as z:
            z.writestr("meta", f'date="2200.{month:02d}.01"')
            z.writestr("gamestate", f'date="2200.{month:02d}.01"')
        os.utime(save, (1700000000 + month, 1700000000 + month))
    settings = {"save_directory": str(save.parent)}
    source.attach_live_reader(Reader())
    source.renew_live()
    write(1)
    assert source.update(settings, "s")
    write(2)
    source.capture_writes(settings, "s")
    write(3)
    assert source.update(settings, "s")
    frames = source.receipt_frames
    assert len(frames) == 2
    assert [source.receipt_save((snap, sig))["date"] for _,snap,sig in frames] == ["2200.02.01", "2200.03.01"]
    assert not source.update(settings, "s")


def test_review_handoff_consumes_one_due_review_at_boundary():
    a = object.__new__(PlatformAgents)
    a._work_lock = threading.RLock()
    a._yielding = set()
    a.key = lambda *_: "current"
    a.service = NS(observations=NS(failed_countries={}))
    calls = []
    router = EventRouter(("economy",), lambda role, batch: calls.append(batch) or True)
    a._router = lambda _: router
    a._keep = lambda _: None
    router.buckets["economy"].push(EventMessage(event_id="review/economy", event_name="scheduled_review", game_date="2230.03.01"))
    assert not a._yield_review(0,"economy","other")
    assert a._yield_review(0,"economy","current")
    assert not a._yield_review(0,"economy","current")
    assert len(calls) == 1


def test_event_locks_are_scoped_and_timeout_jobs_count_once():
    agent = NS(_choice_lock=threading.Lock())
    with choice_lock(agent, "branch/0", "3"):
        with choice_lock(agent, "branch/12", "3"), choice_lock(agent, "branch/0", "4"):
            assert len(agent._event_locks) == 3
    script = {}
    for job in ("a","a","b"):
        record_run(script, dict(job_id=job, error="timed_out", orders=[]))
    assert script["timeouts"] == 2 and "split" in review(script)
    record_run(script, {"ok": True})
    assert script["timeouts"] == 0


def test_treasury_uses_existing_story_grant_through_post():
    proof = {"event_key":"deficit.175","category":"narrative"}
    assert classify_event("deficit.175").key == "narrative"
    assert choice_department(proof) == "economy"
    assert event_departments(["narrative"]) == {"diplomacy","economy"}
    assert "economy" not in event_departments(["first_contact"])


def test_station_verification_uses_the_ordering_base_among_foreign_stations():
    from iag.stellaris.execution.department_save_effects import _station_points_match
    scope = dict(actor_country_id=0, system_id=446, eligible_planets=[dict(planet_id=197, deposits=[])],
                 system_ownership=[dict(owner_country_id=0, system_id=446, ownership_status="resolved",
                                        starbase_index=140, station_ship_id=2286)])
    facts = dict(system_owner_country_ids=[0,16777225], actor_starbases=[[140,2286]],
                 planet_deposits={"197":[]})
    assert _station_points_match(scope, facts)
    assert not _station_points_match(scope, {**facts, "actor_starbases":[[140,2287]]})
    assert not _station_points_match(scope, {**facts, "system_owner_country_ids":[16777225]})
    assert not _station_points_match(scope, {**facts, "planet_deposits":{}})


def test_research_queue_already_finished_requires_a_level_increase(monkeypatch):
    from iag.stellaris.execution import save_reconciliation as read
    tech = "tech_dense_jungle"
    profile = dict(fields={"physics": dict(current=None, queue=[])}, known_technologies=[tech],
                   known_technology_levels={tech:1})
    monkeypatch.setattr(read, "extract_research_profile", lambda *a, **k: profile)
    target = dict(area="physics", technology_id=tech)
    save = dict(date="2258.11.01", gamestate="", name="month.sav", sha256="s")
    posted = dict(game_date="2257.09.11", unix=0)
    assert read.research_effect(target, 12, save, posted)["verified"] is None
    assert read.research_effect(target, 12, save, dict(posted, known_level_before=1))["verified"] is None
    assert read.research_effect(target, 12, save, dict(posted, known_level_before=0))["verified"] is True


def test_narrow_refresh_cannot_erase_a_complete_review(tmp_path):
    reader = Reader()
    source = ObservationSource(tmp_path)
    source.attach_live_reader(reader)
    frame = source.renew_live()
    reader.day += 1
    narrow = source.refresh_live(0, only=frozenset({"research"}))
    assert source.world(0) is narrow
    assert source.review_world(0) is frame
    reader.day += 1
    assert source.renew_live() is source.review_world(0)


def test_save_admission_waits_before_submission_and_never_posts():
    from unittest.mock import Mock
    from iag.platform.automatic_turn import AutomaticTurn
    svc = Mock()
    svc._windows_native_session = dict(country_id=0, instance_id=2, world_identity=7, token="bound")
    client = svc.executor.native_client.return_value
    client.pause_control_status.side_effect = [{"save_in_progress": True}, {"save_in_progress": False}]
    turn = AutomaticTurn(svc)
    assert turn.await_write_window() is True
    assert client.pause_control_status.call_count == 2
    client.pause_control_status.side_effect = [{"save_in_progress": False}]
    assert turn.await_write_window() is False
    client.select_player_event_option.assert_not_called()


def test_system_search_index_is_scoped_and_preserves_nested_matches(monkeypatch):
    from iag.platform import domain_queries
    from iag.core.tool_timing import batch
    snapshot = object()
    rows = [("system", 5, {"planet_id": 5}), ("system", 6, {"contacts": [{"fleet_id": 5}]}),
            ("system", 7, {"strength": 5})]
    calls = []
    def source(*args):
        calls.append(args[2]["country_id"])
        return rows
    monkeypatch.setattr(domain_queries, "records", source)
    token = batch.set({"world": snapshot})
    try:
        for owner in (0, 12):
            for i in range(1, 700):
                result = domain_queries._records(NS(key="system"), snapshot, {"country_id": owner}, None, str(i))
                assert list(result) == [r for r in rows if r[1] == i or domain_queries.contains_id(r[2], str(i))]
        assert calls == [0, 12]
    finally:
        batch.reset(token)


def test_proposal_preserves_matched_pending_id_without_equating_dispatch_to_agreement(tmp_path):
    from iag.platform.store import PlatformStore
    from iag.platform.minister_work import track_proposal, proposal_witness, proposal_status
    store = PlatformStore(tmp_path / "proposals.db")
    svc = NS(observations=NS(timeline=2, game_date="2250.01.01"), store=store, session_id="s")
    target = dict(target_country_id=12, proposal="embassy")
    track_proposal(svc, 0, target, "new")
    before = dict(flags=[False, False], pending={}, responses={"2": "decline"})
    after = dict(before, pending={"45": "2252.01.01"})
    evidence = dict(expected=target, save_date="2250.02.01", effect_stage="proposal_sent",
                    observed=dict(before=before, after=after))
    def record(run):
        proposal_witness(svc, 0, NS(request_id=run, evidence={"save_evidence": evidence}))
    record("old")
    assert proposal_status(svc, 0, target)["stage"] == "sent"
    record("new")
    row = proposal_status(svc, 0, target)
    assert row["stage"] == "awaiting_reply" and row["witness"]["ids"] == ["45"]
    evidence.update(effect_stage="relationship_observed", save_date="2250.03.01",
                    observed=dict(before=before, after=dict(before, flags=[True, True])))
    record("new")
    assert proposal_status(svc, 0, target)["stage"] == "established"
    store.db.close()


def test_research_work_carries_choices_only_for_idle_slots():
    from iag.platform.minister_work import research_work
    idle = dict(slot_status="empty", stored_research_points=312, legal_candidate_ids=["tech_a", "tech_b"])
    work = research_work({"physics": idle, "society": {"slot_status": "selected"},
                          "engineering": {"slot_status": "unknown"}})
    assert len(work) == 1
    role, key, action, note = work[0]
    assert (role, key, action) == ("economy", "research/physics", "start_research")
    assert "tech_a, tech_b" in note and "'area':'physics'" in note


def test_lost_planet_invalidates_revolt_even_while_the_situation_remains():
    from iag.stellaris.execution.empire_governance_t378 import _situation
    from iag.stellaris.execution.live_world_reader import _situation_planets
    from iag.stellaris.state.state_index import WorldStateIndex
    raw = 'country=12 type="situation_planetary_revolt" approach="approach_revolt_do_nothing" target={type=planet id=705}'
    assert _situation_planets({1: raw}, 12) == {705}
    assert not _situation_planets({1: raw}, 0)
    for owner in (12, 301989961):
        index = WorldStateIndex("situations={\n situations={\n 1={" + raw + "}\n }\n}\n"
                                "planets={\n planet={\n 705={owner=" + str(owner) + "}\n }\n}\n")
        assert bool(_situation(index, 12, 1)) == (owner == 12)


def test_review_drops_expired_event_handles_and_keeps_current_price():
    import json
    from iag.platform.minister_work import work_detail, reconcile_choices
    router = EventRouter(("economy",), lambda *args: True)
    data = dict(open_event_id=5, event_key="paragon.550", scope={"id": 12}, quotation={
        "choices": [{"arguments": {"instance_id": "expiring"}, "option": {"option_index": 1},
                     "evidence": {"price": {"unity": 10}, "rule_load_fingerprint": "unused"}}],
        "window": {"observed_at": "2250.01.01", "events": [
            {"options": [{"option_index": 1, "label": "Proceed"}]}]}})
    reconcile_choices(router, "game/events", [("economy", "event/5/paragon.550", "choice", json.dumps(data))],
                      "2250.01.01", complete=True)
    current = work_detail(router.buckets["economy"].bucket[0])
    assert all(k in current for k in ("expiring", "unity", "Proceed")) and "unused" not in current
    reconcile_choices(router, "game/events", [], "2250.01.02", complete=True)
    review = router.buckets["economy"].bucket[0]
    assert "expiring" not in review.detail and "paragon.550" in review.detail


def test_revolt_brief_compares_job_effects_and_conditional_upkeep(monkeypatch):
    import json
    from iag.platform.minister_work import situation_work
    from iag.rules.parser import Node
    from iag.rules.saved_department_actions import SavedDepartmentRules
    from iag.stellaris.state import domain_facts

    policy = Node("approach", children=(
        Node("name", value="crackdown"),
        Node("target_modifier", children=(Node("job_soldier_stability_add", value="1.5"),)),
        Node("resources", children=(Node("upkeep", children=(Node("unity", value="30"),)),
                                    Node("upkeep", children=(Node("consumer_goods", value="20"),)))),
        Node("ai_weight", value="10")))
    progress = Node("monthly_progress", children=(Node("inline_script", value="local/revolt"),))
    root = Node("planetary_revolt", children=(policy, progress))
    modifier = Node("modifier", children=(Node("subtract", value="value:defence"),
                    Node("target", children=(Node("planet_garrison_strength", ">", "@threshold"),))))
    rules = SavedDepartmentRules(NS(effective_roots=lambda _: [(None, root)],
                                   inline_nodes=lambda _: ("file", (modifier,)),
                                   variable_declarations=lambda f, k: [(f, Node(k, value="350"))]))
    raw = 'country=12 type="planetary_revolt" target={ type=planet id=687 } progress=82'
    monkeypatch.setattr(domain_facts, "nested", lambda *args: {1: raw})
    data = {"colony": {83: "stability=5\nfree_amenities=-1200\npop_jobs={ 7 8 }"},
            "pop_jobs": {7: "type=soldier workforce=0 max_workforce=100",
                         8: "type=civilian workforce=10 max_workforce=-1"}}
    index = NS(planets=lambda: {687: "colony=83"}, numeric_map=data.get)
    def brief():
        return json.loads(next(situation_work(index, 12, rules))[-1])
    info = brief()
    assert info["approach_rules"]["crackdown"] == ["target_modifier={job_soldier_stability_add=1.5}",
                                                  "resources={upkeep={unity=30} upkeep={consumer_goods=20}}"]
    assert info["colony"]["workforce_raw"] == {"soldier": "0"}
    military = json.loads(next(body for role, _, _, body in situation_work(index, 12, rules) if role == "military"))
    assert military["progress_conditions"][0]["threshold"] == "350"
    assert "inspect_domain_planet_armies" in military["brief"]
    assert info["colony"]["jobs_complete"]
    assert info["no_current_stability_bonus"] == {"crackdown": ["soldier"]}
    data["pop_jobs"][7] = "type=soldier workforce=100 max_workforce=100"
    assert "no_current_stability_bonus" not in brief()
    del data["pop_jobs"][7]
    assert not brief()["colony"]["jobs_complete"]
    assert "no_current_stability_bonus" not in brief()


def test_inspected_live_receipt_closes_the_original_ministry_order_once(tmp_path):
    from iag.platform.store import PlatformStore
    from unittest.mock import Mock

    store = PlatformStore(tmp_path / "ledger.sqlite3")
    agent = object.__new__(PlatformAgents)
    agent.service = NS(store=store)
    agent._settle_choice = Mock()
    action = "cast_galactic_vote"
    req = NS(action_type=action, application_id="etc", arguments={"instance_id": "1"}, plan_id="p", node_id="n")
    result = dict(run_id="play-1", accepted=True, verified=False,
                  evidence=dict(offered_parameters={"resolution_id": 14}, outcome_tier="accepted_unverified"))
    store.record_agent_receipt("s", 0, "diplomacy", req, result, timeline=4)
    proof = dict(raw_state="confirmed_by_live_read", phase="verified", request_id="play-1",
                 native_runtime_result=dict(request_id="play-1", country_id=0, action=action))
    outcome = dict(application_id="etc", run_id="play-1", outcome_tier="effect_verified",
                   evidence=dict(backend_evidence=proof))
    answer = dict(run_id="play-1", effect_verified=True, execution_result=outcome)
    agent.settle_inspected_order("s", 0, 5, answer)
    agent.settle_inspected_order("s", 0, 4, dict(answer, effect_verified=False))
    agent.settle_inspected_order("s", 0, 4, dict(answer, run_id="play-2"))
    assert len(store.agent_orders("s", 0, 4, "diplomacy", pending=True)) == 1
    for _ in range(2):
        agent.settle_inspected_order("s", 0, 4, answer)
    assert not store.agent_orders("s", 0, 4, "diplomacy", pending=True)
    agent._settle_choice.assert_called_once()
    order = store.execution("agent-s-0-play-1")
    assert order["state"] == "confirmed_by_packet" and order["result"]["verified"]
    assert order["result"]["evidence"]["native_result"] == outcome
    store.db.close()


def test_saved_reply_settles_only_matching_verified_work():
    agent = object.__new__(PlatformAgents)
    agent._work_lock = threading.RLock()
    router = EventRouter(("diplomacy",), lambda *_: False)
    agent._router = lambda _: router
    agent._keep = lambda _: None
    log = []
    agent.service = NS(session_id="here", store=NS(event=lambda *args: log.append(args)))
    action = "respond_to_diplomatic_action"
    router.observe("review/game/" + action,
                   [("diplomacy", f"{action}/{i}", "verify_outcome", "") for i in (12, 13)], "2270.01.01")
    proof = {"expected": {"pending_action_id": 12}, "verified": None}
    result = NS(action=action, request_id="reply", evidence={"save_evidence": proof})
    agent.settle_saved_vote_or_reply("here", 0, result)
    proof["verified"] = True
    agent.settle_saved_vote_or_reply("elsewhere", 0, result)
    assert not log
    agent.settle_saved_vote_or_reply("here", 0, result)
    agent.settle_saved_vote_or_reply("here", 0, result)
    assert len(log) == 1 and log[0][-1]["run_id"] == "reply"
    assert [e.event_id for e in router.buckets["diplomacy"].bucket] == [action + "/13"]


def test_fixed_sensor_requires_zero_power_and_a_civilian_station():
    from iag.stellaris.execution.live_world_reader import _fixed_sensor_origin
    raw = "ship_class=shipclass_mining_station\nmilitary_power=0\ncombat={\n coordinate={\n origin=0\n x=1\n y=1\n }\n}"
    assert _fixed_sensor_origin(raw) == 0
    assert _fixed_sensor_origin(raw.replace("power=0", "power=1")) is None
    assert _fixed_sensor_origin(raw.replace("mining_station", "military")) is None


def test_topbar_reads_native_window_without_joining_background_world_refresh():
    from unittest.mock import Mock
    from iag.platform.service import PlatformTools
    service = Mock()
    service._in_diplomacy_dialogue.return_value = False
    service.native_ports.invoke.return_value = {"observed_date": "2274.03.01", "alerts": []}
    tool = PlatformTools(service)
    result = tool.invoke(session_id="s", country_id=12, name="etc__inspect_player_topbar", arguments={})
    assert result == service.native_ports.invoke.return_value
    service.read_now.assert_not_called()
    service.require_scope.assert_called_once_with("s", 12)
    service.native_ports.invoke.assert_called_once_with("s", 12, "etc__inspect_player_topbar", {})


def test_route_reads_each_destination_without_refreshing_all_fleets():
    from unittest.mock import Mock, call
    from iag.platform.service import PlatformTools
    service = Mock()
    service._in_diplomacy_dialogue.return_value = False
    tool = PlatformTools(service)
    name = "fleet_operations__inspect_fleet_navigation"
    targets = [{"fleet_id": 16779469, "destination_system_id": n} for n in (110, 240)]
    for args in targets:
        tool.invoke(session_id="s", country_id=12, name=name, arguments=args)
    service.read_now.assert_not_called()
    assert service.native_ports.invoke.call_args_list == [call("s", 12, name, args) for args in targets]


def test_all_research_orders_use_current_country_technology_state():
    from iag.platform.observation import action_domains
    for name in ("auto_research", "start_research", "stop_research"):
        assert action_domains("economy_governance", name) == {"research"}


def test_private_building_queue_does_not_satisfy_an_economy_read():
    from unittest.mock import Mock
    from iag.core.tool_timing import batch
    from iag.platform.service import PlatformTools

    service = Mock()
    obs = service.observations
    obs.timeline = 8
    tools = PlatformTools(service)
    token = batch.set({})
    try:
        for _ in range(2):
            assert tools.read_for_query("s", 0, {"building_queues"}) is obs.building_queues_snapshot.return_value
        obs.building_queues_snapshot.assert_called_once_with(0)
        service.read_now.assert_not_called()
        assert tools.read_for_query("s", 0, {"economy"}) is obs.world.return_value
        assert tools.read_for_query("s", 0, {"building_queues"}) is obs.world.return_value
        service.read_now.assert_called_once_with(0, {"economy"}, share=True)
        batch.get().clear()
        tools.read_for_query("s", 0, {"building_queues"})
        assert obs.building_queues_snapshot.call_count == 2
    finally:
        batch.reset(token)


def test_routine_reads_its_own_review_but_rechecks_before_an_order():
    from iag.core.tool_timing import batch
    from iag.platform.office_tasks import ROUTINE_TICK
    from iag.platform.service import PlatformTools
    from unittest.mock import Mock
    service = Mock()
    obs = service.observations
    obs.timeline = 5
    obs.review_world.return_value = NS(country_id=12, game_date="2270.10.10", domain_timestamps={
        "military": dict(game_date="2270.10.10", status="partial"),
        "economy": dict(game_date="2270.10.10", status="read"),
        "diplomacy": dict(game_date="2270.10.10", status="read")})
    tool = PlatformTools(service)
    args = ("s", 12, frozenset({"military"}))
    token = batch.set({})
    tick = ROUTINE_TICK.set(("s", 12, 5, "2270.11.01"))
    try:
        for name in ("inspect_domain_situation_log", "inspect_domain_construction_queues", "inspect_domain_fleet_orders"):
            assert tool.read_for_query("s", 12, tool.domains(name, {}), briefing=True) is obs.review_world.return_value
        assert tool.read_for_query(*args, briefing=True) is obs.review_world.return_value
        service.read_now.assert_not_called()
        assert tool.read_for_query(*args) is obs.world.return_value
        service.read_now.assert_called_once_with(12, args[-1], share=True)
    finally:
        ROUTINE_TICK.reset(tick)
        batch.reset(token)


def test_joined_reader_takes_the_published_frame_without_a_second_turn(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from iag.platform.tests.test_shared_live_reading import Reader
    from iag.platform.observation import ObservationSource
    reader = Reader()
    started, joined = threading.Event(), threading.Event()
    source = ObservationSource(tmp_path)
    source.attach_live_reader(reader)
    original = reader.read_world

    def read(*args, **kwargs):
        event = source._inflight[source._reading]
        wait = event.wait

        def notify_waiter():
            joined.set()
            return wait(5)

        event.wait = notify_waiter
        started.set()
        assert joined.wait(5)
        return original(*args, **kwargs)

    reader.read_world = read
    with ThreadPoolExecutor(2) as pool:
        tick = pool.submit(source.refresh_live, 0)
        assert started.wait(5)
        query = pool.submit(source.refresh_live, 0, only=frozenset({"ships"}), share=True)
        assert query.result(6) is tick.result(6)
    assert reader.reads == [0] and not source._pending_reads and not source._inflight


def test_queue_and_repair_reads_skip_foreign_military_sensors():
    from iag.platform.observation import action_domains
    for action in ("repair_fleet", "reinforce_selected_fleet", "return_fleet_to_base"):
        assert action_domains("fleet_operations", action) == {"ships"}
    for action in ("recruit_army", "cancel_army_recruitment"):
        assert action_domains("fleet_operations", action) == {"economy"}


def test_partial_economy_drops_lost_colony_and_retains_unread_owned_queue():
    from iag.plugin import EventRouter
    from iag.platform.minister_work import reconcile_colony_roster
    router = EventRouter(("economy",), lambda *_: False)
    router.observe("game/construction", [("economy", f"build/{i}", "colony_work", "") for i in (66, 70)], "2269.01.01")
    router.observe("game/colonies", [("economy", "crime/70", "crime", "")], "2269.01.01")
    reconcile_colony_roster(router, "owned_planets={ 66 }")
    assert [x.event_id for x in router.buckets["economy"].bucket] == ["build/66"]


def test_control_loss_and_recovery_change_tasks_without_losing_ownership():
    from unittest.mock import Mock
    from iag.platform.office_tasks import review_colonies
    from iag.stellaris.state.extract_game_state import planet_ownership
    from iag.platform.minister_work import reconcile_colony_roster

    service = NS(store=Mock(), session_id="test", observations=NS(timeline=1))
    service.store.items.return_value = {}
    service.store.get.return_value = None
    router = EventRouter(("economy", "military"), lambda *_: False)
    colony = {"colony_id": 66, "planet_id": 714, "construction": {"queue_depth": 0}}
    economy = {"country": {}, "planets": [colony]}

    def read(block):
        colony.update(planet_ownership(block, 12))
        review_colonies(service, 12, economy, router, "2273.11.01", unresolved=[{"type": "CPlanet", "id": 19}])
        return [[e.event_id for e in b.bucket] for b in router.buckets.values()]

    assert read("owner=12 armies={ controller=3 }") == [["build/66"], []]
    assert read("owner=12 controller=0") == [["occupation/66"], ["occupation/66"]]
    assert read("owner=12 controller=12") == [["build/66"], []]
    read("owner=12 controller=285212713")
    reconcile_colony_roster(router, "owned_planets={ }")
    assert all(not b.bucket for b in router.buckets.values())


def test_build_selector_skips_occupied_colony_and_keeps_native_positions(monkeypatch):
    from iag.applications import native_discovery as discovery
    from iag.stellaris.state.construction_queues import occupied_colonies
    from unittest.mock import Mock

    index = NS(optional_numeric_map={"country": {12: "owned_planets={ 66 70 }"},
        "colony": {66: "carrier={ type=planet reference=714 }", 70: "carrier={ type=planet reference=715 }"}}.get,
        planets=lambda: {714: "colony=66 owner=12 controller=0", 715: "colony=70 owner=12 controller=12"})
    occupied = occupied_colonies(index, 12, "2273.11.01")
    assert list(occupied) == [66] and occupied[66]["controller_id"] == 0
    world = Mock()
    world.construction_positions.return_value = [
        {"colony": cid, "building": "a", "index": i} for i, cid in enumerate([66, 70])]
    quote = Mock(return_value={"evaluated": 1, "instances": []})
    service = NS(provider=NS(world=world), authority=NS(actor_country_id=12),
                 construction_queue_source=lambda _: {"occupied": occupied}, client=NS(), available_instances=quote)
    monkeypatch.setattr(discovery, "_same_frame", lambda *a: None)

    def query(test):
        result = {"instances": [], "rejected": [], "coverage": dict(validated=0, validation_attempts=0, gaps=[])}
        return discovery._colony_buildings(service, {}, {"colony_id": test}, 16, [], result)

    assert query({"eq": 66})["reason"] == "colony_occupied"
    world.construction_positions.assert_not_called()
    query({"in": [66, 70]})
    assert quote.call_args.kwargs["indices"] == (1,)


def test_pre_post_selects_a_new_government_or_leader_witness(monkeypatch):
    from unittest.mock import Mock, call
    from iag.stellaris.execution import windows_department
    from iag.stellaris.execution.live_world_reader import LiveWorldSnapshot

    source = Mock(return_value=NS(same_version=True, snapshot=Mock(spec=LiveWorldSnapshot)))
    service = NS(authority=NS(actor_country_id=12), client=Mock(), department_snapshot_source=source)
    monkeypatch.setattr(windows_department, "_scope_actor_matches", lambda *_: True)
    leader = {"leader_id": 67109411, "council_position_id": 872415243}
    windows_department._saved(service, {}, government=True)
    windows_department._saved(service, {}, leader=leader)
    assert source.call_args_list == [call(12, government=True), call(12, leader=leader)]


def test_agenda_and_blocker_do_not_read_military():
    from iag.platform.observation import action_domains, AGENDA_ORDERS
    for action in AGENDA_ORDERS:
        assert action_domains("economy_governance", action) == {"government"}
    assert action_domains("economy_governance", "clear_blocker") == {"economy"}
    assert action_domains("economy_governance", "assign_council_leader") == {"diplomacy"}


def test_monthly_trade_reads_only_the_actor_and_market():
    from iag.platform.observation import action_domains
    assert action_domains("economy_governance", "set_monthly_trade") == {"market"}


def test_construction_filter_keeps_native_indices_and_never_falls_back_to_other_colonies():
    from iag.stellaris.execution.construction_search import colony_positions
    import pytest
    rows = [{"index": i, "colony": i // 25} for i in range(50)]
    assert colony_positions(rows, None) is rows
    assert [x["index"] for x in colony_positions(rows, 1)] == list(range(25, 50))
    assert colony_positions(rows, 2) == []
    with pytest.raises(ValueError):
        colony_positions(rows, False)


def test_incoming_proposal_has_game_deadline_and_leaves_timed_queue_on_expiry():
    from iag.platform.minister_work import event_priority, pending_detail, timed_events
    world = NS(game_date="2267.11.01", native_game_date=63394080)
    proposal = NS(expire_date_raw=63399240, model_dump=lambda: {"pending_action_id": 4})
    item = NS(event_id="respond_to_diplomatic_action/4", source="game/respond_to_diplomatic_action",
              event_name="respond_to_diplomatic_action", detail=pending_detail(proposal, world))
    assert event_priority(item) == (0, "2268.06.06")
    assert timed_events([item]) == [{"id": item.event_id, "expires": "2268.06.06"}]
    item.source = "review/" + item.source
    assert not timed_events([item])


def test_expired_proposal_leaves_decisions_before_next_complete_observation():
    import json
    from iag.platform.minister_work import decision_batch, reconcile_choices

    router = EventRouter(("diplomacy",), lambda *args: True)
    source = "game/respond_to_diplomatic_action"
    role = "diplomacy"
    rows = [(role, f"respond_to_diplomatic_action/{key}", "respond_to_diplomatic_action",
             json.dumps(dict(pending_action_id=key, can_accept=True, expire_date=end)))
            for key, end in [(3307124817920, "2268.09.06"), (55, "2268.09.14")]]
    reconcile_choices(router, source, rows, "2268.08.15", complete=True)
    bucket = router.buckets[role]
    reconcile_choices(router, source, [], "2268.09.14", complete=False)
    items, deadlines = decision_batch(bucket.bucket, "2268.09.14")
    assert [e.event_id for e in items] == [rows[1][1]]
    assert deadlines == [{"id": rows[1][1], "expires": "2268.09.14"}]
    assert len(bucket.bucket) == 2
    reconcile_choices(router, source, rows[1:], "2268.09.14", complete=True)
    items, deadlines = decision_batch(bucket.bucket, "2268.09.14")
    review = next(e for e in items if e.event_id == rows[0][1])
    assert review.event_name == "verify_outcome" and "can_accept" not in review.detail
    assert "3307124817920" in review.detail and len(deadlines) == 1


def test_shipyard_quote_follows_both_bases_and_the_uncatalogued_source_ship():
    from iag.stellaris.execution.live_world_reader import NATIVE_TO_TABLE, _read_owned_shipyards

    rows = {
        "country": {0: "terra_incognita={ systems={ 1 2 3 } }\nfleets_manager={ owned_fleets={ { fleet=5 } { fleet=6 } } }"
                       "\nship_design_collection={ ship_design={ 10 } }"},
        "fleet": {5: "ships={ 7 8 }\ncombat={ coordinate={ origin=1 x=0 y=0 } }",
                  6: "ships={ 9 }\ncombat={ coordinate={ origin=2 x=0 y=0 } }"},
        "ships": {7: "fleet=5", 8: "fleet=5\nship_design_implementation={ design=11 }", 9: "fleet=6"},
        "galactic_object": {1: "starbases={ 30 }", 2: "starbases={ 31 }"},
        "starbase": {30: "station=7\nshipyard_build_queue=40", 31: "station=9\nshipyard_build_queue=41"},
        "construction_queues": {40: "items={ }", 41: "items={ 50 }"},
        "construction_items": {50: "queue=41"},
        "ship_design": {10: "name=one", 11: "name=two"},
    }
    tables = {"galactic_object": {3: "starbases={ 32 }"}, "country": {}, "ships": {12: "fleet=6"}}
    linked = []

    def fetch(keys, **kw):
        for kind, ref in keys:
            name = NATIVE_TO_TABLE[kind]
            tables[name][ref] = rows[name][ref]
        if kw:
            linked.extend([kw["queue_id"], *kw["related"]])

    _read_owned_shipyards(tables, 0, fetch)
    assert tables == rows
    assert linked == [40, 41]


def test_shipyard_retains_only_still_linked_items_at_completion():
    from iag.stellaris.execution.live_world_reader import _linked_queue_rows
    import pytest
    parent = ("CConstructionQueue", 3)
    item = ("CConstructionQueueItem", 27)
    done = ("CConstructionQueueItem", 19)
    live = {parent: "items={ 27 }", item: "queue=3"}
    assert _linked_queue_rows({**live, done: "queue=3"}, 3) == live
    assert _linked_queue_rows(live, 3) == live
    with pytest.raises(ValueError, match="27"):
        _linked_queue_rows({parent: "items={ 27 }"}, 3)


def test_cabinet_and_ministry_prompts_match_their_actual_command_tools(monkeypatch):
    from iag.platform import agents
    monkeypatch.setattr(agents, "web_tools", lambda cfg: [])
    agent = PlatformAgents.__new__(PlatformAgents)
    agent.service = NS(empires=lambda: [{"country_id": 0, "name": "Earth"}], settings=lambda: {},
                       web_search_config={}, bridge=NS(is_player=lambda c: True))
    agent.handbook = lambda: {}
    agent._role_config = lambda c, r: NS(system_prompt="")
    agent._caller = lambda c, r: None
    agent.plugins = NS(prompts=lambda c: [])
    leader = agent._prompt(0, "supreme_leader")
    assert "cabinet_order" in leader and "do_action" not in leader
    assert "do_action" in agent._prompt(0, "economy")
