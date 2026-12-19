"""Application orchestration over unchanged Native contracts and enumerators.

No cursor crosses the model boundary. Exact targets use existing binding/witness
APIs; unsupported index-only construction is reported, never guessed.
"""
from __future__ import annotations
from iag.core.tool_timing import acquire, batch, cancelled, phase

import uuid
from contextlib import contextmanager, nullcontext
from functools import cmp_to_key

from iag.stellaris.execution.capability_provider import NativeRuleRejected
from iag.stellaris.execution.native_candidates import NativeCandidateService
from iag.stellaris.execution.native_capabilities import canonical
from iag.stellaris.execution.native_instances import current_variant_targets
from iag.stellaris.execution.native_process import write_new
from iag.stellaris.execution.native_runtime import NativeRuntimeParameter

from .native_selectors import current_selector_map, fleet_selector

# Per invocation, independent of the model's output limit. Not caller tunable.
ENUMERATION_BUDGET = 256
VALIDATION_BUDGET = 64
BATCH_SIZE = 16
SCHEMA = 'native_action_query.v1'


@contextmanager
def _window(service, *, allow_pause=True):
    provider = service.provider
    owns = provider._operator is None
    op = provider._operator or provider.operator_factory(service.client, provider.context,
        provider.sdk, provider.output / ('action-query-' + uuid.uuid4().hex))
    try:
        with provider.using_operator(op) if owns else nullcontext(provider):
            with phase("window_open"):
                frame = service._frame()
            provider.world.invalidate_observations()
            provider.world.context['game_date'] = frame['game_date']
            yield op, frame
    finally:
        if owns:
            with phase("window_close"):
                op.close()


class ConcurrentPost(ValueError):
    """A different command changed the query window in the same session."""


def _same_frame(service, frame, *, same_date=False, navigation=False):
    after = service._frame()
    keys = ('world_identity', 'instance_id', 'country_id', 'world_generation')
    if navigation:
        keys += ("paused",)
    if any(after.get(k) != frame.get(k) for k in keys):
        raise ValueError('Action query crossed a session boundary; discard results')
    # A player pause can surround an advance. Only an owned pause freezes
    # the query. Live offers are revalidated again before submission.
    if frame.get("game_date") != after.get("game_date"):
        frozen = frame.get("paused") and after.get("paused") and (
            frame.get("pause_owned") or after.get("pause_owned") or not frame.get("world_generation"))
        if same_date or frozen or int(after["game_date"]) < int(frame["game_date"]):
            raise ValueError("Action query crossed a date boundary; discard results")
    if after.get('post_invocations') != frame.get('post_invocations'):
        raise ConcurrentPost('Another command crossed the action query frame boundary')


def query_fleet_navigation(service, *, destination_system_id, fleet_id=None, fleet_ids=None):
    """Fleet-specific strategic route evidence from the current session."""
    with acquire(service._lock, "service_wait"):
        authorized = {t['action_type'] for t in service.capabilities()}
        if not {'move_fleet','native_queue_fleet_order_command'} & authorized:
            raise ValueError('Fleet navigation outside Application assignment/risk/authority')
        if (fleet_id is None) == (fleet_ids is None):
            raise ValueError('Supply either fleet_id or fleet_ids, not both')
        selected = [fleet_id] if fleet_ids is None else fleet_ids
        if (not isinstance(selected,list) or not 1 <= len(selected) <= 8
                or any(type(v) is not int or not 0 <= v < 0xFFFFFFFF for v in [*selected,destination_system_id])
                or len(set(selected)) != len(selected)):
            raise ValueError('Fleet navigation requires current full-generation object references')
        with _window(service) as (_, frame):
            provider = service.provider
            if provider.native_domain_provider is None:
                return {'status': 'capability_gap', 'reason': 'native_navigation_provider_unavailable'}
            catalog = provider.native_domain_provider._candidate_catalog()
            if catalog.native_navigation_query_version != 1:
                gap = {'status': 'capability_gap', 'reason': 'qualified_native_navigation_query_unavailable'}
                if "move_fleet" in authorized:
                    gap["movement_checks"] = [
                        {"tool": "fleet_operations__inspect_native_instances", "arguments": {
                            "action_type": "move_fleet", "target": {
                                "fleet_id": ref, "destination_system_id": destination_system_id}}}
                        for ref in selected]
                    gap["scope"] = "Check the exact move for each fleet. Travel time and route are unavailable."
                return gap
            directory = provider.output / ('navigation-query-' + uuid.uuid4().hex)
            directory.mkdir(exist_ok=False)
            observations = []
            for selected_id in selected:
                result = service.client.inspect_native_navigation(
                    request_id='navigation-' + uuid.uuid4().hex,
                    country_id=service.authority.actor_country_id, catalog=catalog,
                    expected_world=frame['world_identity'], expected_date=frame['game_date'],
                    token=provider.context['token'], fleet_id=selected_id,
                    destination_system_id=destination_system_id)
                if result.reference != selected_id or result.destination_system_id != destination_system_id:
                    raise ValueError('Native navigation result belongs to another fleet or destination')
                write_new(directory/f'native-result-{selected_id}.json', result.model_dump(mode='json', by_alias=True))
                _same_frame(service, frame, navigation=True)
                observations.append({**result.decision_summary(), 'movement_options': result.planning_options(
                    authorized, active_adapter_qualified=getattr(catalog, 'native_fleet_order_target_version', 0) == 1)})
            if fleet_ids is None:
                return {'status': 'native_observation', **observations[0]}
            complete = all(row['route_found'] and row['route_access'] is True
                           and row['estimated_travel_days'] is not None for row in observations)
            estimates = [row['estimated_travel_days'] for row in observations] if complete else []
            return {'status':'native_observation','destination_system_id':destination_system_id,
                'fleets':observations,'coverage':{'requested':len(selected),'observed':len(observations),
                    'same_frozen_state':frame.get('paused') is True},
                'coordination':{'all_automatic_routes_accessible':complete,
                    'latest_estimated_arrival_days':max(estimates) if estimates else None,
                    'estimated_arrival_spread_days':max(estimates)-min(estimates) if estimates else None,
                    'ordinary_departure_delay_days': {
                        str(row['fleet_id']): max(0, int(max(estimates) - row['estimated_travel_days']))
                        for row in observations} if estimates else None,
                    'departure_delay_use': 'Optional whole-day rendezvous estimate; use PlanTask.due only if strategically chosen. '
                        'Execution revalidates current conditions. depends_on waits for verified completion, not dispatch.',
                    'time_basis':'native estimated game days from the same observation',
                    'arrival_guaranteed':False,'combat_risk':'unknown','active_orders_included':False},
                'execution_authorized':False}


