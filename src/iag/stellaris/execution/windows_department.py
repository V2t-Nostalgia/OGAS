"""Windows department offers over the reviewed generated command transport."""
from __future__ import annotations
from iag.core.tool_timing import cancelled, phase, timed

import hashlib
import uuid

from functools import lru_cache
from .department_actions import (DEPARTMENT_ACTIONS, department_parameters, windows_breadth_bindings,
                                 windows_upgrade_bindings, windows_ship_bindings)
from .native_capabilities import NativeCapability, canonical
from .native_process import write_new
from .native_runtime import NativeProbeBinding, NativeRuntimeTool, NativeRuntimeOutcome
from .native_session import constraint_request
from .native_windows import is_windows_session, windows_constraint_actions as department_actions
from .leader_actions import LEADER_ACTIONS
from iag.stellaris.state.leader_actions import destination

# Edition support and player grants are enforced separately by Platform/Broker.
from .product_actions import PRODUCT_ACTIONS, WINDOWS_460, WINDOWS_462, hook
from .t378_costs import ACTIONS as T378_COST_ACTIONS, quote_data as t378_quote_data
from .station_settlement import quote_schedule
from .fleet_costs_t378_projection import ACTIONS as FLEET_COST_ACTIONS, quote_data as fleet_cost_quote_data
from .construction_actions_t378 import COMMANDS as CONSTRUCTION_COMMANDS, command_for as construction_command_for

COMMANDS = {action: entry.command for action, entry in department_actions().items()}
# CurrentResourceQuote on this build explicitly returns an empty table after
# actor validation for these commands. Their paid counterparts call a price function.
EMPTY_NO_FEE_462 = frozenset({
    "remove_system_claim", "cancel_spy_network_operation", "set_espionage_operation_auto_accept",
})
RECOVERED_NATIVE_PRICES = {
    *EMPTY_NO_FEE_462,
    "upgrade_building", "upgrade_starbase", "build_ship", "build_colony_ship",
    "enact_planet_decision", "build_outpost", "activate_tradition",
}


def _candidate_command(action, parameters):
    if action == "set_monthly_trade":
        from .monthly_trade_t378 import command_for
        return command_for(parameters)
    from .navigation_actions_t378_targets import COMMANDS as navigation_commands, command_for
    if action in navigation_commands:
        return command_for(action, parameters)
    return construction_command_for(action, parameters) if action in CONSTRUCTION_COMMANDS else COMMANDS[action]


def actor_field(action):
    return PRODUCT_ACTIONS[action].actor_field
SCOPE = "windows_department_exact"
BUILD = WINDOWS_460


def scope_for(action):
    # Separate semantic producers sharing CAddBuildableToQueueCommand. Keep
    # existing distinct-command intent scopes and their unresolved ledger keys.
    return SCOPE + ":" + action if PRODUCT_ACTIONS[action].scope_suffix else SCOPE


def supported(provider):
    return is_windows_session(provider.context) and provider.store.context.build_id in {b for d in department_actions().values() for b in d.builds}


@lru_cache(maxsize=512)
def _department_tool(entry, validated):
    action = entry.action_type
    return NativeRuntimeTool(
        action_type=action, action_version=1, application_id=entry.application,
        description=entry.description_en, risk_class=entry.risk_class,
        verification_state="native_valid" if validated else "build_validation_pending",
        parameters=hook(entry.parameters)(action),
        candidate_validation_required=True, verification_scope=scope_for(action),
    )


def tools(provider):
    if not supported(provider):
        return ()
    validated = {candidate.tool.action_type for _, candidate in provider.store.contracts()
                 if candidate.tool.action_type in COMMANDS
                 and candidate.scope == scope_for(candidate.tool.action_type)}
    # Only the schema is immutable. Re-read this provider's validated contracts on every call.
    return tuple(_department_tool(entry, action in validated)
                 for action, entry in department_actions().items() if provider.store.context.build_id in entry.builds)


