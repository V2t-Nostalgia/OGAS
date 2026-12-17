from types import SimpleNamespace

import pytest

from iag.stellaris.execution import job_governance as jobs
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
from iag.stellaris.state.state_index import WorldStateIndex


def world(*, owner=0, workforce='200', automated='199', favorite='', unrelated='1'):
    return '''country=
{
\t0={capital=12}
}
planets=
{
\tplanet=
\t{
\t\t12={owner=%s colony=33}
\t}
}
colony=
{
\t33=
\t{
\t\tcarrier={type=planet reference=12}
\t\tpop_jobs={16778553}
\t\tfavorite_jobs={%s}
\t}
}
pop_jobs=
{
\t16778553={type="healthcare" workforce_limit=%s automated_workforce_limit=%s max_workforce=200 planet=33}
}
unrelated=%s
''' % (owner, favorite, workforce, automated, unrelated)


def snapshot(text=None):
    return SimpleNamespace(actor=0, same_version=True,
                           snapshot=SimpleNamespace(index=WorldStateIndex(text or world())),
                           visible={'country_id': 0, 'snapshot_id': 'a'*64, 'game_date': '2262.02.14'})


def observed(action, target, after, before=None):
    proof = jobs.basis(action, target, 0, snapshot(before))
    return jobs.read_effect(action, target, 0,
        {'gamestate': after, 'date': '2262.02.14', 'name': 'after.sav', 'sha256': 'b'*64},
        {'department_effect_basis': proof, 'game_date': '2262.02.14'})


@pytest.mark.parametrize('action', jobs.ACTIONS)
def test_table_drives_backend_identity_parameters_and_closed_default(action):
    row = PRODUCT_ACTIONS[action]
    assert row.default_enabled is False and row.managed_migrated is True
    module = 'player_parameter_branches_t378_jobs' if action == 'prioritize_job' else 'job_governance'
    assert row.parameters.endswith(module + ':parameters')
    assert jobs.parameters(action)[0].name == 'colony_id'


@pytest.mark.parametrize('action,field,new', [
    ('change_job_workforce_limit', 'workforce_limit', '100'),
    ('change_job_automated_workforce_limit', 'automated_workforce_limit', '99'),
])
def test_delta_binds_the_absolute_workforce_quantity(action, field, new):
    target = {'colony_id': 33, 'job_id': 16778553, 'delta': -100}
    current = snapshot()
    assert jobs.candidates(action, current, target=target)['candidates'][0]['parameters'] == target
    bindings = jobs.bindings(action, target, 0, current.snapshot.index)
    assert [(b.field, b.value) for b in bindings] == [
        ('country', 0), ('job', 16778553), ('amount', int(new) * 100000)]
    after = world(**({'workforce': new} if field == 'workforce_limit' else {'automated': new}), unrelated='900')
    assert observed(action, target, after)['verified'] is True
    assert observed(action, target, world())['verified'] is None
    # Real t378a02 sent the signed delta as amount; the engine clamped it to
    # zero. That result must remain a failed requested change.
    zero = world(**({'workforce': '0'} if field == 'workforce_limit' else {'automated': '0'}))
    assert observed(action, target, zero)['verified'] is None
    tiny = world(**({'workforce': '0.001'} if field == 'workforce_limit' else {'automated': '0'}))
    assert observed(action, target, tiny)['verified'] is None


def test_favorite_matches_the_declared_job_type():
    target = {'colony_id': 33, 'job_type': 'healthcare'}
    assert observed('prioritize_job', target, world(favorite='specialist="healthcare"'))['verified'] is True
    assert observed('prioritize_job', target, world(favorite='specialist="researcher"'))['verified'] is None
    assert not jobs.candidates('prioritize_job', snapshot(world(favorite='specialist="healthcare"')), target=target)['candidates']


def test_foreign_and_unlinked_job_never_offer_or_bind():
    target = {'colony_id': 33, 'job_id': 16778553, 'delta': -100}
    assert not jobs.candidates('change_job_workforce_limit', snapshot(world(owner=1)), target=target)['candidates']
    with pytest.raises(ValueError, match='owned_or_feasible'):
        jobs.bindings('change_job_workforce_limit', target, 0, snapshot(world(owner=1)).snapshot.index)
    target['job_id'] = 99
    assert not jobs.candidates('change_job_workforce_limit', snapshot(), target=target)['candidates']


@pytest.mark.parametrize('delta', [0, -300, 100])
def test_noop_or_outside_current_capacity_is_not_offered(delta):
    target = {'colony_id': 33, 'job_id': 16778553, 'delta': delta}
    if delta == 0:
        with pytest.raises(ValueError, match='nonzero'):
            jobs.candidates('change_job_workforce_limit', snapshot(), target=target)
    else:
        assert not jobs.candidates('change_job_workforce_limit', snapshot(), target=target)['candidates']


def test_automated_limit_uses_the_current_engine_capacity_not_saved_normal_capacity():
    action = 'change_job_automated_workforce_limit'
    def validation(requested, capacity=0):
        return SimpleNamespace(native_cost_state={'schema': 'ogas.job_workforce_quote.v1',
            'native_fixed': {'capacity_fixed': capacity, 'current_limit_fixed': 19900000,
                             'requested_limit_fixed': requested, 'scale': 100000}})
    # Real t378a08 requested 99 against a different automated clamp and saved 0.
    assert jobs.current_quote_error(action, validation(9900000)) == 'job_workforce_capacity_exceeded'
    assert jobs.current_quote_error(action, validation(0)) is None
    assert jobs.current_quote_error(action, validation(9900000, 20000000)) is None
    assert jobs.current_quote_error(action, SimpleNamespace(native_cost_state=None)) == 'job_workforce_capacity_unavailable'
    assert jobs.current_quote_error('prioritize_job', SimpleNamespace(native_cost_state=None)) is None
    candidates = jobs.candidates(action, snapshot())['candidates']
    assert any(row['parameters']['delta'] == -199 for row in candidates)
    assert observed(action, {'colony_id': 33, 'job_id': 16778553, 'delta': -199},
                    world(automated='0'))['verified'] is True
