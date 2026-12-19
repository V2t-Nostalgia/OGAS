"""Fleet-manager offline slices. Parent registers the normal Broker/Native path."""
from types import SimpleNamespace
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .save_reconciliation import _evidence
from .fleet_manager_t378_targets import TARGET_MODELS
from .fleet_manager_t378_state import state, owned_ship, composition, quotas, identity_digest

COMMANDS = {
    'set_home_base': 'set_home_base_command',
    'create_fleet': 'create_fleet_command',
    'transfer_ships': 'move_ships_to_fleet_command',
    'disband_fleet': 'disband_fleets_command',
    'overwrite_fleet_template': 'overwrite_fleet_template_command',
    'split_fleet_template': 'split_fleet_template_command',
}
BASIS_SCHEMA = 'ogas.fleet_manager_basis.t378.v1'

def target_for(action, target):
    return TARGET_MODELS[action].model_validate(target).model_dump(mode='json')

def eligible(action, target, observed):
    if observed is None:
        return False
    fleets, templates = observed['fleets'], observed['templates']
    if action == 'set_home_base':
        return str(target['template_id']) in templates and str(target['starbase_id']) in observed['starbases']
    if action == 'create_fleet':
        return owned_ship(observed, target['ship_id'])
    if action == 'transfer_ships':
        return str(target['fleet_id']) in fleets and all(owned_ship(observed, i) for i in target['ship_ids'])
    if action == 'disband_fleet':
        return str(target['fleet_id']) in fleets
    template = templates.get(str(target['template_id']))
    if template is None:
        return False
    if action == 'overwrite_fleet_template':
        fleet = fleets.get(str(template['fleet_id']))
        return fleet is not None and composition(fleet) is not None
    return action == 'split_fleet_template' and quotas(template) is not None

def _actor(saved, owner):
    if not saved.same_version or saved.actor != owner or saved.visible['country_id'] != owner:
        raise ValueError('fleet_manager_snapshot_actor_or_version_mismatch')

def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None,
               where=None, resource_key=None):
    if action not in COMMANDS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP or lots != 1:
        raise ValueError('fleet_manager_candidate_request_unsupported')
    if definition_key is not None or resource_key is not None:
        raise ValueError('fleet_manager_candidate_filter_unsupported')
    wanted = target_for(action, target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=TARGET_MODELS[action]), where)
    rows = []
    if saved.same_version:
        _actor(saved, saved.actor)
        observed = state(saved.snapshot.index, saved.actor)
        probes = [wanted] if wanted is not None else []
        if observed is not None and wanted is None:
            if action == 'create_fleet':
                probes = [{'ship_id': int(i)} for i in observed['ship_memberships']]
            elif action == 'disband_fleet':
                probes = [{'fleet_id': int(i)} for i in observed['fleets']]
            elif action in ('overwrite_fleet_template', 'split_fleet_template'):
                probes = [{'template_id': int(i)} for i in observed['templates']]
            # Destination and selected ship set are explicit player intent.
        for selected in probes:
            if matches_where(selected, where) and eligible(action, selected, observed):
                rows.append({'parameters': selected, 'evidence': {
                    'source': 'actor_owned_save_fleet_manager',
                    'one_time_cost_status': 'unknown',
                    'cost_unknown_reason': 'current_native_quote_required'}})
            if len(rows) > limit:
                break
    return {'schema': 'saved_department_candidates.v1', 'action_type': action,
            'status': 'observed' if saved.same_version else 'rules_version_mismatch',
            'snapshot_id': saved.visible['snapshot_id'], 'game_date': saved.visible['game_date'],
            'authority': 'saved_candidate_requires_current_native_validation',
            'candidates': rows[:limit], 'truncated': len(rows) > limit, 'already_in_effect': []}