def bindings_for(action, target, country, index, catalog=None, *, native_game_date=None):
    if action == "build_megastructure_module":
        return hook(PRODUCT_ACTIONS[action].binding_builder)(
            action, target, country, index, catalog=catalog, native_game_date=native_game_date)
    return hook(PRODUCT_ACTIONS[action].binding_builder)(action, target, country, index, catalog=catalog)


def _scope_actor_matches(service, live):
    from .execution_scope import campaign_actor_matches
    return campaign_actor_matches(getattr(service.provider, "context", {}),
        service.authority.actor_country_id, live)


def _saved(service, frame, *, station_order=False, yard=None, market=False, government=False, leader=None):
    source = getattr(service, "department_snapshot_source", None)
    target = {"market": True} if market else {"yard": yard} if yard is not None else {}
    if government:
        target = {"government": True}
    elif leader is not None:
        target = {"leader": leader}
    saved = source(service.authority.actor_country_id, **target) if source else None
    live = service.client.inspect_campaign_identity()
    if saved is None or not saved.same_version or not _scope_actor_matches(service, live):
        raise ValueError("Department observation or actor changed")
    from .live_world_reader import LiveWorldSnapshot
    if station_order and isinstance(saved.snapshot, LiveWorldSnapshot) and (
            isinstance(station_order, dict) or saved.visible["game_date"] != live["date"]):
        # The game may have advanced while this order waited for the submission lock.
        saved = source(service.authority.actor_country_id, station_order=station_order)
        if saved is None or not saved.same_version or not isinstance(saved.snapshot, LiveWorldSnapshot):
            raise ValueError("Station observation changed before dispatch")
    if not isinstance(saved.snapshot, LiveWorldSnapshot) and saved.visible["game_date"] != live["date"]:
        raise ValueError("Department quotation requires a same-date save")
    return saved


def _catalog(service, action):
    from .execution_scope import is_managed_session

    request_id = "department-catalog-" + uuid.uuid4().hex
    if action in {"activate_accord", "unlock_exhibit", "toggle_exhibit"} and is_managed_session(service.provider.context):
        return service.client.describe_recovered_commands(
            request_id=request_id, managed_country=service.authority.actor_country_id)
    return service.client.describe_recovered_commands(request_id=request_id)


@timed("validate")
def _validate(provider, candidate, catalog, frame):
    return provider.client.validate_constraint_candidate(
        request_id="department-validate-" + uuid.uuid4().hex,
        command_name=candidate.command_name, catalog=catalog,
        expected_world=frame["world_identity"], expected_date=frame["game_date"],
        candidate_identity=candidate.candidate_id, bindings=candidate.bindings,
        country_id=candidate.actor_country_id)


