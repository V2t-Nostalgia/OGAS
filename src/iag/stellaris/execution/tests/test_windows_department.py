"""Four reviewed Windows actions retain exact offers, revalidation and pending receipts."""
from types import SimpleNamespace as S
from unittest.mock import Mock

import pytest

from iag.platform.native_composition import DESKTOP_ROLES, desktop_bindings
from iag.stellaris.execution import windows_department as d
from iag.stellaris.execution.native_capabilities import NativeCapabilityStore
from iag.stellaris.execution.tests.test_native_capabilities import context, validation, manifest


def test_zero_post_requires_observed_save_and_same_frame():
    response = dict(submitted=False, reason="single_player_confirmed", game_date_after=17, world_identity=3)
    frame = dict(game_date=17, world_identity=3)
    check = d._save_interrupted
    assert check(response, lambda: True, lambda: frame)
    assert not check(response, lambda: False, lambda: frame)
    assert not check(dict(response, submitted=True), lambda: True, lambda: frame)
    assert not check(dict(response, reason="actor_changed"), lambda: True, lambda: frame)
    assert not check(response, lambda: True, lambda: dict(frame, world_identity=4))
    assert not check(response, lambda: True, lambda: dict(frame, game_date=18))


@pytest.mark.parametrize("action", ["set_sector_auto_expand", "rename_fleet", "embark_armies"])
def test_family_details_on_quote_and_validated_price(action):
    value = S(native_cost=None, native_cost_source=None, build_id=d.WINDOWS_462,
              native_cost_proof_sha256=None, native_cost_state=None, native_monthly_upkeep=None)
    assert d._has_validated_price(action, value)
    unknown = d._action_price(action, value)
    assert unknown["price"] is None and unknown["price_status"] == "unknown"
    assert unknown["time"] is None and unknown["time_status"] == "unknown"
    if action == "set_sector_auto_expand":
        assert unknown["governance_local_quote"]["unavailable_reason"]
    if action == "rename_fleet":
        assert unknown["identity_quote_reason"]
    value.native_cost = {"energy": 125000}
    value.native_cost_source = "current_engine"
    price = d._action_price(action, value)
    assert price["price"] == {"energy": 1.25} and price["price_status"] == "current_engine"
    assert price["price_source"]["exact_build"] == d.WINDOWS_462
    assert not price.get("identity_quote_reason")
    assert not price.get("governance_local_quote", {}).get("unavailable_reason")


@pytest.mark.parametrize("action", ["remove_system_claim", "cancel_spy_network_operation",
                                    "set_espionage_operation_auto_accept"])
def test_explicit_empty_cost_for_462_no_fee_commands_only(action):
    value = S(native_cost={}, native_cost_source="current_engine", build_id=d.WINDOWS_462,
              native_cost_proof_sha256=None, native_cost_state=None, native_monthly_upkeep=None,
              quote_unavailable_reason=None)
    assert d._has_validated_price(action, value)
    price = d._action_price(action, value)
    assert price["price_status"] == "engine_no_cost" and price["price"] == {}
    assert price["price_source"]["kind"] == "current_engine"
    for paid in ("add_system_claim", "gather_spy_network_information"):
        assert d._action_price(paid, value)["price_status"] != "engine_no_cost"
    value.build_id = d.WINDOWS_460
    assert d._action_price(action, value)["price_status"] != "engine_no_cost"
    value.build_id = d.WINDOWS_462
    value.quote_unavailable_reason = "unavailable"
    assert d._action_price(action, value)["price_status"] != "engine_no_cost"
    value.quote_unavailable_reason = None
    value.native_cost = None
    assert d._action_price(action, value)["price_status"] == "unknown"
    value.native_cost = {"influence": 47500000}
    assert d._action_price(action, value)["price"] == {"influence": 475}


def provider(tmp_path, build_id=d.BUILD):
    c = context().model_copy(update={"build_id": build_id})
    return S(context={"platform": "windows-x64"}, store=NativeCapabilityStore(tmp_path/"store.sqlite", c))


