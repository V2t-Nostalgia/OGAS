"""Player job priorities and workforce changes, using exact owned save references."""
from decimal import Decimal

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import owned_colony_planet
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .save_reconciliation import _evidence

ACTIONS = ('prioritize_job', 'change_job_workforce_limit', 'change_job_automated_workforce_limit')
FIELDS = {'change_job_workforce_limit': 'workforce_limit',
          'change_job_automated_workforce_limit': 'automated_workforce_limit'}
SCALE = 100000


def parameters(action):
    result = [NativeRuntimeParameter(name='colony_id', parameter_type='uint32', required=True,
                                   minimum=0, maximum=0xFFFFFFFE, description='Owned colony')]
    if action == 'prioritize_job':
        result.append(NativeRuntimeParameter(name='job_type', parameter_type='string', required=True,
                                            maximum_length=160, description='Job type to prioritize'))
    elif action in FIELDS:
        result.extend((NativeRuntimeParameter(name='job_id', parameter_type='uint32', required=True,
                                              minimum=0, maximum=0xFFFFFFFE, description='Exact job'),
                       NativeRuntimeParameter(name='delta', parameter_type='int64', required=True,
                                              minimum=-92233720368547, maximum=92233720368547,
                                              description='Change in workforce units')))
    else:
        raise ValueError('job_governance_action_unsupported')
    return tuple(result)


def target_for(action, target):
    from .action_registry import builtin_action_registry
    if action not in ACTIONS:
        raise ValueError('job_governance_action_unsupported')
    return builtin_action_registry().get(action).validate_target(target).model_dump(mode='json')


def measure(index, owner, colony_id):
    carrier = owned_colony_planet(index, owner, colony_id)
    if carrier is None:
        return None
    colony = dict(parse_clausewitz(index.numeric_map('colony')[colony_id]))
    jobs = index.optional_numeric_map('pop_jobs')
    selected = {}
    for key, reference in colony.get('pop_jobs', ()):
        if key != '__value__' or not str(reference).isdecimal():
            continue
        job_id = int(reference)
        block = dict(parse_clausewitz(jobs.get(job_id, '')))
        if str(block.get('planet')) != str(colony_id):
            continue
        row = {'job_id': job_id, 'job_type': block.get('type')}
        for field in ('workforce_limit', 'automated_workforce_limit', 'max_workforce'):
            value = block.get(field)
            row[field] = str(Decimal(value)) if isinstance(value, str) else None
        selected[str(job_id)] = row
    favorites = colony.get('favorite_jobs', ())
    return {'colony_id': colony_id, 'planet_id': carrier[0], 'jobs': selected,
            'favorite_jobs': [{'category': k, 'job_type': v} for k, v in favorites]}


def eligible(action, target, state):
    if state is None:
        return False
    if action == 'prioritize_job':
        return (any(row['job_type'] == target['job_type'] and row['max_workforce'] is not None
                    and Decimal(row['max_workforce']) > 0 for row in state['jobs'].values())
                and not any(row['job_type'] == target['job_type'] for row in state['favorite_jobs']))
    row = state['jobs'].get(str(target['job_id']))
    field = FIELDS[action]
    if row is None or row[field] is None:
        return False
    current = Decimal(row[field])
    if action == 'change_job_automated_workforce_limit':
        # Its engine clamp uses a separate live capacity, not max_workforce.
        # Saved candidates supply scope/amount; the current quote qualifies it.
        desired = current + target['delta']
        return current >= 0 and 0 <= desired * SCALE <= 9223372036854775807
    if row['max_workforce'] is None:
        return False
    maximum = Decimal(row['max_workforce'])
    return current >= 0 and maximum > 0 and 0 <= current + target['delta'] <= maximum