def _parameters(tool):
    return {p.name: p for p in (NativeRuntimeParameter.model_validate(p) for p in tool['parameters'])}


def _query(parameters, target, filters, order_by, limit, caller_values):
    if type(limit) is not int or not 1 <= limit <= 16:
        raise ValueError('limit must be an integer from 1 to 16')
    if target is not None:
        if filters or order_by or caller_values:
            raise ValueError('Exact target cannot be combined with discovery constraints')
        required = {name for name, parameter in parameters.items() if parameter.required}
        if not isinstance(target, dict) or not required <= set(target) <= set(parameters):
            raise ValueError('Provide the complete semantic target from the authorized capability schema')
        for name, value in target.items():
            parameter = parameters[name]
            if value is not None or parameter.required:
                parameter.encode(value)
        return
    if not isinstance(filters, dict) or not isinstance(caller_values, dict) or not isinstance(order_by, list):
        raise ValueError('filters/caller_values must be objects and order_by must be an array')  # noqa: TRY004 - tool feedback contract
    if len(order_by) > 4:
        raise ValueError('At most four ordering fields are supported')
    for name, condition in filters.items():
        if name not in parameters or not isinstance(condition, dict) or not condition:
            raise ValueError('Filter needs a current semantic parameter and operators')
        for operator, value in condition.items():
            if operator not in {'eq', 'in', 'gte', 'lte'}:
                raise ValueError('Supported filters: eq, in, gte, lte')
            if operator == 'in' and (not isinstance(value, list) or not 1 <= len(value) <= 16):
                raise ValueError('in requires 1 to 16 typed values')
            if operator in {'gte', 'lte'} and parameters[name].parameter_type not in {'uint32', 'int32', 'uint64', 'int64', 'number'}:
                raise ValueError('Range filtering requires a numeric semantic parameter')
            for item in value if operator == 'in' else [value]:
                parameters[name].encode(item)
    for row in order_by:
        if not isinstance(row, dict) or set(row) != {'field', 'direction'} or row['field'] not in parameters or row['direction'] not in {'asc', 'desc'}:
            raise ValueError('Order by an authorized semantic field with asc or desc')
    for name, value in caller_values.items():
        if name not in parameters:
            raise ValueError('Unknown caller parameter')
        parameters[name].encode(value)


def _matches(target, filters):
    for name, condition in filters.items():
        if name not in target:
            return False
        value = target[name]
        for op, wanted in condition.items():
            if (op == 'eq' and value != wanted or op == 'in' and value not in wanted
                    or op == 'gte' and value < wanted or op == 'lte' and value > wanted):
                return False
    return True


def _rank(rows, order_by):
    def compare(a, b):
        for rule in order_by:
            x, y = a['parameters'][rule['field']], b['parameters'][rule['field']]
            sign = (x > y) - (x < y)
            if sign:
                return sign if rule['direction'] == 'asc' else -sign
        x, y = canonical(a['parameters']), canonical(b['parameters'])
        return (x > y) - (x < y)
    return sorted(rows, key=cmp_to_key(compare))