@pytest.mark.parametrize("fixed", [None, {"alloys": 22000000}])
def test_reinforcement_diagnostic_preserves_current_price_and_offer(tmp_path, monkeypatch, fixed):
    from iag.stellaris.execution.product_actions import WINDOWS_462
    p = provider(tmp_path, WINDOWS_462)
    frame = {"world_identity": 20, "instance_id": 30, "country_id": 0, "game_date": 42,
             "paused": True}
    target = {"fleet_template_id": 0}
    saved = S(same_version=True, visible={"game_date": "2206.02.01", "snapshot_id": "a"*64},
              snapshot=S(index=None), query=lambda *a, **kw: {
                  "candidates": [{"parameters": target, "evidence": {}}], "truncated": False})
    original_hook = d.hook
    candidate_hook = d.PRODUCT_ACTIONS["reinforce_selected_fleet"].candidate_source
    monkeypatch.setattr(d, "hook", lambda path: saved.query if path == candidate_hook else original_hook(path))
    trace = {"schema": "ogas.reinforcement_quote_diagnostic.t378.v1",
             "stage": "complete" if fixed is not None else "resource_cost",
             "detail": "current_engine_table" if fixed is not None else "table_result_unavailable",
             "amount_available": fixed is not None}
    reason = None if fixed is not None else "reinforcement_quote:resource_cost:table_result_unavailable"
    monkeypatch.setattr(d, "bindings_for", lambda *a, **kw: ())
    def validate(**kw):
        cap = S(command_name=kw["command_name"], class_name="", context=p.store.context,
                candidate_id=kw["candidate_identity"], bindings=kw["bindings"])
        return validation(cap).model_copy(update={
            "native_cost": fixed, "native_cost_source": "unknown" if fixed is None else "current_engine",
            "native_cost_state": trace, "quote_unavailable_reason": reason})
    p.client = S(inspect_campaign_identity=lambda: {"date": "2206.02.01", "player_country_id": 0},
                 describe_recovered_commands=lambda **kw: S(commands=tuple(d.COMMANDS.values())),
                 validate_constraint_candidate=validate)
    service = S(provider=p, client=p.client, store=p.store, authority=S(actor_country_id=0),
                department_snapshot_source=lambda _: saved, _frame=lambda: frame,
                _record_offer=lambda _a, _c, _f, _t, source: {"parameter_sources": source})
    result = {"instances": [], "rejected": [], "ranking": {"order_by": []},
              "coverage": {"validation_attempts": 0, "validated": 0}}
    actual = d.query(service, frame, {"action_type": "reinforce_selected_fleet"},
                     target, {}, {}, 1, result)
    assert actual["status"] == "native_valid" and not actual["rejected"]
    source = actual["instances"][0]["parameter_sources"]
    assert source["price_native_fixed"] == fixed
    assert source["price"] == (None if fixed is None else {"alloys": 220})
    assert source["price_status"] == ("unknown" if fixed is None else "current_engine")
    assert source["quote_unavailable_reason"] == reason
    assert source["reinforcement_quote_diagnostic"] == trace
    assert "edict_economy_state" not in source


def test_current_build_tools_generate_finite_literal_parameters(tmp_path):
    from iag.stellaris.execution.product_actions import WINDOWS_462
    p = provider(tmp_path, WINDOWS_462)
    tools = {tool.action_type: tool for tool in d.tools(p)}
    area, = [parameter for parameter in tools["auto_research"].parameters if parameter.name == "area"]
    assert area.maximum_length == len("engineering")
    for action in ("add_fleet_template_ship", "remove_fleet_template_ship"):
        assert [p.name for p in tools[action].parameters] == ["fleet_template_id", "design_id", "count", "growth_stage"]
        assert [p.required for p in tools[action].parameters] == [True, True, True, False]

    assert {"auto_research", "cancel_special_project", "leave_archaeological_site",
            "configure_auto_buy", "configure_auto_culling"} <= tools.keys()


