"""Application-facing native tools: choose server-resolved instances, not refs."""
from __future__ import annotations

from copy import deepcopy

from iag.stellaris.execution.construction_search import DEFAULT_OFFER_LIMIT
from iag.stellaris.execution.native_play import build_native_play_service


def _schema(name, description, properties, required=()):
    return {'type': 'function', 'function': {'name': name, 'description': description,
        'parameters': {'type': 'object', 'properties': properties, 'required': list(required),
                       'additionalProperties': False}}}


INSPECT = _schema('inspect_native_capabilities',
    'List promoted actions assigned to this Application. A contract is not current legality; query instances next.', {})
NAVIGATION = _schema('inspect_fleet_navigation',
    'Read the qualified native automatic route, travel-time estimate and jump-drive/catapult availability '
    'for one controlled fleet or up to eight explicitly selected fleets and a known destination. '
    'Choose fleet_id OR fleet_ids. A group query compares native game-day estimates in one frozen state; '
    'it does not guarantee synchronized arrival or quantify combat risk. Uses native pathfinding, not an assumed hyperlane-only graph. '
    'Returns a capability gap on unsupported Runtime versions. No paging, execution or executable offer. '
    'Active movement predicates do not imply that its execution adapter is qualified.',
    {'fleet_id': {'type': 'integer', 'minimum': 0, 'maximum': 0xFFFFFFFE},
     'fleet_ids': {'type':'array','items':{'type':'integer','minimum':0,'maximum':0xFFFFFFFE},
                   'minItems':1,'maxItems':8,'uniqueItems':True},
     'destination_system_id': {'type': 'integer', 'minimum': 0, 'maximum': 0xFFFFFFFE}},
    ('destination_system_id',))
NAVIGATION['function']['parameters']['oneOf'] = [{'required':['fleet_id'],'not':{'required':['fleet_ids']}},
                                               {'required':['fleet_ids'],'not':{'required':['fleet_id']}}]
MARKET = _schema('inspect_market_trade',
    'Validate one immediate market trade by direction, resource and positive integer lots. No paging. '
    'A lot uses that resource\'s current native trade unit, not a universal quantity. '
    'Returns exact resource quantity and a current instance_id, or the native rejection reason. '
    'Price and fee remain unknown without a current quote. This is not a monthly order. '
    'Copy the returned instance_id and action_type into a plan; this query does not execute the trade.',
    {'direction': {'type': 'string', 'enum': ['buy', 'sell']},
     'resource': {'type': 'string', 'minLength': 1, 'maxLength': 256},
     'lots': {'type': 'integer', 'minimum': 1, 'maximum': 0x7fffffff}},
    ('direction', 'resource', 'lots'))
CONSTRUCTION = _schema('search_construction_candidates',
    'Find legal building offers for a resource. For one colony pass colony_id to rank its own sites. '
    'No paging. Unknown effects remain incomparable; partial coverage is not global optimality. '
    'Choose a current priority from inherited strategy and observed constraints before searching. '
    'Objectives reorder the same evidence, not new resource facts: do not scan a resource-by-objective grid. '
    'Change focus only when an observed shortfall or a decision-relevant evidence gap justifies it. '
    'If a search returns native_shortfalls, check the missing stock before scanning more colonies. '
    'Each offer may carry target_colony_queue: items already queued on that colony and how many are the same building, '
    'from the synchronized save at its observed_game_date. '
    'Copy the returned instance_id into a build_building plan.',
    {'resource':{'type':'string','description':'A current game resource key; an unknown key returns the available resource domain.'},
     'colony_id':{'type':'integer','minimum':0,'maximum':4294967294},
     'objective':{'type':'string','enum':['max_output','balanced','min_input'],'default':'balanced'},
     'limit':{'type':'integer','minimum':1,'maximum':16,'default':DEFAULT_OFFER_LIMIT}}, ('resource',))
INSTANCES = _schema('inspect_native_instances',
    'Resolve a complete semantic target directly, or discover actions with semantic parameter filters. '
    'Use the current authorized capability parameter names/types. Supply target for exact resolution; '
    'otherwise filters and order_by guide one bounded backend search. No model-side candidate paging. '
    'Only returned native-valid instance_id values may enter plans. Missing construction evidence is a capability gap, '
    'not illegality. Coverage and ranking refer to the searched domain, never imply global utility. '
    'Do not repeat the same query to enumerate more candidates; choose meaningful constraints or an exact target.',
    {'action_type': {'type': 'string'},
     'target': {'type': 'object', 'description': 'Complete semantic parameters from the capability contract; never guessed refs.'},
     'filters': {'type': 'object', 'description': 'Semantic parameter -> {eq:value, in:[values], gte:number, lte:number}; AND semantics.'},
     'order_by': {'type': 'array', 'maxItems': 4, 'items': {'type': 'object',
         'properties': {'field': {'type': 'string'}, 'direction': {'type': 'string', 'enum': ['asc','desc']}},
         'required': ['field','direction'], 'additionalProperties': False}},
     'limit': {'type': 'integer', 'minimum': 1, 'maximum': 16, 'default': 8},
     'caller_values': {'type': 'object', 'description': 'Discovery only: explicit inputs for fields whose Recipe requests caller values.'}},
    ('action_type',))