def discovery_tools(service):
    """Reuse the Windows action descriptions within one program, up to the next dispatch."""
    reads = batch.get()
    from iag.stellaris.execution.native_play import NativePlayService
    if (reads is None or not isinstance(service, NativePlayService)
            or service.provider.context.get("platform") != "windows-x64"):
        return service.capabilities()
    edition = service.edition_actions() if service.edition_actions else None
    key = ("descriptors", service, id(service.authority), frozenset(edition) if edition is not None else None)
    if key not in reads:
        reads[key] = service.capabilities()
    return reads[key]


def query_native_actions(service, *, action_type, target=None, filters=None,
                         order_by=None, limit=8, caller_values=None, allow_pause=True):
    """Resolve one target or search a bounded domain inside ONE tool invocation."""
    filters = {} if filters is None else filters
    order_by = [] if order_by is None else order_by
    caller_values = {} if caller_values is None else caller_values
    with acquire(service._lock, "service_wait"):
        if cancelled.get()():
            raise InterruptedError("Cancelled before quotation")
        with phase("capabilities"):
            tools = {t['action_type']: t for t in discovery_tools(service)}
        if not isinstance(action_type, str) or action_type not in tools:
            raise ValueError('Action outside Application assignment/risk/authority')
        tool = tools[action_type]
        parameters = _parameters(tool)
        policy_member = action_type == 'set_empire_policy' and 'policy_option_index' in parameters
        if policy_member and target is None:
            raise ValueError('Select an exact policy group and option key from the scoped save candidates.')
        if (action_type in {'move_fleet', 'native_queue_fleet_order_command'} and target is None and not caller_values and not order_by
                and set(filters) == set(parameters)
                and all(isinstance(v, dict) and set(v) == {'eq'} for v in filters.values())):
            target = {k: v['eq'] for k, v in filters.items()}
            filters, order_by = {}, []
        parameter_target = target
        if target is not None:
            # Preserve reviewed Broker defaults/preconditions (for example an
            # optional expected-current value) without inventing native fields.
            target = service.broker.registry.get(action_type).validate_target(target).model_dump(mode='json')
            parameter_target = {k: v for k, v in target.items() if k in parameters}
        if not policy_member:
            _query(parameters, parameter_target, filters, order_by, limit, caller_values)
        from iag.stellaris.execution.windows_department import COMMANDS, supported
        windows_department = supported(service.provider) and action_type in COMMANDS
        from iag.stellaris.execution.windows_player_events import supported as event_supported
        windows_event = action_type == "select_event_option" and event_supported(service.provider)
        from iag.stellaris.execution.managed_pending_product import descriptions as pending_descriptions, supported as pending_supported
        windows_pending = action_type in pending_descriptions() and pending_supported(service.provider)
        # Retain the dedicated market path on its original platforms.
        if target is not None and action_type in {'market_buy_resource', 'market_sell_resource'} and not windows_department:
            return service.inspect_market_trade(direction='buy' if action_type == 'market_buy_resource' else 'sell',
                resource=target['resource_key'], lots=target['lots'], **({} if allow_pause else {"allow_pause": False}))
        result = {'schema': SCHEMA, 'action_type': action_type, 'mode': 'exact' if target is not None else 'discover',
            'instances': [], 'rejected': [], 'coverage': {'enumerated': 0, 'validated': 0,
                'validation_attempts': 0,
                'matched': 0, 'domain_complete': False, 'ranking_complete': False,
                'enumeration_budget': ENUMERATION_BUDGET, 'validation_budget': VALIDATION_BUDGET,
                'gaps': []}, 'ranking': {'order_by': order_by, 'tie_break': 'canonical_semantic_parameters',
                'meaning': 'parameter ordering, not inferred utility or global optimality'}}
        queryable_active_order = (action_type == 'native_queue_fleet_order_command'
            and tool.get('verification_scope') == 'controlled_fleet_owned_active_order'
            and service.provider.native_domain_provider is not None
            and service.provider.native_domain_provider._candidate_catalog().native_fleet_order_target_version == 1)
        domain = service.provider.native_domain_provider
        command = domain.command_for_action(action_type) if domain is not None else None
        # The Windows compiled move has a prepare-only, candidate-bound quote.
        # A new build's pending execution grade must not prevent that read.
        from iag.stellaris.execution.native_windows import is_windows_session
        queryable_windows_move = action_type == 'move_fleet' and is_windows_session(service.provider.context)
        # A trusted Runtime enumerator can produce fresh native-valid offers before
        # any contract exists in this process; registration still follows IsValid.
        if not tool.get('execution_ready', False) and not queryable_active_order and not queryable_windows_move and command is None and not windows_department and not windows_event and not windows_pending:
            return {**result, 'status': 'capability_gap', 'reason': 'invocation_path_unavailable'}
        if action_type == 'native_queue_fleet_order_command' and target is None:
            return {**result,'status':'capability_gap',
                'reason':'Active movement requires an explicit mode, controlled fleet and target; no order enumeration is exposed'}
        with _window(service, allow_pause=allow_pause) as (op, frame):
            provider = service.provider
            prototypes = [c for _, c in service.store.contracts() if c.tool.action_type == action_type]
            native_only = command is not None or bool(prototypes) and all(c.construction_source == 'native_domain' for c in prototypes)
            try:
                from iag.stellaris.execution.native_windows import is_windows_session
                if windows_event:
                    from iag.stellaris.execution.windows_player_events import query
                    result = query(service, frame, tool, target, filters, caller_values, limit, result)
                elif windows_pending:
                    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, hook
                    result = hook(PRODUCT_ACTIONS[action_type].quote)(
                        service, frame, tool, target, filters, caller_values, limit, result)
                elif windows_department:
                    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, hook
                    entry = PRODUCT_ACTIONS[action_type]
                    if entry.route == "native_domain":
                        from iag.stellaris.execution.windows_department import query as exact_query
                        result = exact_query(service, frame, tool, target, filters, caller_values, limit, result)
                    else:
                        result = hook(entry.quote)(
                            service, frame, tool, target, filters, caller_values, limit, result)
                elif policy_member:
                    target = service.current_policy_target(target)
                    _query(parameters, {k: v for k, v in target.items() if k in parameters},
                           filters, order_by, limit, caller_values)
                    result = _exact(service, op, frame, tool, target, result)
                elif action_type == 'move_fleet' and is_windows_session(provider.context):
                    from iag.stellaris.execution.windows_fleet import query_moves

                    result = query_moves(service, frame, tool, target, filters, caller_values, limit, result)
                elif (action_type == "build_building" and target is None and "colony_id" in filters
                      and is_windows_session(provider.context)):
                    result = _colony_buildings(service, frame, filters, limit, order_by, result)
                elif target is not None and action_type in {'start_research', 'build_building'} and is_windows_session(provider.context):
                    result = _windows_exact(service, frame, action_type, target, result)
                elif target is not None:
                    result = _exact(service, op, frame, tool, target, result)
                elif native_only:
                    result = _native_search(service, frame, action_type, filters, limit, order_by, result)
                else:
                    result = _recipe_search(service, op, frame, tool, prototypes, filters, order_by, limit, caller_values, result)
            except ValueError as error:
                # No broad retry: uncertain native errors still propagate/hold.
                if provider.native_suspended:
                    raise
                result.update(status='capability_gap', reason=str(error), instances=[])
                result['coverage']['domain_complete'] = False
                result['coverage']['ranking_complete'] = False
            _same_frame(service, frame)
            return service._instance_result(action_type, result)