def test_edition_build_and_individual_grants(tmp_path):
    p = provider(tmp_path)
    assert {t.action_type for t in d.tools(p)} == {
        action for action in d.COMMANDS if p.store.context.build_id in d.PRODUCT_ACTIONS[action].builds
    }
    assert all(t.verification_state == "build_validation_pending" for t in d.tools(p))
    p.store.context = p.store.context.model_copy(update={"build_id": "sha256:unknown"})
    assert d.tools(p) == ()
    old = desktop_bindings(tmp_path, "s", 0, "pipe", {"start_research", "build_building", "move_fleet"})
    assert not set(d.COMMANDS) & {a for b in old["bindings"] for a in b["action_types"]}
    one = desktop_bindings(tmp_path, "s", 0, "pipe", {"activate_tradition"})["bindings"][0]
    assert one["action_types"] == ["activate_tradition"]
    assert one["risk_classes"] == ["irreversible_state_change"]
    assert all(DESKTOP_ROLES[a] == d.DEPARTMENT_ACTIONS[a].role
               for a in d.COMMANDS if d.BUILD in d.PRODUCT_ACTIONS[a].builds)


@pytest.mark.parametrize("action,direction", [("market_buy_resource", 0), ("market_sell_resource", 1)])
def test_market_keeps_lots_and_explicit_direction(action, direction):
    bindings = {b.field: b for b in d.bindings_for(action, {"resource_key": "minerals", "lots": 2}, 0, None)}
    assert bindings["trade_type"].value == direction
    assert bindings["multiplier"].value == 2
    assert bindings["resource"].text_value == "minerals"
    assert bindings["country"].reference_type == "CCountry"


@pytest.mark.parametrize("native_valid", [False, True])
def test_t279_ship_review_clock_is_requoted_on_a_current_save(tmp_path, native_valid):
    """Archived Apr30 -> Aug11 ship order: stale stops before Native; a fresh
    baseline reaches the engine, retaining either its refusal or exact offer.
    """
    from iag.stellaris.execution.product_actions import WINDOWS_461

    p = provider(tmp_path, build_id=WINDOWS_461)
    target = {"design_id": 41, "quantity": 1, "queue": 3,
              "shipyard_starbase_id": 0, "source_ship": 3}
    frame = {"world_identity": 20, "instance_id": 30, "country_id": 0,
             "game_date": 42, "paused": True, "post_invocations": 0}
    saved = S(same_version=True, visible={"game_date": "2200.04.30", "snapshot_id": "a" * 64},
              snapshot=S(index=None), query=Mock(return_value={"candidates": [
                  {"parameters": target, "evidence": {"source": "saved owned design"}}], "truncated": False}))
    def validate(**kw):
        cap = S(command_name=kw["command_name"], class_name="", context=p.store.context,
                candidate_id=kw["candidate_identity"], bindings=kw["bindings"])
        return validation(cap).model_copy(update={"native_is_valid": native_valid,
                                                  "native_reason": "" if native_valid else "Lacking alloys"})
    client = S(inspect_campaign_identity=lambda: {"date": "2200.08.11", "player_country_id": 0},
               describe_recovered_commands=Mock(return_value=S(commands=tuple(d.COMMANDS.values()))),
               validate_constraint_candidate=Mock(side_effect=validate))
    p.client = client
    service = S(provider=p, client=client, store=p.store, authority=S(actor_country_id=0),
                department_snapshot_source=lambda _: saved, _frame=lambda: frame,
                _record_offer=Mock(side_effect=lambda _a, candidate, *_: {"candidate_id": candidate.candidate_id}))
    def result():
        return {"instances": [], "rejected": [], "ranking": {"order_by": []},
                "coverage": {"validation_attempts": 0, "validated": 0}}
    with pytest.raises(ValueError, match="same-date"):
        d.query(service, frame, {"action_type": "build_ship"}, target, {}, {}, 1, result())
    client.validate_constraint_candidate.assert_not_called()
    saved.visible.update(game_date="2200.08.11", snapshot_id="b" * 64)
    quoted = d.query(service, frame, {"action_type": "build_ship"}, target, {}, {}, 1, result())
    assert quoted["coverage"]["validation_attempts"] == 1
    assert bool(quoted["instances"]) is native_valid
    if not native_valid:
        assert quoted["rejected"][0]["reason"] == "Lacking alloys"
    assert frame["post_invocations"] == 0