def query(service, frame, tool, target, filters, caller_values, limit, result):
    from iag.applications.native_discovery import _matches, _rank, _same_frame, VALIDATION_BUDGET

    provider = service.provider
    action = tool["action_type"]
    saved = _saved(service, frame)
    semantic = PRODUCT_ACTIONS[action].semantic_candidate_filters
    where = {**{key: condition["eq"] for key, condition in filters.items() if "eq" in condition},
             **caller_values}
    catalog = _catalog(service, action)
    terraform = {"native_links": catalog.terraform_links} if action in {"start_terraforming", "cancel_terraforming"} else {}
    with phase("enumerate"):
        rows = hook(PRODUCT_ACTIONS[action].candidate_source)(action, saved,
                       limit=VALIDATION_BUDGET if semantic else 16, target=target,
                       lots=(target or {}).get("lots", 1), **terraform, **({"where": where} if semantic else {}))
    matched = [row for row in rows["candidates"] if _matches(row["parameters"], filters)
               and all(row["parameters"].get(k) == v for k, v in caller_values.items())]
    if COMMANDS[action] not in catalog.commands:
        raise ValueError("Reviewed department command missing from this runtime")
    ordered = matched if semantic and not result["ranking"]["order_by"] else _rank(matched, result["ranking"]["order_by"])
    candidate_tool = next(t for t in tools(provider) if t.action_type == action).model_copy(
            update={"verification_state": "native_valid"})
    verified = []
    menus = {}
    for row in ordered:
        if cancelled.get()():
            raise InterruptedError("Cancelled during candidate validation")
        if result["coverage"]["validation_attempts"] >= VALIDATION_BUDGET:
            break
        parameters = row["parameters"]
        if action == "propose_diplomatic_action" and not target and not filters and not caller_values:
            from .diplomatic_menu import current_menu, supported as has_menu
            from .player_diplomacy_receipts import PROPOSALS
            if has_menu(service):
                other = parameters["target_country_id"]
                if other not in menus:
                    menu, date = current_menu(service, other)
                    menus[other] = {item["action_key"] for item in menu["items"] if item["enabled"]}
                    result["coverage"].setdefault("menus", []).append({"target_country_id": other,
                        "date": date, "can_open": menu["can_open"], "reason": menu["reason_text"]})
                if PROPOSALS[parameters["proposal"]][0] not in menus[other]:
                    continue
        command_name = _candidate_command(action, parameters)
        if command_name not in catalog.commands:
            raise ValueError("Reviewed department command missing from this runtime")
        bindings = bindings_for(action, parameters, service.authority.actor_country_id, saved.snapshot.index, catalog, native_game_date=frame["game_date"])
        from .player_parameter_branches_t378 import identity_tool as _planet_identity_tool
        identity = hashlib.sha256(canonical([
            service.store.context.model_dump(mode="json"), frame["game_date"], action,
            parameters, saved.visible["snapshot_id"], _planet_identity_tool(action, parameters, candidate_tool),
            *([scope_for(action)] if PRODUCT_ACTIONS[action].scope_suffix else []),
        ]).encode()).hexdigest()
        # The generated SDK/Native result supplies the game class identity.
        candidate = NativeCapability(
            candidate_id=identity, context=service.store.context,
            command_name=command_name, class_name="", actor_field=actor_field(action),
            actor_country_id=service.authority.actor_country_id, bindings=bindings,
            tool=candidate_tool, target=parameters, scope=scope_for(action),
            construction_evidence={"save_sha256": saved.visible["snapshot_id"]})
        validation = _validate(provider, candidate, catalog, frame)
        result["coverage"]["validation_attempts"] += 1
        diplomatic = {}
        if action in {"propose_diplomatic_action", "assign_diplomatic_leader"}:
            from .player_diplomacy import quote
            diplomatic = {"diplomatic_quote": quote(action, parameters, validation)}
        elif action in {"change_subject_relationship", "propose_subject_agreement", "negotiate_subject_agreement"}:
            from .subject_relationship import quote
            diplomatic = {"diplomatic_quote": quote(parameters, validation)}
        if validation.native_is_valid is not True:
            if action in ("survey_system", "build_outpost", "build_mining_station", "build_research_station"):
                military = saved.order_domain("military")
                fleet = next((f for f in military["fleets"] if f["fleet_id"] == parameters["fleet_id"]), {})
                diplomatic["observation"] = {
                    "origin": fleet.get("movement", {}).get("current_system_id"),
                    "current_order": fleet.get("has_current_order"),
                    "sensor_contacts": [c for c in military.get("sensor_contacts", ())
                                        if c["system_id"] == parameters["system_id"]],
                }
            result["rejected"].append({"target": parameters, "native_rule_false": validation.native_is_valid is False,
                "reason": validation.native_reason or validation.reason,
                "native_validation": validation.model_dump(mode="json"), **diplomatic})
            continue
        from .job_governance import current_quote_error
        if reason := current_quote_error(action, validation):
            result["rejected"].append({"target": parameters, "native_rule_false": False,
                "reason": reason, "native_validation": validation.model_dump(mode="json")})
            continue
        if action == "set_colony_designation" and validation.native_colony_designation_eligible is not True:
            result["rejected"].append({"target": parameters, "native_rule_false": False,
                "reason": "colony_designation_ui_unavailable",
                "native_validation": validation.model_dump(mode="json")})
            continue
        candidate = candidate.model_copy(update={"class_name": validation.class_name})
        source = {"source": "scoped_department_observation_and_current_native_validation",
                  "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
                  "candidate_evidence": row.get("evidence", {}), "price": None,
                  "quote_unavailable_reason": validation.quote_unavailable_reason,
                  "price_status": "unknown" if (action.startswith("market_") or
                      PRODUCT_ACTIONS[action].desktop_quote_totals_pending or
                      PRODUCT_ACTIONS[action].native_resource_quote) else "not_quoted", **diplomatic}
        if action in {"build_mining_station", "build_research_station"}:
            source.update(_station_price(validation, row.get("evidence", {})))
        if action.startswith("market_"):
            source.update(_market_price(validation))
        if action in LEADER_ACTIONS or _has_validated_price(action, validation):
            source.update(_action_price(action, validation))
        if action == "clear_blocker":
            from .blocker_actions import quote_data
            source.update(quote_data(validation))
        elif action in {"start_special_project", "assign_special_project", "upgrade_fleet", "repair_fleet",
                        "reinforce_selected_fleet", "return_fleet_to_base", "research_anomaly",
                        "excavate_archaeological_site"}:
            source.update(time=None, time_status="unknown", time_unit="days")
        if action == "recruit_army":
            timing = validation.native_timing
            source.update(time=timing.get("days") if timing else None,
                          time_status="current_engine" if timing else "unknown",
                          time_unit="days", native_timing=timing)
        elif action in {"cancel_army_recruitment", "cancel_terraforming"}:
            source.update(refund=None, refund_status="unknown")
        from .player_parameter_branches_t378 import STATIONS as _planet_stations, exact as _planet_exact, quote_data as _planet_price
        if action in _planet_stations and _planet_exact(parameters):
            source.update(_planet_price(validation))
        if action == "set_monthly_trade":
            from .monthly_trade_t378 import quote_data as _monthly_quote
            source.update(_monthly_quote(validation))
        verified.append((candidate, validation, source))
        if len(verified) >= limit:
            break
    # All candidates share one frame. Discard the page before publishing any
    # handle if a concurrent command crossed its validation window.
    if verified:
        _same_frame(service, frame)
    for candidate, validation, source in verified:
        service.store.validated(candidate, validation)
        admitted = service.store.get(candidate.candidate_id)
        result["instances"].append(service._record_offer(action, admitted, frame, tool, source))
        result["coverage"]["validated"] += 1
    result["coverage"].update(enumerated=len(rows["candidates"]), matched=len(matched),
        domain_complete=not rows.get("truncated", False), scope="scoped_observation_exact_native_validation")
    if semantic:
        result["coverage"].update(semantic_where=where,
            checked_colonies=sorted({row["parameters"]["colony_id"] for row in rows["candidates"]
                                     if "colony_id" in row["parameters"]}),
            unexamined_reason="bounded_scan_or_output_limit" if rows.get("truncated") else None)
    if not matched and rows.get("reason"):
        result["reason"] = rows["reason"]
    result["status"] = "native_valid" if result["instances"] else "rule_not_satisfied"
    return result