def _colony_buildings(service, frame, filters, limit, order_by, result):
    """Restrict the selector to the requested colony before spending validation slots."""
    actor = service.authority.actor_country_id
    world = service.provider.world
    reads = batch.get()
    key = ("colony_offers", id(service), actor, canonical(frame), canonical(filters), canonical(order_by), limit)
    if reads is not None and key in reads:
        return reads[key]
    context = service.construction_queue_source(actor) if getattr(service, "construction_queue_source", None) else None
    occupied = (context or {}).get("occupied", {})
    excluded = [v for cid, v in occupied.items() if _matches({"colony_id": cid}, {"colony_id": filters["colony_id"]})]
    if excluded:
        result["occupied_colonies"] = excluded
        if filters["colony_id"].get("eq") in occupied:
            result["reason"] = "colony_occupied"
            return _finish(result, {}, order_by, limit, True)
    positions = world.construction_positions(actor)
    direct = {key: value for key, value in filters.items() if key in ("colony_id", "building_id")}
    indices = [row["index"] for row in positions
               if row["colony"] not in occupied and
               _matches({"colony_id": row["colony"], "building_id": row["building"]}, direct)]
    coverage = result["coverage"]
    coverage["enumerated"] = len(indices)
    size = getattr(service.client, "construction_slot_batch", 0)
    if size:
        rejected = set()
        for start in range(0, len(indices), size):
            rejected.update(service.client.unavailable_construction_slots(actor, tuple(indices[start:start+size])))
        indices = [i for i in indices if i not in rejected]
        coverage["unavailable_slots"] = len(rejected)
    offers = {}
    selected = indices[:VALIDATION_BUDGET]
    for start in range(0, len(selected), BATCH_SIZE):
        group = selected[start:start+BATCH_SIZE]
        page = service.available_instances("build_building", offset=group[0], budget=len(group),
                                           limit=len(group), indices=tuple(group))
        _same_frame(service, frame)
        coverage["validation_attempts"] += len(group)
        coverage["validated"] += page.get("evaluated", 0)
        coverage["gaps"].extend(page.get("variant_gaps", ()))
        result["rejected"].extend(page.get("rejected", ()))
        for item in page["instances"]:
            if _matches(item["parameters"], filters):
                offers.setdefault(canonical(item["parameters"]), item)
        if not order_by and len(offers) >= limit:
            break
    complete = (coverage["validated"] == len(indices) and not coverage["gaps"]
                and all(row.get("native_rule_false") for row in result["rejected"]))
    answer = _finish(result, offers, order_by, limit, complete)
    if reads is not None and not service.provider.native_suspended:
        reads[key] = answer
    return answer


