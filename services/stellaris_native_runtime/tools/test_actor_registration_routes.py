"""Acquisition routes share actor evidence without reusing native validity."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from headless_validation import Validator
from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider
from test_actor_registration import actor_fixture


def registration_fixture(tmp_path):
    store, sdk, row, snapshot = actor_fixture(tmp_path)
    validator = Validator.__new__(Validator)
    validator.store, validator.sdk = store, sdk
    store.relation_schema = Mock(return_value=SimpleNamespace(sha256='a'*64))
    provider = Mock()
    provider.actor_binding.return_value = 'command_parameter_or_object_country'
    provider.actor_types.return_value = ('CFleet','CShip')
    provider._frozen_frame = PhaseTwoCapabilityProvider._frozen_frame
    provider._capture_revision.return_value = (1,2,3)
    provider.day_candidate_snapshot.return_value = snapshot
    provider.binding_actor_snapshot.side_effect = lambda bindings, current, *args, **kwargs: current
    validator.provider = provider
    operator = Mock()
    operator.status.return_value = dict(world_identity=99,instance_id=8,game_date=130,
        post_invocations=0,paused=True)
    return validator, operator, row, snapshot


@pytest.mark.parametrize('change', ['date','post','world','capture','schema'])
def test_actor_graph_batch_cache_expires_on_every_state_boundary(tmp_path, change):
    validator, operator, row, snapshot = registration_fixture(tmp_path)
    cache = {}
    first = validator.registration_context(operator,row,actor=0,cache=cache)
    second = validator.registration_context(operator,row,actor=0,cache=cache)
    assert first['actor_snapshot'] is snapshot and second['actor_snapshot'] is snapshot
    assert validator.provider.day_candidate_snapshot.call_count==1
    assert validator.provider.day_candidate_snapshot.call_args.kwargs=={'role_types':{'CFleet','CShip'}}
    field = {'date':'game_date','post':'post_invocations','world':'world_identity'}.get(change)
    if field:
        operator.status.return_value[field] += 1
    elif change=='capture':
        validator.provider._capture_revision.return_value = (1,4,5)
    else:
        validator.store.relation_schema.return_value = SimpleNamespace(sha256='b'*64)
    validator.registration_context(operator,row,actor=0,cache=cache)
    assert validator.provider.day_candidate_snapshot.call_count==2 and len(cache)==2
    validator.provider.client.submit_recovered_command.assert_not_called()


def test_actor_graph_crossing_a_native_post_never_enters_cache(tmp_path):
    validator, operator, row, _ = registration_fixture(tmp_path)
    before = operator.status.return_value
    operator.status.side_effect = [before,dict(before,post_invocations=1)]
    cache = {}
    with pytest.raises(ValueError,match='actor_graph_frame_changed'):
        validator.registration_context(operator,row,actor=0,cache=cache)
    assert not cache


def test_simple_explicit_country_does_not_force_a_new_graph(tmp_path):
    validator, operator, row, _ = registration_fixture(tmp_path)
    row = dict(row,bindings=[dict(field='country',storage_kind='ref',reference_type='CCountry',value=0)])
    options = validator.registration_context(operator,row,actor=0)
    assert 'actor_snapshot' not in options
    validator.provider.day_candidate_snapshot.assert_not_called()


def test_native_constructor_retains_its_qualified_producer_actor(tmp_path):
    validator, operator, row, _ = registration_fixture(tmp_path)
    options = validator.registration_context(operator,dict(row,construction_source='native_typed_constructor'),actor=0)
    assert 'actor_snapshot' not in options
    validator.provider.day_candidate_snapshot.assert_not_called()


def test_catalog_and_natural_route_registration_share_the_context_adapter():
    import ast
    import inspect
    import textwrap
    for method in (Validator.discover_catalog,Validator.discover_generic):
        tree = ast.parse(textwrap.dedent(inspect.getsource(method)))
        assert any(isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute)
                   and node.func.attr=='registration_context' for node in ast.walk(tree))
        calls = [node for node in ast.walk(tree) if isinstance(node,ast.Call)
                 and isinstance(node.func,ast.Name) and node.func.id=='register_candidate']
        assert calls
        assert all(any(keyword.arg is None and isinstance(keyword.value,ast.Name)
                       and keyword.value.id=='registration' for keyword in call.keywords) for call in calls)