def _has_validated_price(action, validation):
    entry = PRODUCT_ACTIONS[action]
    if entry.semantic_family in {"navigation_actions_t378", "ideology_actions_t378", "empire_remainder_t378"}:
        return True
    if action in T378_COST_ACTIONS or action in CONSTRUCTION_COMMANDS or action in FLEET_COST_ACTIONS:
        return True
    return entry.native_resource_quote or entry.desktop_price_evidence_pending or (
        action in RECOVERED_NATIVE_PRICES and validation.native_cost is not None
    )


def _action_price(action, validation):
    from .navigation_prices_t378 import ACTIONS as _navigation_price_actions, quote_data as _navigation_price
    if action in _navigation_price_actions:
        return _navigation_price(validation)
    if action in T378_COST_ACTIONS:
        return t378_quote_data(validation)
    if action in CONSTRUCTION_COMMANDS:
        from .construction_actions_t378 import quote_data as construction_quote_data
        price = construction_quote_data(validation, action=action)
        if (validation.native_cost_state or {}).get("schema") == "ogas.construction_quote.t378.v1":
            price["construction_quote"] = validation.native_cost_state
        return price
    amounts = validation.native_cost
    status = "unknown"
    if amounts is not None:
        no_fee = (action in EMPTY_NO_FEE_462 and validation.build_id == WINDOWS_462
                  and validation.native_cost_source == "current_engine" and amounts == {}
                  and not validation.quote_unavailable_reason)
        status = "engine_no_cost" if no_fee or validation.native_cost_source == "engine_no_cost" else "current_engine"
    elif action in LEADER_ACTIONS and LEADER_ACTIONS[action].operation != "hire":
        status = "not_applicable"
    result = {
        "price": {key: amount / 100000 for key, amount in amounts.items()} if amounts is not None else None,
        "price_status": status, "price_native_fixed": amounts, "price_scale": 100000,
        "price_source": {"kind": validation.native_cost_source, "exact_build": validation.build_id,
                         "static_proof_sha256": validation.native_cost_proof_sha256},
    }
    upkeep = validation.native_monthly_upkeep
    if action == "enable_edict" or upkeep is not None:
        result.update(monthly_upkeep={k: v / 100000 for k, v in upkeep.items()} if upkeep is not None else None,
                      monthly_upkeep_native_fixed=upkeep,
                      monthly_upkeep_status="current_engine" if upkeep is not None else "unknown",
                      monthly_upkeep_is_gross=True)
    if action in FLEET_COST_ACTIONS:
        result.update(fleet_cost_quote_data(validation))
    elif (state := validation.native_cost_state) is not None:
        if state.get("schema") == "ogas.special_project_quote.v1":
            result.update(project_progress=state,
                research_work={k: v / 100000 for k, v in state["research_work_native_fixed"].items()},
                research_work_native_fixed=state["research_work_native_fixed"],
                research_work_is_upfront=state["research_work_is_upfront"])
        elif state.get("schema") == "ogas.terraform_quote.v1":
            result.update(terraforming=state,
                configured_base_duration_days=state["configured_base_duration_days"],
                time_status="configured_base_days_not_eta", time_unit="days", refund_status="unknown")
        elif state.get("schema") == "ogas.megastructure_refund.v1":
            from .megastructure_actions_t378 import quote_data
            result.update(quote_data(validation))
        elif state.get("schema") == "ogas.science_next_sale_credit.v1":
            from .science_next_actions_t378 import quote_data
            result.update(quote_data(validation))
        elif state.get("schema") == "ogas.job_workforce_quote.v1":
            result["job_workforce"] = state
        elif state.get("schema") == "ogas.reinforcement_quote_diagnostic.t378.v1":
            result["reinforcement_quote_diagnostic"] = state
        elif state.get("schema") == "ogas.fleet_management_quote.t378.v1":
            result["fleet_management_quote"] = state
        else:
            result["edict_economy_state"] = state
    family = PRODUCT_ACTIONS[action].semantic_family
    if family == "local_governance":
        from .governance_local_t378_actions import quote_data
        result.update(quote_data(validation, action=action))
    elif family == "identity_names":
        from .identity_actions_t378 import quote_data
        result.update(quote_data(validation, action=action))
    elif family == "navigation_actions_t378":
        from .navigation_actions_t378 import quote_data
        result.update(quote_data(validation, action=action))
    elif family in {"army_management", "ideology_actions_t378", "empire_remainder_t378"}:
        result.update(time=None, time_status="unknown", time_unit="days")
    return result