def test_quote_requires_native_predicate_and_retains_refusal(tmp_path):
    p = provider(tmp_path)
    frame = {"world_identity": 20, "instance_id": 30, "country_id": 0, "game_date": 42,
             "paused": True, "post_invocations": 0}
    target = {"definition_key": "tr_discovery_adopt"}
    saved = S(same_version=True, visible={"game_date": "2260.01.01", "snapshot_id": "a"*64},
              snapshot=S(index=None), query=Mock(return_value={"candidates": [
                  {"parameters": target, "evidence": {"source": "rules"}}], "truncated": False}))
    p.client = S(inspect_campaign_identity=lambda: {"date": "2260.01.01", "player_country_id": 0},
                 describe_recovered_commands=lambda **kw: S(commands=tuple(d.COMMANDS.values())))
    service = S(provider=p, client=p.client, store=p.store, authority=S(actor_country_id=0),
                department_snapshot_source=lambda country: saved, _frame=lambda: frame)
    service._record_offer = Mock(side_effect=lambda a,c,*args: {"candidate_id": c.candidate_id})
    def validate(**kwargs):
        cap = S(command_name=kwargs["command_name"], class_name="", context=p.store.context,
                candidate_id=kwargs["candidate_identity"], bindings=kwargs["bindings"])
        return validation(cap).model_copy(update={"native_is_valid": False, "native_reason": "Need unity"})
    p.client.validate_constraint_candidate = validate
    result = {"instances": [], "rejected": [], "coverage": {"validation_attempts": 0, "validated": 0},
              "ranking": {"order_by": []}}
    tool = {"action_type": "activate_tradition"}
    refused = d.query(service, frame, tool, target, {}, {}, 1, result)
    assert refused["instances"] == []
    assert refused["rejected"][0]["reason"] == "Need unity"
    assert not service._record_offer.called
    original = p.client.validate_constraint_candidate
    p.client.validate_constraint_candidate = lambda **kw: original(**kw).model_copy(update={
        "native_is_valid": True, "native_reason": ""})
    result = {"instances": [], "rejected": [], "coverage": {"validation_attempts": 0, "validated": 0},
              "ranking": {"order_by": []}}
    quoted = d.query(service, frame, tool, target, {}, {}, 1, result)
    assert quoted["status"] == "native_valid"
    assert len(quoted["instances"]) == 1
    assert next(t for t in d.tools(p) if t.action_type == "activate_tradition").verification_state == "native_valid"
    repeated = {"instances": [], "rejected": [], "coverage": {"validation_attempts": 0, "validated": 0},
                "ranking": {"order_by": []}}
    again = d.query(service, frame, tool, target, {}, {}, 1, repeated)
    assert again["status"] == "native_valid"
    assert quoted["instances"][0]["candidate_id"] == again["instances"][0]["candidate_id"]
    saved.visible["game_date"] = "2259.12.30"
    with pytest.raises(ValueError, match="same-date"):
        d.query(service, frame, tool, target, {}, {}, 1, result)