def bindings(action, target, owner, index, catalog=None):
    selected = target_for(action, target)
    if not eligible(action, selected, state(index, owner)):
        raise ValueError('fleet_manager_target_not_owned_or_unobserved')
    def ref(field, cls, value):
        return NativeProbeBinding(field=field, storage_kind='ref', reference_type=cls, value=value)
    result = []
    if action == 'create_fleet':
        return (ref('ship', 'CShip', selected['ship_id']),)
    if action == 'set_home_base':
        return (ref('owner', 'CCountry', owner), ref('template', 'CFleetTemplate', selected['template_id']),
                ref('orbitable.starbase', 'CStarbase', selected['starbase_id']),
                NativeProbeBinding(field='is_human_request', storage_kind='bool', reference_type='', value=1))
    result.append(ref('country', 'CCountry', owner))
    if action == 'transfer_ships':
        result.extend((ref('fleet', 'CFleet', selected['fleet_id']),
                       NativeProbeBinding(field='ships', storage_kind='reference_array', reference_type='CShip',
                                          value=0, reference_ids=tuple(selected['ship_ids']))))
        # name and select retain the engine factory's empty/false defaults.
    elif action == 'disband_fleet':
        result.append(NativeProbeBinding(field='fleet', storage_kind='reference_array', reference_type='CFleet',
                                        value=0, reference_ids=(selected['fleet_id'],)))
    else:
        result.append(ref('fleet_template', 'CFleetTemplate', selected['template_id']))
    return tuple(result)

def parameters(action):
    result = []
    for name in TARGET_MODELS[action].model_fields:
        if name == 'ship_ids':
            result.append(NativeRuntimeParameter(name=name, description='Exact selected owned ships',
                                                 type='uint32_array', required=True, maximum_items=16))
        else:
            result.append(NativeRuntimeParameter(name=name, description='Exact owned '+name,
                                                 type='uint32', required=True, minimum=0, maximum=0xFFFFFFFE))
    return tuple(result)

def basis(action, target, owner, saved, **proof):
    selected = target_for(action, target)
    _actor(saved, owner)
    before = state(saved.snapshot.index, owner)
    if not eligible(action, selected, before):
        raise ValueError('fleet_manager_target_not_owned_or_unobserved')
    return {**proof, 'schema': BASIS_SCHEMA, 'action_type': action, 'owner': owner, 'target': selected,
            'before': before, 'snapshot_id': saved.visible['snapshot_id'], 'game_date': saved.visible['game_date']}

def transition(action, target, before, after):
    if after is None:
        return None
    if action == 'disband_fleet':
        return (target['fleet_id'] not in after['owned_fleet_ids']
                or target['fleet_id'] in after['killed_owned_fleet_ids'])
    if action == 'set_home_base':
        template = after['templates'].get(str(target['template_id']))
        return template is not None and template['home_starbase_id'] == target['starbase_id']
    if action == 'transfer_ships':
        return all(after['ship_memberships'].get(str(i)) == [target['fleet_id']] for i in target['ship_ids'])
    if action == 'create_fleet':
        ids = after['ship_memberships'].get(str(target['ship_id']), ())
        return len(ids) == 1 and identity_digest('fleet',ids[0]) not in before['seen_fleet_id_hashes']
    if action == 'overwrite_fleet_template':
        template = after['templates'].get(str(target['template_id']))
        old = before['templates'][str(target['template_id'])]
        expected = composition(before['fleets'][str(old['fleet_id'])])
        return template is not None and quotas(template) == expected
    # Exact split count transformation is supplied by the composition slice.
    return None

def read_effect(action, target, owner, save, posted):
    selected = target_for(action, target)
    proof = posted.get('department_effect_basis') or {}
    before = proof.get('before')
    post_date, save_date = game_date_parts(posted['game_date']), game_date_parts(save['date'])
    valid = (proof.get('schema') == BASIS_SCHEMA and proof.get('owner') == owner
             and proof.get('action_type') == action and proof.get('target') == selected
             and proof.get('snapshot_id') and proof.get('game_date') == posted['game_date']
             and post_date and save_date and save_date >= post_date)
    after = state(save.get("index") or WorldStateIndex(save["gamestate"]), owner) if valid else None
    matched = transition(action, selected, before, after) if valid and eligible(action, selected, before) else None
    verified = True if matched is True else None
    return _evidence(save, posted, selected, {'before': before, 'after': after}, verified,
                     'declared_fleet_manager_effect_observed' if verified else 'fleet_manager_effect_unconfirmed')