def _station_price(validation, evidence):
    """The primary total is N current engine unit prices; the UI wrapper only checks it."""
    count = evidence.get("target_deposit_count")
    unit = validation.native_cost
    check = validation.native_cost_check
    result = {"price": None, "price_status": "unknown", "price_target_count": count,
              "price_scale": 100000, "price_unit_native_fixed": unit,
              "price_command_check_native_fixed": check, "payment_schedule": None}
    if type(count) is not int or count <= 0 or unit is None or check is None:
        return result
    if any(type(value) is not int or value < 0 for value in [*unit.values(), *check.values()]):
        return result
    total = {key: value * count for key, value in unit.items() if value}
    if total != {key: value for key, value in check.items() if value}:
        return {**result, "price_status": "engine_target_count_mismatch"}
    # The construction fleet is idle when quoted. Only the head order
    # reserves resources now. The engine's command price covers every site.
    one = {key: value / 100000 for key, value in unit.items() if value}
    schedule = {"unit": one, "order_count": count, "queued_count": count - 1,
                "due_now": one, "due_on_start": {
                    key: value * (count - 1) / 100000 for key, value in unit.items() if value and count > 1}}
    return {**result, "price": {key: value / 100000 for key, value in total.items()},
            "price_schedule": schedule,
            "price_status": "current_engine_total", "price_native_fixed": total,
            "price_basis": "current_engine_unit_cost_times_eligible_deposit_targets",
            "payment_schedule": quote_schedule(unit, check, evidence.get("eligible_planets"))}