@pytest.mark.parametrize("fresh_valid", [True, False, "transport_error"])
@pytest.mark.parametrize(("selected_action", "duty"), [
    ("activate_tradition", None), ("build_colony_ship", None), ("propose_diplomatic_action", None),
    ("assign_diplomatic_leader", "improve_relations"), ("assign_diplomatic_leader", "galactic_community"),
])
def test_shared_product_broker_revalidates_and_keeps_post_pending(tmp_path, monkeypatch, fresh_valid, selected_action, duty):
    from iag.applications.native_discovery import query_native_actions
    from iag.stellaris.execution.native_play import NativePlayProvider, NativePlayService
    from iag.stellaris.execution.native_windows import windows_sdk
    from iag.stellaris.execution.broker import ExecutionAuthority
    from iag.stellaris.execution.action_registry import ActionRisk
    from iag.stellaris.execution.native_runtime import NativeDiplomaticAcceptance
    from iag.stellaris.execution.product_actions import WINDOWS_461
    from iag.stellaris.execution.tests.test_player_diplomacy import STATE
    from iag.stellaris.state.state_index import WorldStateIndex

    diplomatic = selected_action in {"propose_diplomatic_action", "assign_diplomatic_leader"}
    build_id = WINDOWS_461 if diplomatic else d.BUILD
    p = provider(tmp_path, build_id)
    frame = {"world_identity": 20, "instance_id": 30, "country_id": 0, "game_date": 42,
             "paused": True, "post_invocations": 0, "authorized": True, "single_player": True}
    target = {
        "activate_tradition": {"definition_key": "tr_discovery_adopt"},
        "build_colony_ship": {"shipyard_starbase_id": 0, "design_id": 9, "queue": 3, "species_id": 0},
        "propose_diplomatic_action": {"proposal": "embassy", "target_country_id": 8},
        "assign_diplomatic_leader": {"duty": duty, "leader_id": 55,
                                    "destination_id": None if duty == "galactic_community" else 8},
    }[selected_action]
    if duty == "galactic_community":
        STATE = STATE.replace('class="envoy"', 'class="official"', 1) + "\ngalactic_community={\nmembers={0}\n}\n"
    saved = S(same_version=True, visible={"game_date": "2260.01.01", "snapshot_id": "a"*64},
              actor=0, snapshot=S(index=WorldStateIndex(STATE) if diplomatic else None), query=lambda *a,**k: {"candidates": [
                  {"parameters": target, "evidence": {}}], "truncated": False})
    client = Mock()
    client.inspect_campaign_identity.return_value = {"date": "2260.01.01", "player_country_id": 0}
    catalog = S(commands=tuple(d.COMMANDS.values()), build_id=build_id,
                sdk_fingerprint=p.store.context.sdk_fingerprint, instance_id=30,
                leader_location={"empire": 4, "assignment_improve_relations": 0, "location_position": 0,
                                 "galactic_community": 9, "assignment_galactic_community": 0})
    client.describe_recovered_commands.return_value = catalog
    sdk = windows_sdk(build_id)
    world = S(context={"game_date": 42}, invalidate_observations=lambda: None)
    session = {**p.store.context.model_dump(mode="json"), "platform": "windows-x64",
               "pid": p.store.context.process_id, "start_ticks": p.store.context.process_start_ticks}
    actual = NativePlayProvider(client, session, sdk, p.store, tmp_path/"native", world=world)
    compiled = manifest().model_copy(update={"build_id": build_id, "tools": ()})
    client.describe_tools.side_effect = lambda **kw: actual.manifest(compiled)
    authority = ExecutionAuthority(application_id=d.PRODUCT_ACTIONS[selected_action].application, execution_authorized=True,
        granted_action_types=(selected_action,), actor_country_id=0,
        allowed_risk_classes=(ActionRisk.IRREVERSIBLE_STATE_CHANGE, ActionRisk.STATE_CHANGE))
    service = NativePlayService(actual, authority, campaign_id="test-product")
    actual._operator = S(status=lambda: frame)
    service.department_snapshot_source = lambda country: saved
    def save_basis(candidate, bound):
        assert bound is saved
        return {"posted_save_game_date": "2260.01.01", "department_effect_basis": {"fixture": True}}
    service.windows_save_basis = save_basis
    native_cost = {"alloys": 20000000, "consumer_goods": 20000000, "food": 20000000}
    cost_fields = {"native_cost": native_cost, "native_cost_source": "current_engine"} if (
        selected_action == "build_colony_ship") else {}
    validations = []
    def validate(**kw):
        cap = S(command_name=kw["command_name"], class_name="", context=p.store.context,
                candidate_id=kw["candidate_identity"], bindings=kw["bindings"])
        validations.append(kw)
        return validation(cap).model_copy(update={
            "native_is_valid": True if len(validations)==1 else fresh_valid is not False,
            "native_reason": "" if len(validations)==1 or fresh_valid is not False else "Need unity",
            "native_diplomatic_acceptance": (NativeDiplomaticAcceptance(total=-1, factors="Opinion: -1")
                if selected_action == "propose_diplomatic_action" else None),
            **cost_fields})
    client.validate_constraint_candidate.side_effect = validate
    sent = []
    def transport(*args, post=False, **kw):
        sent.append(post)
        if post and fresh_valid == "transport_error":
            raise TimeoutError("Post transport reply unavailable")
        candidate = p.store.get(kw["candidate_identity"])
        payload = validation(candidate).model_dump(mode="json")
        payload.update(status="post_invoked" if post else "candidate_approved",
                       post_invoked=post, ownership_transferred=post, **cost_fields)
        return {"response": {"outcome": "pending" if post else "confirmed", "detail": "ok"},
                "payload": payload}
    monkeypatch.setattr(d, "constraint_request", transport)
    quoted = query_native_actions(service, action_type=selected_action, target=target)
    assert quoted["status"] == "native_valid", quoted
    if cost_fields:
        assert quoted["instances"][0]["parameter_sources"]["price_native_fixed"] == native_cost
    if diplomatic:
        assert quoted["instances"][0]["parameter_sources"]["diplomatic_quote"]["eligible"] is True
    if selected_action == "propose_diplomatic_action":
        assert quoted["instances"][0]["parameter_sources"]["diplomatic_quote"]["acceptance"]["total"] == -1
    if duty == "galactic_community":
        assert quoted["instances"][0]["parameters"]["destination_id"] is None
        assert next(b.value for b in validations[0]["bindings"] if b.field == "location_target") == 0xFFFFFFFF
    handle = quoted["instances"][0]["instance_id"]
    result = service.execute_instance(handle)
    assert len(validations) == 2, result.model_dump_json()
    if fresh_valid == "transport_error":
        assert sent == [False, True]
        assert result.status == "provisional_pending_save"
        assert result.outcome_tier == "indeterminate"
        assert result.evidence["backend_evidence"]["execution_receipt"]["department_effect_basis"] == {"fixture": True}
        again = service.execute_instance(handle)
        assert again.model_dump() == result.model_dump()
        assert sent == [False, True] and len(validations) == 2
    elif fresh_valid:
        assert sent == [False, True]
        assert result.status == "provisional_pending_save"
        assert result.outcome_tier == "accepted_unverified"
        if cost_fields:
            price = result.evidence["backend_evidence"]["execution_receipt"]["validated_price"]
            assert price["price_status"] == "current_engine"
            assert price["price_native_fixed"] == native_cost
        repeated = service.execute_recorded_instance(handle)
        assert repeated.model_dump() == result.model_dump()
        assert sent == [False, True]
    else:
        assert sent == []
        assert result.status == "rejected"
        assert result.evidence["backend_evidence"]["native_validation"]["native_reason"] == "Need unity"