def quote_automatic_construction(service, target):
    """Resolve an exact colony and building against current Windows positions."""
    from iag.stellaris.execution.native_windows import is_windows_session

    action = 'build_building'
    with acquire(service._lock, "service_wait"):
        tool = next((row for row in service.capabilities() if row['action_type'] == action), None)
        if tool is None or not is_windows_session(service.provider.context):
            raise ValueError('Automatic construction outside Windows Application authority')
        fields = {'colony_id', 'building_id'}
        parameters = {key: value for key, value in _parameters(tool).items() if key in fields}
        _query(parameters, target, {}, [], 1, {})
        with _window(service, allow_pause=False) as (_, frame):
            return _windows_exact(service, frame, action, target, {'coverage': {}, 'instances': []},
                                  resolve_zone=True)


def _windows_exact(service, frame, action, target, result, *, resolve_zone=False):
    """Use Windows' live selectors and expose only the exact validated tuple."""
    if action == 'start_research':
        area = ('physics', 'society', 'engineering').index(target['area'])
        country = service.authority.actor_country_id
        rows = frame.get('research_state')
        if rows is None or frame.get('country_id', country) != country:
            actor = service.provider.native_domain_provider.research_frame(country)
            rows = actor.get('research_state')
        if not isinstance(rows, (list, tuple)):
            return {**result, 'status': 'capability_gap', 'reason': 'current_research_state_unavailable'}
        current = [row.get('technology') for row in rows if row.get('area') == area]
        expected = target['expected_current_technology_id']
        if current != ([] if expected is None else [expected]):
            return {**result, 'status': 'rule_not_satisfied', 'reason': 'current_research_project_changed'}
        # The Runtime publishes at most 16 research alternatives per page. The
        # Windows SDK has no qualified key-to-index map for the game producer.
        page = service.available_instances(action, limit=16, budget=16)
    else:
        positions = service.provider.world.construction_positions(service.authority.actor_country_id)
        indices = [row['index'] for row in positions
                   if (row['colony'], row['building']) == (target['colony_id'], target['building_id'])]
        if not indices:
            return {**result, 'status': 'capability_gap', 'reason': 'current_construction_position_unavailable'}
        page = service.available_instances(action, indices=indices, limit=len(indices), budget=len(indices),
                                           **({'allow_pause': False} if resolve_zone else {}))
    _same_frame(service, frame)
    result['coverage'].update(validated=page.get('evaluated', 0), scope='requested_tuple_only')
    if resolve_zone:
        def matches(row):
            parameters = row['parameters']
            return (type(parameters.get('zone_id')) is int and parameters['zone_id'] >= 0
                    and {key: value for key, value in parameters.items() if key != 'zone_id'} == target)

        offers = [row for row in page['instances'] if matches(row)]
    else:
        offers = [row for row in page['instances'] if row['parameters'] == target]
    if len(offers) == 1:
        return {**result, 'status': 'native_valid', 'instances': offers}
    country = service.authority.actor_country_id
    if action == 'start_research':
        identity = f"country={country};technology={target['technology_id']}"
    elif resolve_zone:
        prefix = f"country={country};colony={target['colony_id']};zone="
        suffix = f";building={target['building_id']};mode=new"
        rejected = [row for row in page.get('rejected', ())
                    if row.get('native_rule_false') is True
                    and (key := row.get('candidate_identity', '')).startswith(prefix) and key.endswith(suffix)
                    and key.removeprefix(prefix).removesuffix(suffix).isdigit()]
        if len(rejected) == 1 and not offers:
            return {**result, 'status': 'rule_not_satisfied', 'reason': rejected[0]['reason'],
                    'rejected': [{**rejected[0], 'target': target}]}
        return {**result, 'status': 'capability_gap',
                'reason': page.get('reason') or 'current_native_selector_did_not_validate_requested_target'}
    else:
        identity = (f"country={country};colony={target['colony_id']};zone={target['zone_id']};"
                    f"building={target['building_id']};mode=new")
    rejected = [row for row in page.get('rejected', ())
                if row.get('candidate_identity') == identity and row.get('native_rule_false') is True]
    if rejected:
        return {**result, 'status': 'rule_not_satisfied', 'reason': rejected[0]['reason'],
                'rejected': [{**rejected[0], 'target': target}]}
    return {**result, 'status': 'capability_gap',
            'reason': page.get('reason') or 'current_native_selector_did_not_validate_requested_target'}