def _market_price(validation):
    """Current-engine market price: exact whole-order totals from
    CMarket::CalcResourcePriceForAmount, never estimates or fallbacks.

    Buys: expense is the market currency exact total (UI displays its ceil).
    Sells: expense is the resource quantity; currency proceeds are reported
    separately, both the engine exact total and the floor-truncated actual
    credit of a regular country.
    """
    quote = validation.native_market_quote
    result = {"price": None, "price_status": "unknown", "price_scale": 100000,
              "market_quote": quote.model_dump(mode="json") if quote else None}
    if quote is None:
        return result
    scale = quote.scale
    expense_key = quote.currency_key if quote.direction == "buy" else quote.resource_key
    expense_fixed = quote.total_fixed if quote.direction == "buy" else quote.quantity_fixed
    result.update(
        price={expense_key: expense_fixed / scale},
        price_status="current_engine",
        price_native_fixed={expense_key: expense_fixed},
        price_direction=quote.direction,
        price_currency_key=quote.currency_key,
        price_lots=quote.lots,
        price_quantity_per_lot_native_fixed=quote.quantity_fixed // quote.lots,
        price_quantity_total_native_fixed=quote.quantity_fixed,
        price_ui_display=quote.ui_price,
        price_basis="current_engine_calc_resource_price_for_amount_whole_order",
    )
    if quote.direction == "sell":
        result["price_proceeds_exact_native_fixed"] = {quote.currency_key: quote.total_fixed}
        result["price_proceeds"] = {quote.currency_key: quote.total_fixed / scale}
        result["price_proceeds_credit_native_fixed"] = (
            {quote.currency_key: quote.credit_fixed} if quote.credit_fixed is not None else None)
        result["price_proceeds_credit"] = (
            {quote.currency_key: quote.credit_fixed / scale} if quote.credit_fixed is not None else None)
        result["price_proceeds_credit_basis"] = "ordinary_country_without_active_resource_converter"
    return result


def _matched(reply, candidate, frame, posted, *, status=None):
    body = reply.get("payload") or {}
    return (reply["response"].get("outcome") == ("pending" if posted else "confirmed")
        and body.get("status") == (status or ("post_invoked" if posted else "candidate_approved"))
        and body.get("post_invoked") is posted and body.get("ownership_transferred") is posted
        and body.get("native_is_valid") is True and body.get("candidate_identity") == candidate.candidate_id
        and body.get("command_name") == candidate.command_name and body.get("class_name") == candidate.class_name
        and body.get("build_id") == candidate.context.build_id
        and body.get("country_id") == candidate.actor_country_id
        and body.get("world_identity") == frame["world_identity"]
        and body.get("game_date_before") is not None and body["game_date_before"] == body.get("game_date_after"))


