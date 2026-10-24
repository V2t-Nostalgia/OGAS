"""Application-facing native tools: choose server-resolved instances, not refs."""
from __future__ import annotations

from iag.stellaris.execution.native_play import build_native_play_service


def _schema(name, description, properties, required=()):
    return {'type': 'function', 'function': {'name': name, 'description': description,
        'parameters': {'type': 'object', 'properties': properties, 'required': list(required),
                       'additionalProperties': False}}}


INSPECT = _schema('inspect_native_capabilities',
    'List promoted actions assigned to this Application. A contract is not current legality; query instances next.', {})
INSTANCES = _schema('inspect_native_instances',
    'Resolve current parameters for the authorized Country and run native IsValid. Choose a returned instance_id; never invent references. '
    'Empty domains or rule-false results may become available later. More pages use next_offset.',
    {'action_type': {'type': 'string'}, 'offset': {'type': 'integer', 'minimum': 0},
     'caller_values': {'type': 'object', 'description': 'Explicit text inputs only when the recovered contract requests them.'}},
    ('action_type',))
EXECUTE = _schema('execute_native_instance',
    'Execute one queried instance through the authorized Broker with fresh references, ownership and native IsValid. '
    'The same handle is durably idempotent. Pending/indeterminate is not failure and must not be retried with another handle. '
    'execution_observed confirms dispatch, not gameplay effects; live_verified includes attributable effects.',
    {'instance_id': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}}, ('instance_id',))


class NativeApplicationToolbox:
    """Augment an existing specialist; keep its model loop and execution lock."""
    native_tool_names = frozenset({'inspect_native_capabilities', 'inspect_native_instances', 'execute_native_instance'})

    def __init__(self, base, service, *, allow_execute):
        self.base, self.service, self.allow_execute = base, service, allow_execute
        self.tool_names = frozenset(getattr(base, 'tool_names', ())) | self.native_tool_names

    def __getattr__(self, name):
        return getattr(self.base, name)

    def schemas(self):
        return [*self.base.schemas(), INSPECT, INSTANCES,
                *([EXECUTE] if self.allow_execute and self.service.authority.execution_authorized else [])]

    def dispatch(self, name, arguments):
        if name == 'inspect_native_capabilities':
            if arguments:
                raise ValueError('Unexpected capability-query arguments')
            result = {'capabilities': self.service.capabilities()}
        elif name == 'inspect_native_instances':
            if set(arguments) - {'action_type', 'offset', 'caller_values'}:
                raise ValueError('Unexpected instance-query arguments')
            result = self.service.available_instances(**arguments)
        elif name == 'execute_native_instance':
            if not self.allow_execute or not self.service.authority.execution_authorized:
                raise ValueError('Application native execution not authorized')
            if set(arguments) != {'instance_id'}:
                raise ValueError('Select exactly one server-issued instance handle')
            outcome = self.service.execute_instance(arguments['instance_id'])
            result = {'success': outcome.status == 'confirmed_by_packet',
                'provisional': outcome.status == 'provisional_pending_save',
                'status': outcome.status, 'execution_result': outcome.model_dump(mode='json')}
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