def native_instance_schema(capabilities):
    """Share the authorized action domain between Application and Harness tools."""
    action_types = sorted({tool['action_type'] for tool in capabilities}
                         - {'build_building', 'market_buy_resource', 'market_sell_resource'})
    if not action_types:
        return None
    schema = deepcopy(INSTANCES)
    schema['function']['parameters']['properties']['action_type']['enum'] = action_types
    # Reuse current authorized contracts, including types, without loading other
    # departments or requiring a separate capability query just to name filters.
    signatures = []
    for tool in capabilities:
        if tool['action_type'] in action_types and tool.get('parameters') is not None:
            fields = ', '.join(p['name']+':'+p.get('parameter_type', p.get('type', 'unknown'))
                               for p in tool['parameters'])
            signatures.append(tool['action_type']+'('+fields+')')
    if signatures:
        # Keep per-action fields with the argument they describe. The shared
        # ToolDefinition description has a fixed limit independent of catalog size.
        target = schema['function']['parameters']['properties']['target']
        target['description'] += ' Current semantic fields: '+ '; '.join(sorted(set(signatures)))+'.'
    if 'select_event_option' in action_types:
        schema['function']['description'] += (
            ' For select_event_option, inspect the returned player_event_choices and copy only one current '
            'instance_id per open event. Read option conditions and effects from the choice evidence. '
            'Separate Runtime availability from delegation and from the scripted, unevaluated effects. '
            'Submit do_action(action="select_event_option", arguments={"instance_id": ...}). '
            'Refresh a stale offer here. Choose among eligible options and verify the receipt. '
            'Keep instance handles in structured arguments. Saved or scheduled entries have no offer.')
    if 'move_fleet' in action_types:
        schema['function']['description'] += (
            ' For move_fleet, use target={fleet_id, destination_system_id} for a known destination; '
            'the backend locates the current native selector without history or paging. '
            'Qualified direct-target Runtime versions construct ordinary navigation to the requested system; '
            'older indexed producers cover adjacent hyperlanes only. Native automatic navigation may use '
            'eligible gateways, wormholes, L-gates or relays; use inspect_fleet_navigation for route details when supported. '
            'Ordinary move_fleet does not initiate jump drives or catapults. A domain gap is not proof of unreachable space; '
            'do not substitute a destination or movement mode.')
    if 'native_queue_fleet_order_command' in action_types:
        schema['function']['description'] += (
            ' For native_queue_fleet_order_command supply target={movement_mode, fleet_id, destination_system_id}. '
            'movement_mode is jump or catapult. This explicit active move replaces current fleet orders. '
            'The backend constructs an owned native order and rechecks readiness, target and command validity. '
            'Catapult landing may scatter; do not assume arrival in the requested system. No candidate paging is required.')
    return schema


def construction_schema(capabilities):
    return deepcopy(CONSTRUCTION) if any(t['action_type'] == 'build_building' for t in capabilities) else None


def navigation_schema(capabilities):
    return deepcopy(NAVIGATION) if any(t['action_type'] in {'move_fleet','native_queue_fleet_order_command'} for t in capabilities) else None


def market_schema(capabilities):
    directions = [direction for direction in ('buy', 'sell')
                  if any(t['action_type'] == f'market_{direction}_resource' for t in capabilities)]
    if not directions:
        return None
    schema = deepcopy(MARKET)
    schema['function']['parameters']['properties']['direction']['enum'] = directions
    return schema


def instance_query_name(action_type):
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
    if action_type in PRODUCT_ACTIONS:
        return PRODUCT_ACTIONS[action_type].inspection_tool
    if action_type == 'build_building':
        return 'search_construction_candidates'
    if action_type in {'market_buy_resource', 'market_sell_resource'}:
        return 'inspect_market_trade'
    return 'inspect_native_instances'


def native_action_parameters(action_type):
    schema = deepcopy(EXECUTE['function']['parameters'])
    if action_type == 'build_building':
        schema['properties']['instance_id']['pattern'] = r'^(?:[0-9a-f]{32}|B[A-Za-z0-9_-]{16}\.[1-9][0-9]*)$'
    return schema


EXECUTE = _schema('execute_native_instance',
    'Execute one queried instance through the authorized Broker with fresh references, ownership and native IsValid. '
    'The same handle is durably idempotent. Pending/indeterminate is not failure and must not be retried with another handle. '
    'execution_observed confirms dispatch, not gameplay effects; live_verified includes attributable effects.',
    {'instance_id': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}}, ('instance_id',))