def test_saved_definition_filter_runs_before_the_bounded_limit():
    from iag.rules.saved_department_actions import SavedDepartmentCandidates

    class Saved:
        same_version = True
        visible = {"snapshot_id": "scoped-save", "game_date": "2260.01.01"}
        def __getattr__(self, name):
            return lambda *args: iter(())
        def _decision(self):
            for colony in range(32):
                yield {"colony_id": colony, "definition_key": "decision_art_monument"}, {}
            yield {"colony_id": 3, "definition_key": "decision_planet_luxuries_boost"}, {"planet_id": 3}

    saved = Saved()
    unfiltered = SavedDepartmentCandidates.query(saved, "enact_planet_decision", limit=16)
    assert unfiltered["truncated"] and len(unfiltered["candidates"]) == 16
    filtered = SavedDepartmentCandidates.query(saved, "enact_planet_decision", limit=16,
                                               definition_key="decision_planet_luxuries_boost")
    assert filtered["truncated"] is False
    assert filtered["candidates"] == [{"parameters": {
        "colony_id": 3, "definition_key": "decision_planet_luxuries_boost"}, "evidence": {"planet_id": 3}}]
    with pytest.raises(ValueError, match="restricted"):
        SavedDepartmentCandidates.query(saved, "market_buy_resource", definition_key="minerals")