def _exact(service, op, frame, tool, target, result):
    provider = service.provider
    domain = provider.native_domain_provider
    # Before any contract exists, a native-domain action resolves exact targets through its
    # selector path; _bind_target needs a recorded contract and would only report a gap.
    cold_native = (domain is not None and domain.command_for_action(tool['action_type']) is not None
                   and not any(c.tool.action_type == tool['action_type'] for _, c in service.store.contracts()))
    candidate = None if cold_native else provider._bind_target(
        action_type=tool['action_type'], country_id=service.authority.actor_country_id, target=target)
    if candidate is None:
        return _indexed_exact(service, op, frame, tool, target, result)
    recipe = service.store.recipe(candidate.command_name)
    if recipe is None or recipe.unresolved:
        raise ValueError('Exact target requires a resolved current Recipe')
    snapshot = provider.candidate_snapshot(candidate.command_name, service.authority.actor_country_id, op, frame)
    witness = NativeCandidateService(service.store.recipe).witness_for_bindings(
        candidate.command_name, service.authority.actor_country_id, snapshot, candidate.bindings)
    result['coverage']['matched'] = 1
    result['coverage']['validation_attempts'] = 1
    try:
        candidate = provider.prepare(action_type=tool['action_type'], country_id=service.authority.actor_country_id,
            target=target, operator=op, parameter_witness=(witness, snapshot))
    except NativeRuleRejected as error:
        result.update(status='rule_not_satisfied', reason=str(error))
        result['rejected'].append({'target': target, 'native_rule_false': True, 'reason': str(error)})
    else:
        _same_frame(service, frame)
        result['instances'] = [service._record_offer(tool['action_type'], candidate, frame, tool,
            {'source': 'exact_semantic_target', 'scope': 'requested_tuple_only'})]
        result['status'] = 'native_valid'
    result['coverage'].update(validated=1, domain_complete=True, ranking_complete=True, scope='requested_tuple_only')
    return result


def _indexed_exact(service, op, frame, tool, target, result):
    """Reuse an evidenced selector, not its old legality or a prefix fallback."""
    provider, actor = service.provider, service.authority.actor_country_id
    if tool['action_type'] == 'native_queue_fleet_order_command':
        domain = provider.native_domain_provider
        if domain is None:
            return {**result, 'status':'capability_gap', 'reason':'Owned fleet-order Provider unavailable'}
        result['coverage'].update(validation_attempts=1, scope='requested_tuple_only')
        try:
            value = domain.validate_fleet_order_target(country_id=actor, target=target)
        finally:
            provider.native_suspended |= domain.native_suspended
        write_new(provider.output/('active-order-'+uuid.uuid4().hex+'.json'),value.model_dump(mode='json'))
        _same_frame(service, frame)
        if (value.world_identity != frame['world_identity'] or value.instance_id != frame['instance_id']
                or value.country_id != actor or value.game_date_before != frame['game_date']
                or value.game_date_after != frame['game_date']):
            raise ValueError('Active fleet order decision frame changed')
        if value.native_is_valid is True:
            candidate = domain.register(value)
            if canonical(candidate.target) != canonical(target):
                raise ValueError('Active fleet order target changed')
            result['instances'] = [service._record_offer(tool['action_type'],candidate,frame,tool,
                {'source':'current_native_owned_order','scope':'requested_tuple_only'})]
            result['status'] = 'native_valid'
            result['coverage'].update(matched=1,validated=1,domain_complete=True,ranking_complete=True)
        elif value.native_is_valid is False or value.native_rule_valid is False:
            result.update(status='rule_not_satisfied',reason=value.native_reason or value.reason)
            result['rejected'] = [{'target':target,'native_rule_false':True,'reason':result['reason']}]
            result['coverage'].update(validated=1,domain_complete=True,ranking_complete=True)
        else:
            result.update(status='capability_gap',reason=value.reason)
        return result
    if tool['action_type'] == 'move_fleet':
        candidate, rejection = fleet_selector(service, frame, target, result['coverage'])
        if candidate is not None:
            route = None
            catalog = provider.native_domain_provider._candidate_catalog()
            if getattr(catalog,'native_navigation_query_version',0) == 1:
                route = query_fleet_navigation(service,**target)
                _same_frame(service,frame)
            result['instances'] = [service._record_offer('move_fleet', candidate, frame, tool,
                {'source': result['coverage'].get('selector_source', 'current_native_sorted_selector'),
                 'scope': 'requested_tuple_only', **({'navigation':route} if route is not None else {})})]
            if route is not None:
                result['instances'][0]['navigation'] = route
            result['status'] = 'native_valid'
            result['coverage'].update(matched=1, domain_complete=True, ranking_complete=True)
        elif rejection.get('native_rule_false') is True:
            result.update(status='rule_not_satisfied', reason=rejection['reason'])
            result['rejected'] = [{'target': target, 'native_rule_false': True, 'reason': rejection['reason']}]
        else:
            result.update(status='capability_gap', reason=rejection.get('reason', 'Fleet validation incomplete'))
        return result
    known = [c for c in service.store.candidates() if c.construction_source == 'native_domain'
             and c.tool.action_type == tool['action_type'] and c.actor_country_id == actor
             and canonical(c.target) == canonical(target) and c.native_identity]
    mapping = current_selector_map(service, op, frame, tool['action_type'])
    if mapping is not None:
        positions = [(mapping.command, index) for index in mapping.indices(target, frame)]
        result['coverage'].update(selector_source=mapping.source, selector_limitations=list(mapping.limitations))
        if not positions:
            result.update(status='capability_gap', reason='requested_target_outside_current_native_selector_domain')
            result['coverage']['gaps'].append('No addressable selector for target; this is not a native legality rejection')
            return result
    else:
        positions = sorted({(c.command_name, c.candidate_index) for c in known})
    for command, index in positions[:VALIDATION_BUDGET]:
        result['coverage']['validation_attempts'] += 1
        try:
            page = provider.native_domain_provider.command_candidate_page(command=command, country_id=actor,
                offset=index, budget=1, limit=1, output=provider.output/('exact-selector-'+uuid.uuid4().hex))
        finally:
            provider.native_suspended |= provider.native_domain_provider.native_suspended
        if provider.native_suspended:
            raise RuntimeError('Native validation isolated; exact query cannot continue')
        _same_frame(service, frame)
        if mapping is not None:
            mapping.check_frame(service._frame())
        result['coverage']['validated'] += page['evaluated']
        for candidate in page['candidates']:
            if (candidate.actor_country_id == actor and candidate.tool.action_type == tool['action_type']
                    and canonical(candidate.target) == canonical(target)):
                result['instances'] = [service._record_offer(tool['action_type'], candidate, frame, tool,
                    {'source': mapping.source if mapping is not None else 'current_native_selector_revalidation',
                     'scope': 'requested_tuple_only'})]
                result['status'] = 'native_valid'
                result['coverage'].update(matched=1, domain_complete=True, ranking_complete=True, scope='requested_tuple_only')
                return result
        identities = {c.native_identity for c in known if (c.command_name, c.candidate_index) == (command, index)}
        if mapping is not None and tool['action_type'] in {'start_research', 'stop_research'}:
            identities.add(f"country={actor};technology={mapping.semantic(index, frame)['technology_id']}")
        for row in page.get('rejected', []):
            if row.get('native_rule_false') is True and row.get('candidate_identity') in identities:
                result['rejected'].append({'target': target, 'native_rule_false': True, 'reason': row['reason']})
    if result['rejected']:
        result.update(status='rule_not_satisfied', reason=result['rejected'][0]['reason'])
    else:
        reason = ('current_native_selector_did_not_validate_requested_target' if mapping is not None
                  else 'native_index_only_exact_target_unavailable; use backend discovery constraints')
        result.update(status='capability_gap', reason=reason)
        result['coverage']['gaps'].append('No current matching validated target; first-16 fallback was not entered')
    return result


