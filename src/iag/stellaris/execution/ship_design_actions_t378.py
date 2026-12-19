"""Own-catalog ship-design candidates, typed bindings and save receipts (T378).

No game calls. These hooks use the existing Native/Broker path when the parent
registers them. A retired design may remain in the global object database.
"""
from __future__ import annotations
from types import SimpleNamespace

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import (
    direct_bare_scalar, integer_values, optional_section, owned_fleet_ids,
)
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .save_reconciliation import _evidence
from .ship_design_targets_t378 import PLAYER_SHIP_OWNER_TYPE, TARGET_MODELS

COMMANDS = {'delete_ship_design': 'remove_ship_design',
            'configure_auto_ship_design': 'auto_ship_design_command',
            'set_ship_design_upgrade_target': 'set_ship_design_upgrade_command'}
BASIS_SCHEMA = 'ogas.ship_design_basis.t378.v1'

def target_for(action, target):
    return TARGET_MODELS[action].model_validate(target).model_dump(mode='json')

def _one(entries, key):
    values = [v for k, v in entries if k == key]
    return values[0] if len(values) == 1 else None

def catalog_state(index, owner):
    """Read only actor's direct collection; absent/ambiguous scopes are unknown."""
    country = index.optional_numeric_map('country').get(owner)
    if country is None:
        return None
    collection = _one(parse_clausewitz(country), 'ship_design_collection')
    if not isinstance(collection, list):
        return None
    raw_ids = _one(collection, 'ship_design')
    ids = None
    if isinstance(raw_ids, list) and all(k == '__value__' and isinstance(v, str)
                                      and v.isdecimal() and int(v) < 0xFFFFFFFF for k, v in raw_ids):
        ids = sorted({int(v) for _, v in raw_ids})
    flags = [value for key, value in collection if key == 'auto_gen_design']
    # The 4.6.2 collection writer omits this field when its flag is true.
    # ship_design_serialization_t378.py recovers the token + conditional writer
    # from our PE. An absent collection or duplicate field remains unobserved.
    enabled = True if not flags else {'yes': True, 'no': False}.get(flags[0]) if len(flags) == 1 else None
    return {'design_ids': ids, 'automatic_design_enabled': enabled}

def _ship_rows(index, owner):
    country = index.optional_numeric_map('country').get(owner)
    if country is None:
        return {}
    fleets = index.optional_numeric_map('fleet')
    ships = index.optional_numeric_map('ships')
    rows = {}
    for fleet_id in owned_fleet_ids(country):
        fleet = fleets.get(fleet_id)
        if fleet is None or direct_bare_scalar(fleet, 'killed') == 'yes':
            continue
        for ship_id in integer_values(fleet, 'ships'):
            ship = ships.get(ship_id)
            if ship is None or direct_bare_scalar(ship, 'killed') == 'yes':
                continue
            implementation = parse_clausewitz(optional_section(ship, 'ship_design_implementation'))
            row = {}
            for key in ('design', 'upgrade'):
                value = _one(implementation, key)
                row[key] = int(value) if isinstance(value, str) and value.isdecimal() else None
            rows[str(ship_id)] = row
    return rows

def measure(action, owner, index, target=None):
    state = catalog_state(index, owner)
    if state is not None and action == 'set_ship_design_upgrade_target':
        ships = _ship_rows(index, owner)
        state['ships'] = {str(i): ships.get(str(i)) for i in target['ship_ids']} if target else ships
    return state

def _eligible(action, target, state):
    if state is None:
        return False
    if action == 'configure_auto_ship_design':
        return state['automatic_design_enabled'] is not None
    if state['design_ids'] is None or target['design_id'] not in state['design_ids']:
        return False
    if action == 'set_ship_design_upgrade_target':
        return all(state['ships'].get(str(i)) is not None
                   and state['ships'][str(i)]['design'] != target['design_id']
                   and state['ships'][str(i)]['upgrade'] != target['design_id']
                   for i in target['ship_ids'])
    return True

def _snapshot_actor(saved, owner):
    if saved.actor != owner or saved.visible['country_id'] != owner or not saved.same_version:
        raise ValueError('ship_design_snapshot_actor_or_version_mismatch')