@pytest.mark.parametrize("action", ["market_buy_resource", "market_sell_resource"])
def test_energy_is_a_traded_resource_and_trade_is_the_currency(action):
    from types import SimpleNamespace
    from iag.rules.saved_department_actions import SavedDepartmentCandidates
    saved = SimpleNamespace(rules=SimpleNamespace(market_counter_definitions={
        "energy": {"resource_counter_ordinal": 0, "units_per_lot": 100},
        "trade": {"resource_counter_ordinal": 12, "units_per_lot": 100}}))
    proof = SavedDepartmentCandidates.effect_proof(saved, action, {"resource_key": "energy", "lots": 5})
    assert proof == {"resource_counter_ordinal": 0, "units_per_lot": 100,
                     "market_currency": "trade", "market_resource_key": "energy"}
    assert SavedDepartmentCandidates.effect_proof(saved, action, {"resource_key": "trade", "lots": 5}) == {}


@pytest.mark.parametrize("action", ["market_buy_resource", "market_sell_resource"])
def test_exact_saved_market_target_keeps_the_requested_lot_count(action):
    from iag.rules.saved_department_actions import SavedDepartmentCandidates

    class Saved:
        same_version = True
        visible = {"snapshot_id": "scoped-save", "game_date": "2260.01.01"}
        def __getattr__(self, name):
            return lambda *args: iter(())
        def _market(self, buying, lots):
            yield {"resource_key": "food", "lots": lots}, {"requested_lots": lots}

    result = SavedDepartmentCandidates.query(Saved(), action, target={"resource_key": "food", "lots": 5})
    assert result["candidates"] == [{"parameters": {"resource_key": "food", "lots": 5},
                                     "evidence": {"requested_lots": 5}}]


def test_buildable_bindings_keep_expected_queue_and_complete_producer_selector():
    target = {"shipyard_starbase_id": 0, "design_id": 8, "quantity": 1, "queue": 3, "source_ship": 6}
    values = {b.field: b for b in d.bindings_for("build_ship", target, 0, None)}
    assert values["queue"].reference_type == "CConstructionQueue"
    assert values["queue"].value == 3
    assert values["country"].value == 0
    assert values["buildable"].storage_kind == "buildable_producer"
    assert values["buildable"].reference_type == "CBuildable"
    assert values["buildable"].text_value == "ship.0.3.8.6.shipyard"
    colony = {"shipyard_starbase_id": 0, "design_id": 9, "species_id": 0, "queue": 3, "source_ship": 7}
    assert next(b for b in d.bindings_for("build_colony_ship", colony, 0, None)
                if b.field == "buildable").text_value == "colony_ship.3.9.0.7.none"


def test_automatic_review_uses_pinned_department_targets_and_rejection_facts():
    from iag.platform.automatic_planning import SavedTargets, rejection_facts
    observation = {"snapshot_id": "saved", "game_date": "2260.03.01",
                   "domains": {"economy": {"stockpile": {"trade": 500}}}}
    batch = S(id="batch", observation=observation, rejections={}, trigger_actions=None, offers={}, revalidation_feedback=[])
    saved = S(visible={"snapshot_id": "saved", "game_date": "2260.03.01"},
              query=Mock(return_value={"candidates": [{"parameters": {"resource_key": "food", "lots": 1}}]}))
    view = SavedTargets(batch, frozenset({"market_sell_resource"}), saved)
    rows = view.read("economy_governance__inspect_saved_targets", {"action_type": "market_sell_resource"})
    assert rows["instances"][0]["parameters"] == {"resource_key": "food", "lots": 1}
    assert rows["status"] == "saved_targets"
    assert len(batch.offers) == 1
    assert rejection_facts(observation, "activate_tradition", {"definition_key": "tr_discovery_adopt"}, None) == {
        "economy": observation["domains"]["economy"], "research": {}, "military": {}}
    saved.visible["snapshot_id"] = "other"
    with pytest.raises(ValueError, match="pinned"):
        view.targets("market_sell_resource")


def test_market_prepare_preserves_native_refusal_text():
    from iag.harness.native import NativeHarnessAdapter
    from iag.stellaris.execution.action_registry import builtin_action_registry
    from iag.stellaris.execution.capability_provider import NativeRuleRejected

    target = {"resource_key": "food", "lots": 1}
    service = S(campaign_id="s", authority=S(actor_country_id=0, application_id="economy_governance"),
                broker=S(registry=builtin_action_registry()), inspect_market_trade=lambda **kw: {
                    "status": "rule_not_satisfied", "instances": [], "rejected": [{
                        "target": target, "native_rule_false": True, "reason": "Exact native refusal"}]})
    adapter = NativeHarnessAdapter({("s", "0", "economy_governance"): service},
                                   application_id="economy_governance", domain="economy")
    action = S(action_type="market_sell_resource", arguments=target, target_id="")
    with pytest.raises(NativeRuleRejected, match="Exact native refusal"):
        adapter.prepare_action("s", "0", action)


