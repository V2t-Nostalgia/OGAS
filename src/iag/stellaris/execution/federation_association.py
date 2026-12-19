"""Candidates and save receipts for federation association, scoped to the bound actor."""
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import direct_bare_scalar
from iag.stellaris.state.state_index import WorldStateIndex

from .native_runtime import NativeProbeBinding
from .player_diplomacy_receipts import _queue, relation
from .queued_galactic_stance import _refs
from .save_reconciliation import _evidence


OPERATIONS = {
    'request_association': 'action_ask_for_federation_association_status',
    'offer_association': 'action_offer_federation_association_status',
    'revoke_association': 'action_revoke_federation_association_status',
    'end_association': 'action_end_federation_association_status',
}
OUTSIDER_ACTS = {'request_association', 'end_association'}
ASSOCIATION_ENDS = {'revoke_association', 'end_association'}


def _facts(index, owner, target):
    counterpart = target['target_country_id']
    operation = target['operation']
    countries = index.optional_numeric_map('country')
    raw = index.optional_numeric_map('federation').get(target['federation_id'])
    if not raw or counterpart == owner or owner not in countries or counterpart not in countries:
        return None
    federation = dict(parse_clausewitz(raw))
    observer, associate = ((counterpart, owner) if operation in OUTSIDER_ACTS else (owner, counterpart))
    members = _refs(federation, 'members')
    if observer not in members or associate in members:
        return None
    contacted = relation(countries[owner], counterpart)
    if not contacted or direct_bare_scalar(contacted, 'communications') != 'yes':
        return None
    tag = OPERATIONS[operation]
    incoming = set(key for key, _ in _queue(countries[counterpart], 'incoming_actions', tag, owner, counterpart))
    voting = {key for key, row in _queue(countries[owner], 'proposed_actions', tag, owner, counterpart)
              if row.get('waiting_for_vote') == 'yes'}
    return {'associated': associate in _refs(federation, 'associates'), 'pending': sorted(incoming | voting)}


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    if target:
        from .action_registry import builtin_action_registry
        exact = builtin_action_registry().get(action).validate_target(target).model_dump(mode='json')
        state = _facts(saved.snapshot.index, saved.actor, exact)
        if state and state['associated'] == (exact['operation'] in ASSOCIATION_ENDS):
            return {'candidates': [{'parameters': exact, 'evidence': {'basis': 'scoped_save_association'}}],
                    'truncated': False}
    return {'candidates': [], 'truncated': False}


def bindings(action, target, owner, index, catalog=None):
    state = _facts(index, owner, target)
    if not state or state['associated'] != (target['operation'] in ASSOCIATION_ENDS):
        raise ValueError('The selected empire and federation do not match the current association state.')
    return (NativeProbeBinding(field='action', storage_kind='diplomatic_proposal', reference_type='', value=0,
                               text_value=f"{OPERATIONS[target['operation']]}.{target['target_country_id']}"),)


def effect_basis(action, target, owner, saved, **proof):
    return {**proof, 'target': target, 'owner': owner, 'before': _facts(saved.snapshot.index, owner, target)}


def read_effect(action, target, owner, save, posted):
    basis = posted.get('department_effect_basis') or {}
    before = basis.get('before') if (basis.get('owner'), basis.get('target')) == (owner, target) else None
    after = _facts(save.get("index") or WorldStateIndex(save["gamestate"]), owner, target)
    stage = 'unconfirmed'
    if before and after:
        if before['associated'] != after['associated'] == (target['operation'] not in ASSOCIATION_ENDS):
            stage = 'association_changed'
        elif set(after['pending']) - set(before['pending']):
            stage = 'association_proposal_observed'
    evidence = _evidence(save, posted, target, {'before': before, 'after': after},
                         True if stage != 'unconfirmed' else None, stage)
    if evidence['verified']:
        evidence['effect_stage'] = stage
    return evidence