def current_quote_error(action, validation):
    if action not in FIELDS:
        return None
    state = validation.native_cost_state
    if not state or state.get('schema') != 'ogas.job_workforce_quote.v1':
        return 'job_workforce_capacity_unavailable'
    fixed = state.get('native_fixed', {})
    if (fixed.get('scale') != SCALE or
            any(type(fixed.get(key)) is not int for key in
                ('capacity_fixed', 'current_limit_fixed', 'requested_limit_fixed'))):
        return 'job_workforce_capacity_unavailable'
    return (None if 0 <= fixed['requested_limit_fixed'] <= fixed['capacity_fixed']
            else 'job_workforce_capacity_exceeded')


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None,
               where=None, resource_key=None):
    from .action_registry import builtin_action_registry
    if action not in ACTIONS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP or lots != 1:
        raise ValueError('job_governance_candidate_request_unsupported')
    if resource_key is not None:
        raise ValueError('job_monthly_resource_impact_unknown')
    where = validate_where(builtin_action_registry().get(action), where)
    wanted = target_for(action, target) if target is not None else None
    rows = []
    if saved.same_version:
        for colony in saved.snapshot.index.numeric_map('colony'):
            if wanted and wanted['colony_id'] != colony:
                continue
            state = measure(saved.snapshot.index, saved.actor, colony)
            if state is None:
                continue
            if wanted:
                probes = [wanted]
            elif action == 'prioritize_job':
                probes = [{'colony_id': colony, 'job_type': kind} for kind in
                          sorted({r['job_type'] for r in state['jobs'].values() if r['job_type']})
                          if definition_key is None or kind == definition_key]
            else:
                if definition_key is not None:
                    raise ValueError('workforce_change_definition_filter_unsupported')
                probes = []
                for r in state['jobs'].values():
                    deltas = [-100, 100]
                    if action == 'change_job_automated_workforce_limit' and r[FIELDS[action]] is not None:
                        current = Decimal(r[FIELDS[action]])
                        if current > 0 and current == current.to_integral_value() and -int(current) not in deltas:
                            deltas.append(-int(current))
                    probes.extend({'colony_id': colony, 'job_id': r['job_id'], 'delta': delta}
                                  for delta in deltas)
            for probe in probes:
                selected = target_for(action, probe)
                if matches_where(selected, where) and eligible(action, selected, state):
                    rows.append({'parameters': selected, 'evidence': {
                        'current_native_validation_required': True, 'source': 'owned_colony_pop_jobs',
                        'quantity_unit': 'workforce', 'monthly_resource_impact_status': 'unknown'}})
                    if len(rows) > limit:
                        return {'candidates': rows[:limit], 'truncated': True}
    return {'candidates': rows, 'truncated': False}


def bindings(action, target, owner, index, catalog=None):
    target = target_for(action, target)
    state = measure(index, owner, target['colony_id'])
    if not eligible(action, target, state):
        raise ValueError('job_target_not_currently_owned_or_feasible')
    country = NativeProbeBinding(field='country', storage_kind='ref', reference_type='CCountry', value=owner)
    if action == 'prioritize_job':
        return (country, NativeProbeBinding(field='colony', storage_kind='ref', reference_type='CColony', value=target['colony_id']),
                NativeProbeBinding(field='job', storage_kind='definition_pointer', reference_type='', value=0, text_value=target['job_type']))
    # The UI command stores an absolute limit, despite its "change" token.
    # Execute clamps amount to the job capacity; a negative delta sent directly
    # therefore becomes zero (retained actual-game case t378a02).
    current = Decimal(state['jobs'][str(target['job_id'])][FIELDS[action]])
    # t378a04 confirms amount=100 saves as 0.001 workforce units.
    amount = int((current + target['delta']) * SCALE)
    return (country, NativeProbeBinding(field='job', storage_kind='ref', reference_type='CPopJob', value=target['job_id']),
            NativeProbeBinding(field='amount', storage_kind='i64', reference_type='', value=amount))


def basis(action, target, owner, saved, **proof):
    target = target_for(action, target)
    state = measure(saved.snapshot.index, owner, target['colony_id'])
    if not eligible(action, target, state):
        raise ValueError('job_effect_basis_not_owned_or_feasible')
    return {'owner': owner, 'target': target, 'before': state, 'quantity_unit': 'workforce'}


def read_effect(action, target, owner, save, posted):
    target = target_for(action, target)
    proof = posted.get('department_effect_basis') or {}
    before = proof.get('before')
    after = measure(save.get("index") or WorldStateIndex(save["gamestate"]), owner, target['colony_id'])
    dates = game_date_parts(posted['game_date']), game_date_parts(save['date'])
    valid = (before is not None and after is not None and proof.get('owner') == owner
             and proof.get('target') == target and before['planet_id'] == after['planet_id']
             and all(dates) and dates[1] >= dates[0])
    observed = {'before': before, 'after': after}
    verified = None
    if valid and action == 'prioritize_job':
        verified = True if (not any(r['job_type'] == target['job_type'] for r in before['favorite_jobs'])
                            and any(r['job_type'] == target['job_type'] for r in after['favorite_jobs'])) else None
    elif valid:
        field = FIELDS[action]
        left = before['jobs'].get(str(target['job_id']))
        right = after['jobs'].get(str(target['job_id']))
        verified = True if (left and right and left['job_type'] == right['job_type']
                            and left[field] is not None and right[field] is not None
                            and Decimal(right[field]) == Decimal(left[field]) + target['delta']) else None
    return _evidence(save, posted, target, observed, verified,
                     'owned_colony_job_rule_changed' if verified else 'job_rule_change_unconfirmed')