def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None,
               where=None, resource_key=None):
    if action not in COMMANDS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP or lots != 1:
        raise ValueError('ship_design_candidate_request_unsupported')
    if definition_key is not None or resource_key is not None:
        raise ValueError('ship_design_candidate_filter_unsupported')
    wanted = target_for(action, target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=TARGET_MODELS[action]), where)
    rows, already = [], []
    state = None
    if saved.same_version:
        owner = saved.actor
        _snapshot_actor(saved, owner)
        state = measure(action, owner, saved.snapshot.index, wanted)
        if wanted is not None:
            probes = [wanted]
        elif action == 'configure_auto_ship_design':
            probes = [{'enabled': flag} for flag in (False, True)]
        elif action == 'delete_ship_design':
            probes = [{'design_id': i} for i in (state or {}).get('design_ids') or ()]
        else:
            # Batch selection is an explicit player intent. Do not invent a fleet
            # composition or choose upgrade designs for unrelated ships.
            probes = []
        for selected in probes:
            if not matches_where(selected, where) or not _eligible(action, selected, state):
                continue
            if action == 'configure_auto_ship_design' and state['automatic_design_enabled'] == selected['enabled']:
                already.append(selected)
                continue
            rows.append({'parameters': selected, 'evidence': {
                'ownership_source': 'country.ship_design_collection',
                'one_time_cost_status': 'unknown',
            }})
            if len(rows) > limit:
                break
    return {'schema': 'saved_department_candidates.v1', 'action_type': action,
            'status': 'observed' if saved.same_version else 'rules_version_mismatch',
            'snapshot_id': saved.visible['snapshot_id'], 'game_date': saved.visible['game_date'],
            'authority': 'saved_candidate_requires_current_native_validation',
            'candidates': rows[:limit], 'truncated': len(rows) > limit, 'already_in_effect': already}

def bindings(action, target, owner, index, catalog=None):
    selected = target_for(action, target)
    if not _eligible(action, selected, measure(action, owner, index, selected)):
        raise ValueError('ship_design_target_not_owned_or_unobserved')
    result = []
    if action != 'set_ship_design_upgrade_target':
        result.append(NativeProbeBinding(field='country', storage_kind='ref', reference_type='CCountry', value=owner))
    if action == 'configure_auto_ship_design':
        result.extend((NativeProbeBinding(field='setting', storage_kind='bool', reference_type='', value=int(selected['enabled'])),
                       NativeProbeBinding(field='ship_owner_type', storage_kind='i32', reference_type='', value=PLAYER_SHIP_OWNER_TYPE)))
    else:
        result.append(NativeProbeBinding(field='design', storage_kind='ref', reference_type='CShipDesign', value=selected['design_id']))
        if action == 'set_ship_design_upgrade_target':
            result.append(NativeProbeBinding(field='ships', storage_kind='reference_array', reference_type='CShip', value=0,
                                            reference_ids=tuple(selected['ship_ids'])))
    return tuple(result)

def parameters(action):
    if action == 'configure_auto_ship_design':
        return (NativeRuntimeParameter(name='enabled', description='Desired automatic design setting', type='boolean', required=True),)
    result = [NativeRuntimeParameter(name='design_id', description='Exact actor catalog design', type='uint32',
                                     minimum=0, maximum=0xFFFFFFFE, required=True)]
    if action == 'set_ship_design_upgrade_target':
        result.append(NativeRuntimeParameter(name='ship_ids', description='Exact owned ships', type='uint32_array',
                                              maximum_items=16, required=True))
    elif action != 'delete_ship_design':
        raise ValueError('ship_design_action_unsupported')
    return tuple(result)

def basis(action, target, owner, saved, **proof):
    selected = target_for(action, target)
    _snapshot_actor(saved, owner)
    before = measure(action, owner, saved.snapshot.index, selected)
    if not _eligible(action, selected, before):
        raise ValueError('ship_design_target_not_owned_or_unobserved')
    return {**proof, 'schema': BASIS_SCHEMA, 'action_type': action, 'owner': owner,
            'target': selected, 'before': before, 'snapshot_id': saved.visible['snapshot_id'],
            'game_date': saved.visible['game_date']}

def read_effect(action, target, owner, save, posted):
    selected = target_for(action, target)
    proof = posted.get('department_effect_basis') or {}
    before = proof.get('before')
    post_date, save_date = game_date_parts(posted['game_date']), game_date_parts(save['date'])
    valid = (proof.get('schema') == BASIS_SCHEMA and proof.get('owner') == owner
             and proof.get('action_type') == action and proof.get('target') == selected
             and proof.get('snapshot_id') and proof.get('game_date') == posted['game_date']
             and post_date and save_date and save_date >= post_date)
    after = measure(action, owner, save.get("index") or WorldStateIndex(save["gamestate"]), selected) if valid else None
    verified, reason = None, 'ship_design_effect_evidence_incomplete'
    if valid and _eligible(action, selected, before) and after is not None:
        if action == 'delete_ship_design':
            if after['design_ids'] is not None and selected['design_id'] not in after['design_ids']:
                verified, reason = True, 'exact_design_left_actor_catalog'
        elif action == 'configure_auto_ship_design':
            if after['automatic_design_enabled'] is selected['enabled']:
                verified, reason = True, 'requested_actor_auto_design_flag_observed'
        elif all((after['ships'].get(str(i)) or {}).get('upgrade') == selected['design_id'] for i in selected['ship_ids']):
            verified, reason = True, 'requested_exact_ship_upgrade_targets_observed'
        if verified is None:
            reason = 'ship_design_effect_unconfirmed'
    return _evidence(save, posted, selected, {'before': before, 'after': after}, verified, reason)
