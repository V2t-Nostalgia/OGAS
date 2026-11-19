"""Read-only, saved-state movement reconciliation; dispatch is never arrival."""
from iag.stellaris.state.fleet_profiles import (
    coordinate_origin, integer_scalar, movement_profile, optional_section,
)

MOVEMENT_SCOPES = {'controlled_fleet_adjacent_system', 'controlled_fleet_semantic_target',
                   'controlled_fleet_owned_active_order'}


def _surface(block):
    """Preserve scalar text but hide nested bodies, including suborder identities."""
    depth, quoted, escaped = 0, False, False
    result = []
    for char in block:
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char == '{':
            depth += 1
        elif char == '}':
            depth -= 1
            if depth < 0:
                raise ValueError('Unbalanced saved order')
        if depth == 0:
            result.append(' ' if char == '}' else char)
    if depth or quoted:
        raise ValueError('Incomplete saved order')
    return ''.join(result)


def fleet_observation(fleet_id, body):
    return {'fleet_id': fleet_id, 'present': body is not None,
            'mia_from_system_id': coordinate_origin(body, 'mia_from') if body is not None else None,
            'movement': movement_profile(body) if body is not None else None,
            'current_order': optional_section(body, 'current_order') if body is not None else '',
            'last_jump': optional_section(optional_section(body, 'movement_manager'), 'last_ftl_jump')
            if body is not None else ''}


def installed_order(target, observation):
    """Resolve only the native order actually installed, including catapult scatter."""
    if observation.get('fleet_id') != target['fleet_id'] or observation.get('present') is not True:
        return None
    mode = target.get('movement_mode', 'ordinary')
    key = {'ordinary': 'move_to_system_point_order', 'jump': 'jumpdrive_order',
           'catapult': 'quantum_catapult_order'}.get(mode)
    if key is None:
        return None
    order = optional_section(observation.get('current_order', ''), key)
    scalars = _surface(order)
    identifier = integer_scalar(scalars, 'order_id')
    destination = (coordinate_origin(order, 'coordinate') if mode == 'ordinary' else
                   integer_scalar(scalars, 'system' if mode == 'jump' else 'actual_target'))
    if identifier is None or destination in (None, 0xFFFFFFFF):
        return None
    if mode != 'catapult' and destination != target['destination_system_id']:
        return None
    return {'order_id': identifier, 'actual_destination_system_id': destination, 'mode': mode}


def movement_outcome(target, before, installed, current):
    """Evaluate evidence in an already checked process/world/actor observation window."""
    pending = {'state': 'pending', 'verified': False}
    if any(row.get('fleet_id') != target['fleet_id'] for row in (before, installed, current)):
        return {**pending, 'reason': 'fleet_identity_mismatch'}
    binding = installed_order(target, installed)
    if binding is None:
        return {**pending, 'reason': 'installed_order_not_observed'}
    prior = installed_order(target, before)
    if prior is not None and prior['order_id'] == binding['order_id']:
        return {**pending, 'reason': 'new_order_identity_not_observed'}
    if current.get('present') is not True:
        return {'state': 'failed', 'verified': False, 'reason': 'fleet_absent_from_complete_saved_state'}
    if current.get('mia_from_system_id') is not None:
        return {**pending, 'reason': 'fleet_missing_in_action'}
    order = current.get('current_order', '')
    if order.strip():
        if installed_order(target, current) != binding:
            return {'state': 'failed', 'verified': False, 'reason': 'installed_order_replaced'}
        return {**pending, 'reason': 'movement_order_active', **binding}
    actual = (current.get('movement') or {}).get('current_system_id')
    if actual != binding['actual_destination_system_id']:
        return {'state': 'failed', 'verified': False, 'reason': 'order_cleared_away_from_destination',
                'actual_system_id': actual, **binding}
    origin = (before.get('movement') or {}).get('current_system_id')
    if origin is None or origin == actual:
        return {**pending, 'reason': 'no_observed_system_transition'}
    return {'state': 'verified', 'verified': True, 'reason': 'installed_order_completed_at_native_destination',
            'requested_destination_system_id': target['destination_system_id'],
            'actual_system_id': actual, 'requested_destination_reached': actual == target['destination_system_id'],
            **binding}