RECEIPT = _schema('inspect_native_receipt',
    'Read the latest durable native receipt. Read-only: no native call, retry, pause or Post. '
    'Supply either the original instance_id or request_id.',
    {'instance_id': {'type': 'string'}, 'request_id': {'type': 'string'}})


def receipt_payload(outcome):
    tier = outcome.outcome_tier
    return {'success': tier in {'dispatched', 'effect_verified'},
        'effect_verified': tier == 'effect_verified', 'outcome_tier': tier,
        'provisional': tier in {'indeterminate', 'accepted_unverified'},
        'status': outcome.status, 'confirmation_state': outcome.status,
        'run_id': outcome.run_id, 'execution_result': outcome.model_dump(mode='json')}


def render_receipt(outcome):
    return f"Native request {outcome.run_id}: {outcome.outcome_tier}; effect_verified={outcome.outcome_tier == 'effect_verified'}"


class NativeApplicationToolbox:
    """Augment an existing specialist; keep its model loop and execution lock."""
    native_tool_names = frozenset({'inspect_native_capabilities', 'inspect_native_instances', 'search_construction_candidates', 'inspect_market_trade', 'inspect_fleet_navigation', 'execute_native_instance', 'inspect_native_receipt'})

    def __init__(self, base, service, *, allow_execute):
        self.base, self.service, self.allow_execute = base, service, allow_execute
        self.tool_names = frozenset(getattr(base, 'tool_names', ())) | self.native_tool_names

    def __getattr__(self, name):
        return getattr(self.base, name)

    def schemas(self):
        capabilities = self.service.capabilities()
        instances = native_instance_schema(capabilities)
        construction = construction_schema(capabilities)
        market = market_schema(capabilities)
        navigation = navigation_schema(capabilities)
        execute = deepcopy(EXECUTE)
        if construction:
            execute['function']['parameters'] = native_action_parameters('build_building')
        return [*self.base.schemas(), INSPECT, RECEIPT,
                *([instances] if instances else []),
                *([construction] if construction else []),
                *([market] if market else []),
                *([navigation] if navigation else []),
                *([execute] if capabilities and self.allow_execute and self.service.authority.execution_authorized else [])]

    def dispatch(self, name, arguments):
        if name == 'inspect_native_capabilities':
            if arguments:
                raise ValueError('Unexpected capability-query arguments')
            result = {'capabilities': self.service.capabilities()}
        elif name == 'inspect_native_instances':
            query = instance_query_name(arguments.get('action_type'))
            colony_build = (arguments.get("action_type") == "build_building" and not arguments.get("target")
                            and "colony_id" in (arguments.get("filters") or {}))
            if query != 'inspect_native_instances' and not colony_build:
                raise ValueError(f'This action uses {query}; paging is unavailable')
            if set(arguments) - {'action_type', 'target', 'filters', 'order_by', 'limit', 'caller_values'}:
                raise ValueError('Unexpected instance-query arguments')
            from .native_discovery import query_native_actions
            result = query_native_actions(self.service, **arguments)
        elif name == 'inspect_market_trade':
            if set(arguments) != {'direction', 'resource', 'lots'}:
                raise ValueError('Market query requires direction, resource and lots only')
            result = self.service.inspect_market_trade(**arguments)
        elif name == 'inspect_fleet_navigation':
            if set(arguments) not in ({'fleet_id', 'destination_system_id'}, {'fleet_ids', 'destination_system_id'}):
                raise ValueError('Navigation requires fleet and destination only')
            from .native_discovery import query_fleet_navigation
            result = query_fleet_navigation(self.service, **arguments)
        elif name == 'search_construction_candidates':
            if set(arguments) - {'resource','objective','limit','colony_id'}:
                raise ValueError('Construction search accepts resource, colony_id, objective and limit')
            result = self.service.search_construction_candidates(**arguments)
        elif name == 'execute_native_instance':
            if not self.allow_execute or not self.service.authority.execution_authorized:
                raise ValueError('Application native execution not authorized')
            if set(arguments) != {'instance_id'}:
                raise ValueError('Select exactly one server-issued instance handle')
            outcome = self.service.execute_instance(arguments['instance_id'])
            return receipt_payload(outcome), render_receipt(outcome)
        elif name == 'inspect_native_receipt':
            if set(arguments) - {'instance_id', 'request_id'}:
                raise ValueError('Unexpected receipt-query arguments')
            outcome = self.service.inspect_receipt(**arguments)
            return receipt_payload(outcome), render_receipt(outcome)
        else:
            return self.base.dispatch(name, arguments)
        return result, name + ': ' + str(result.get('status', 'observed'))


def attach_native_tools(base, config, store, application_id, *, allow_execute):
    if not config.get('native_capabilities_enabled'):
        return base
    permissions = store.get_state('native_capability_permissions', {}).get(application_id)
    if not isinstance(permissions, dict):
        return base
    service = build_native_play_service(config, application_id, permissions)
    return NativeApplicationToolbox(base, service, allow_execute=allow_execute)