def _save_interrupted(payload, wait, current_frame):
    # The 4.6.2 runtime reports the multiplayer gate's label even when the
    # writer closed. Require an observed save and the same in-game day.
    if payload.get("reason") != "single_player_confirmed" or payload.get("submitted") is not False:
        return False
    if wait() is not True:
        return False
    frame = current_frame()
    return frame["world_identity"] == payload["world_identity"] and frame["game_date"] == payload["game_date_after"]


def execute(service, action):
    provider, store = service.provider, service.store
    candidate = store.get(action.candidate.candidate_id)
    if (not supported(provider) or candidate.tool.action_type not in COMMANDS
            or provider.store.context.build_id not in PRODUCT_ACTIONS[action.action_type].builds
            or candidate.scope != scope_for(candidate.tool.action_type)
            or candidate.command_name != _candidate_command(action.action_type, candidate.target)
            or candidate.target != action.target.model_dump(mode="json")):
        raise ValueError("Expected an exact server-issued department candidate")
    prior = store.reserve(action.request_id, candidate, action.authority.actor_country_id, candidate.target)
    if prior is not None:
        return prior
    frame = service._frame()
    try:
        system_station = (action.action_type in {"build_mining_station", "build_research_station"}
                          and candidate.target.get("planet_id") is None)
        yard = candidate.target.get("shipyard_starbase_id") if action.action_type == "build_ship" else None
        from .empire_governance_t378 import SELECT, LAUNCH, EARLY
        from .leader_actions import ROSTER_ACTIONS
        saved = _saved(service, frame, station_order=candidate.target if system_station else False,
                       yard=yard, market=action.action_type == "set_monthly_trade",
                       government=action.action_type in (SELECT, LAUNCH, EARLY),
                       leader=candidate.target if action.action_type in ROSTER_ACTIONS else None)
        catalog = _catalog(service, action.action_type)
        if candidate.bindings != bindings_for(action.action_type, candidate.target, candidate.actor_country_id,
                                               saved.snapshot.index, catalog, native_game_date=frame["game_date"]):
            return store.reject_before_post(action.request_id, candidate, "Department target binding changed")
        basis = service.windows_save_basis(candidate, saved)
        if "department_effect_basis" not in basis:
            return store.reject_before_post(action.request_id, candidate, "Department pre-Post save basis unavailable")
        if system_station and basis["department_effect_basis"]["station_scope"]["game_date"] != basis["posted_save_game_date"]:
            if basis.get("observation_source") != "running_game":
                return store.reject_before_post(action.request_id, candidate, "station_observation_date_changed")
            # A running game can tick between the targeted observation and the Post.
            # Preserve both dates. Only the engine can confirm the target count.
            basis["department_effect_basis"]["station_observed_on"] = saved.visible["game_date"]
        validation = _validate(provider, candidate, catalog, frame)
    except (ValueError, OSError) as error:
        return store.reject_before_post(action.request_id, candidate, str(error))
    if validation.native_is_valid is not True:
        return store.reject_before_post(action.request_id, candidate, validation.native_reason or validation.reason,
            {"native_validation": validation.model_dump(mode="json")})
    if action.action_type in {"build_mining_station", "build_research_station"}:
        effect = basis["department_effect_basis"]
        scope = effect.get("station_scope") or {}
        if effect.get("station_observed_on"):
            price = _station_price(validation, {"target_deposit_count":len(scope["eligible_planets"])})
            if price["price_status"] != "current_engine_total":
                return store.reject_before_post(action.request_id, candidate, price["price_status"])
        effect["station_payment_quote"] = quote_schedule(
            validation.native_cost, validation.native_cost_check, scope.get("eligible_planets"))
    from .job_governance import current_quote_error
    if reason := current_quote_error(action.action_type, validation):
        return store.reject_before_post(action.request_id, candidate, reason,
            {"native_validation": validation.model_dump(mode="json")})
    store.validated(candidate, validation, request_id=action.request_id)
    directory = provider.output / ("department-submit-" + hashlib.sha256(action.request_id.encode()).hexdigest())
    directory.mkdir(exist_ok=False)
    proof = directory / "source-effect-review.json"
    write_new(proof, {
        "kind": "source_effect_review", "command_name": candidate.command_name,
        "build_id": catalog.build_id, "sdk_fingerprint": catalog.sdk_fingerprint, "actor_field": candidate.actor_field,
        "native_evidence": validation.model_dump(mode="json"),
        "parameter_sources": {"save_sha256": saved.visible["snapshot_id"], "target": candidate.target},
        "effect_basis": basis,
        "postcondition_query": PRODUCT_ACTIONS[action.action_type].effect_reader,
        "postcondition_contract": PRODUCT_ACTIONS[action.action_type].postcondition_contract,
    })
    context = dict(provider.context, game_date=frame["game_date"])
    kwargs = dict(catalog=catalog, command_name=candidate.command_name, candidate_identity=candidate.candidate_id,
                  bindings=candidate.bindings, actor_field=candidate.actor_field, proof=proof)
    from .native_capabilities import BEFORE_POST
    # A save can start inside the game between our last check and the
    # handoff. The engine consumes the permit even on a proven zero Post.
    for attempt in range(2):
        # Approval cannot Post. Transport uncertainty before the Post is a closed refusal.
        approval = constraint_request(service.client, context, directory, request_id="approve-" + uuid.uuid4().hex, **kwargs)
        if not _matched(approval, candidate, frame, False):
            return store.reject_before_post(action.request_id, candidate, approval["response"]["detail"],
                                             {"native_approval": approval,
                                              "native_validation": approval.get("payload") or {}})
        try:
            BEFORE_POST.get()()
        except (OSError, RuntimeError) as error:
            return store.reject_before_post(action.request_id, candidate, str(error))
        try:
            reply = constraint_request(service.client, context, directory, post=True,
                                       request_id="post-" + uuid.uuid4().hex, **kwargs)
        except Exception as error:
            return store.finish(action.request_id, candidate, {
                "submitted": False, "uncertainty": str(error), **basis,
            })
        if attempt or not _matched(reply, candidate, frame, False, status="submission_blocked"):
            break
        try:
            if not _save_interrupted(reply["payload"], BEFORE_POST.get(), service._frame):
                break
        except (ValueError, OSError, RuntimeError) as error:
            return store.reject_before_post(action.request_id, candidate, str(error))
        basis["save_interrupted_request_id"] = reply["response"]["request_id"]
    if _matched(reply, candidate, frame, False, status="submission_blocked"):
        return store.reject_before_post(action.request_id, candidate, "Native submission blocked before Post",
                                        {"native_reply": reply, "native_validation": reply["payload"]})
    if reply["response"]["outcome"] in {"rejected", "conflict"} and not (reply.get("payload") or {}).get("post_invoked"):
        return store.reject_before_post(action.request_id, candidate, reply["response"]["detail"],
                                        {"native_reply": reply, "native_validation": reply.get("payload") or {}})
    # The Post reply carries the price sampled by the engine for this command.
    payload = reply.get("payload") or {}
    validation = type(validation).model_validate({**validation.model_dump(), **{
        key: value for key, value in payload.items() if key.startswith("native_cost") or key == "native_market_quote"}})
    price = None
    if action.action_type in {"build_mining_station", "build_research_station"}:
        scope = basis["department_effect_basis"].get("station_scope") or {}
        price = _station_price(validation, {"target_deposit_count": len(scope.get("eligible_planets", ()))})
    elif action.action_type.startswith("market_"):
        price = _market_price(validation)
    elif _has_validated_price(action.action_type, validation):
        price = _action_price(action.action_type, validation)
    submitted = _matched(reply, candidate, frame, True)
    return store.finish(action.request_id, candidate, {
        "submitted": submitted, "correlated_post": submitted,
        **({"validated_price": price} if price is not None else {}),
        "native_reply": reply, **basis,
    })