def test_shared_factory_keeps_semantic_scopes_and_optional_target_types(tmp_path):
    import hashlib
    from iag.stellaris.execution.native_capabilities import NativeCapability
    from iag.stellaris.execution.action_registry import builtin_action_registry
    from iag.stellaris.execution.broker import NativeRuntimeBackend
    from iag.stellaris.execution.native_runtime import NativeRuntimeParameter

    p = provider(tmp_path)
    targets = {
        "upgrade_building": {"colony_id": 0, "zone_id": 229, "building_object_id": 7,
                             "target_building_id": "building_engineering_facility_2", "queue": 70},
        "upgrade_starbase": {"starbase_id": 0, "target_level": "starbase_level_starhold", "queue": 2},
        "build_ship": {"shipyard_starbase_id": 0, "design_id": 8, "quantity": 1, "queue": 3, "source_ship": 6},
        "build_colony_ship": {"shipyard_starbase_id": 0, "design_id": 9, "species_id": 0, "queue": 3},
    }
    registry = builtin_action_registry()
    for action, target in targets.items():
        tool = next(t for t in d.tools(p) if t.action_type == action)
        assert all(NativeRuntimeBackend._parameter_compatible(parameter, registry.get(action))
                   for parameter in tool.parameters)
        candidate = NativeCapability(
            candidate_id=hashlib.sha256(action.encode()).hexdigest(), command_name=d.COMMANDS[action],
            class_name="CAddBuildableToQueueCommand", context=p.store.context, actor_field="country",
            actor_country_id=0, bindings=d.bindings_for(action, target, 0, None), tool=tool, target=target,
            scope=d.scope_for(action))
        p.store.validated(candidate, validation(candidate))
    assert {t.action_type for t in d.tools(p) if t.verification_state == "native_valid"} == set(targets)
    assert len({candidate.scope for _, candidate in p.store.contracts()}) == len(targets)
    wrong = NativeRuntimeParameter(name="queue", type="string", required=True,
                                   maximum_length=160, description="Wrong wire type")
    assert not NativeRuntimeBackend._parameter_compatible(wrong, registry.get("upgrade_starbase"))


def test_windows_identity_catalog_includes_reorder_command_variants(tmp_path):
    from iag.stellaris.execution.native_windows import windows_sdk
    from iag.stellaris.execution.capability_gaps import CapabilityGapLedger
    from iag.stellaris.execution.construction_targets_t378 import PRIORITY_COMMANDS
    sdk = windows_sdk("sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38")
    ledger = CapabilityGapLedger(tmp_path / "variants.sqlite", sdk)
    for command in PRIORITY_COMMANDS.values():
        ledger.observe(command, {"status":"native_valid","action_type":"reorder_construction"},
                       provenance={"source":"current_native_query","sha256":"a"*64})


def test_station_order_rebinds_to_the_game_day_after_waiting_for_submission(monkeypatch):
    from iag.stellaris.execution.live_world_reader import LiveWorldSnapshot
    def saved(date):
        return S(snapshot=Mock(spec=LiveWorldSnapshot), visible={"game_date":date}, same_version=True)
    previous = saved("2212.01.18")
    current = saved("2212.02.01")
    service = S(authority=S(actor_country_id=0), client=Mock(), department_snapshot_source=Mock(
        side_effect=[previous, current, current]))
    service.client.inspect_campaign_identity.return_value = {"date":"2212.02.01"}
    monkeypatch.setattr(d, "_scope_actor_matches", lambda *_: True)
    assert d._saved(service, {}, station_order=True) is current
    service.department_snapshot_source.assert_called_with(0, station_order=True)
    assert d._saved(service, {}, station_order=True) is current
    assert service.department_snapshot_source.call_count == 3