def _finish(result, rows, order_by, limit, complete):
    ranked = _rank(list(rows.values()), order_by)
    result['instances'] = ranked[:limit]
    coverage = result['coverage']
    coverage.update(legal_found=len(ranked), returned=len(result['instances']),
        omitted_legal=max(0, len(ranked)-limit), domain_complete=complete,
        ranking_complete=complete, scope='bounded_filtered_domain',
        unverified_remaining=not complete)
    result['status'] = 'native_valid' if ranked else 'no_match' if complete else 'incomplete'
    coverage['rejection_count'] = len(result['rejected'])
    result['rejected'] = result['rejected'][:16]
    return result


def _recipe_search(service, op, frame, tool, prototypes, filters, order_by, limit, caller, result):
    if not prototypes:
        raise ValueError('promoted_contract_missing')
    provider, coverage = service.provider, result['coverage']
    generator = NativeCandidateService(service.store.recipe)
    snapshot = provider.candidate_snapshot(prototypes[0].command_name, service.authority.actor_country_id, op, frame)
    rows, seen, cursor, complete = {}, set(), None, False
    while coverage['enumerated'] < ENUMERATION_BUDGET and coverage['validation_attempts'] < VALIDATION_BUDGET:
        page = current_variant_targets(generator, snapshot, prototypes, service.authority.actor_country_id,
            cursor=cursor, offset=cursor.offset if cursor else 0, caller_values=caller,
            budget=min(64, ENUMERATION_BUDGET-coverage['enumerated']))
        consumed = page['page_end_offset'] - page['offset']
        coverage['enumerated'] += consumed
        coverage['gaps'].extend(page['variant_gaps'])
        selected = []
        for target, witness in zip(page['targets'], page['candidate_tuples'], strict=True):
            key = canonical(target)
            if key in seen or not _matches(target, filters):
                continue
            seen.add(key)
            selected.append((target, witness))
        coverage['matched'] += len(selected)
        remaining = VALIDATION_BUDGET - coverage['validation_attempts']
        truncated = len(selected) > remaining
        selected = selected[:remaining]
        width = min(BATCH_SIZE, getattr(op.catalog, 'semantic_validation_batch_limit', 0) or BATCH_SIZE)
        for start in range(0, len(selected), width):
            batch = selected[start:start+width]
            coverage['validation_attempts'] += len(batch)
            if getattr(op.catalog, 'request_pipeline_limit', 1) > 1:
                candidates = provider.prepare_many(action_type=tool['action_type'], country_id=service.authority.actor_country_id,
                    targets=[t for t, _ in batch], operator=op, parameter_witnesses=[(w, snapshot) for _, w in batch])
            else:
                candidates = []
                for target, witness in batch:
                    try:
                        candidate = provider.prepare(action_type=tool['action_type'], country_id=service.authority.actor_country_id,
                            target=target, operator=op, parameter_witness=(witness, snapshot))
                    except ValueError as error:
                        candidate = error
                    if provider.native_suspended:
                        raise RuntimeError('Native validation isolated; query cannot continue')
                    candidates.append(candidate)
            coverage['validated'] += sum(not isinstance(c, Exception) or isinstance(c, NativeRuleRejected) for c in candidates)
            _same_frame(service, frame)
            if provider.native_suspended:
                raise RuntimeError('Native validation isolated; query cannot continue')
            for (target, _), candidate in zip(batch, candidates, strict=True):
                if isinstance(candidate, Exception):
                    if not isinstance(candidate, ValueError):
                        raise candidate
                    rejected = {'target': target, 'native_rule_false': isinstance(candidate, NativeRuleRejected), 'reason': str(candidate)}
                    result['rejected'].append(rejected)
                    if not rejected['native_rule_false']:
                        coverage['gaps'].append(str(candidate))
                else:
                    rows[canonical(target)] = service._record_offer(tool['action_type'], candidate, frame, tool,
                        {'source': 'backend_recipe_discovery', 'filter': filters})
        cursor = page['next_cursor']
        if truncated:
            coverage['gaps'].append('validation_budget_exhausted')
            break
        if cursor is None:
            complete = page['domain_complete'] and not coverage['gaps']
            break
        if not consumed:
            coverage['gaps'].append('enumerator_made_no_progress')
            break
    if cursor is not None:
        coverage['gaps'].append('backend_budget_exhausted')
    return _finish(result, rows, order_by, limit, complete)


def _native_search(service, frame, action, filters, limit, order_by, result):
    # This infrastructure only exposes already-validated indexed pages. Filtering
    # cannot be pushed into that ABI; state that limitation and bound all work.
    coverage = result['coverage']
    coverage['filter_stage'] = 'after_native_validation; selector_pushdown_unavailable'
    rows, offset, cursor, complete = {}, 0, None, False
    for _ in range(VALIDATION_BUDGET):
        remaining = VALIDATION_BUDGET - coverage['validation_attempts']
        if remaining <= 0:
            break
        # The three science areas filter the same validated page. A script's
        # first write clears its reads. Never share offers across actors or frames.
        reads = batch.get() if action == "start_research" else None
        if reads is not None:
            key = ("research", id(service), offset, canonical(cursor), canonical(frame))
        if reads is not None and key in reads:
            page = reads[key]
        else:
            page = service.available_instances(action, offset=offset, continuation=cursor,
                limit=min(16, remaining), budget=min(16, remaining))
            _same_frame(service, frame)
            if reads is not None and not service.provider.native_suspended:
                reads[key] = page
        coverage['validation_attempts'] += min(16, remaining)
        if service.provider.native_suspended:
            raise RuntimeError('Native validation isolated; query cannot continue')
        scanned = page.get('evaluated', 0)
        if type(scanned) is not int or not 0 <= scanned <= min(16, remaining):
            raise ValueError('Native page violated its accounting contract')
        coverage['validated'] += scanned
        coverage['enumerated'] += scanned
        coverage['gaps'].extend(page.get('variant_gaps', []))
        if page.get('status') == 'resolver_gap':
            coverage['gaps'].append(page.get('reason', 'native_provider_gap'))
        result['rejected'].extend(page.get('rejected', []))
        if any(r.get('native_rule_false') is not True for r in page.get('rejected', [])):
            coverage['gaps'].append('native_validation_or_registration_incomplete')
        for offer in page.get('instances', []):
            if _matches(offer['parameters'], filters):
                rows.setdefault(canonical(offer['parameters']), offer)
        next_position = page.get('next_offset')
        if next_position is None:
            complete = bool(page.get('domain_complete')) and not coverage['gaps']
            break
        if type(next_position) is not int or next_position <= offset or not scanned:
            coverage['gaps'].append('enumerator_made_no_progress')
            break
        offset, cursor = next_position, page.get('continuation')
    coverage['matched'] = len(rows)
    if not complete:
        coverage['gaps'].append('native_domain_incomplete_or_budget_exhausted')
    return _finish(result, rows, order_by, limit, complete)
