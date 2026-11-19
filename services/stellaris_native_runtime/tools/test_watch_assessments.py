"""Watch aggregation regressions; synthetic responses do not establish native evidence."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import headless_validation
from headless_validation import Validator
from iag.stellaris.execution.native_capabilities import NativeCapabilityStore
from iag.stellaris.execution.native_runtime import NativeValidationNotStarted
from script_candidates.constraints import World
from test_constructor_candidates import plan_fixture, typed_result


def watch_fixture(tmp_path, monkeypatch, *, admission_gap=False, intent_allowed=True):
    document, compiled, recipe, snapshot, context, frontier, invocation, _ = plan_fixture()
    validator = Validator.__new__(Validator)
    validator.sdk, validator.catalog, validator.context = document, compiled, invocation
    validator.store = NativeCapabilityStore(tmp_path / 'store.sqlite', context)
    validator.store.put_recipe(recipe)
    validator.args = SimpleNamespace(country=0, candidates=4)
    validator.watch_frontier = frontier
    validator.watch_cache, validator.watch_domains, validator.watch_search = {}, {}, {}
    validator.watch_facts, validator.knowledge = World(), None
    validator.provider = Mock(native_suspended=False)
    validator.provider.actor_binding.return_value = 'command_parameter'
    validator.provider.actor_types.return_value = ()
    validator.provider.submission_gap.return_value = None
    validator.watch_runner = Mock()
    validator.watch_runner.intent_allowed.return_value = intent_allowed
    validator.learn_validated_recipe = Mock(return_value={'status': 'recipe_recovered'})
    validator.client = Mock(request_diagnostics=[])
    validator.watch_operator = Mock()
    frame = dict(world_identity=99, instance_id=8, game_date=130, post_invocations=0, paused=True)
    monkeypatch.setattr(headless_validation, 'ownership_and_snapshot', lambda *args, **kwargs: {})
    monkeypatch.setattr(headless_validation, 'effect_already_satisfied', lambda *args: False)
    original = headless_validation.register_candidate

    def register(*args, **kwargs):
        if len(args) > 3 and admission_gap:
            raise ValueError('fixture_actor_authority_unresolved')
        return original(*args, **kwargs)

    monkeypatch.setattr(headless_validation, 'register_candidate', register)
    plan = validator.plan_watch({'command_name': recipe.command}, tmp_path, 0,
        inputs=dict(frame=frame, snapshot=snapshot, learning_snapshot=snapshot))
    assert len(plan.requests) == 2
    responses = tuple(typed_result(document, recipe, request['bindings']).model_copy(
        update={'candidate_identity': request['candidate_identity']}) for request in plan.requests)
    return validator, plan, responses


def illegal(response):
    return response.model_copy(update={'status': 'native_invalid', 'native_is_valid': False,
                                      'reason': 'fixture_native_rejection'})


@pytest.mark.parametrize('positive_index', [0, 1])
def test_positive_admission_gap_survives_another_illegal_tuple(tmp_path, monkeypatch, positive_index):
    validator, plan, responses = watch_fixture(tmp_path, monkeypatch, admission_gap=True)
    responses = tuple(row if i == positive_index else illegal(row) for i, row in enumerate(responses))
    outcome = validator.complete_watch(plan, responses)
    assessment = outcome['assessment']
    assert assessment['status'] == 'resolver_gap'
    assert assessment['reason'] == 'fixture_actor_authority_unresolved'
    assert assessment['native_is_valid'] is True and assessment['native_is_valid_calls'] == 2
    assert len(assessment['registration_gaps']) == 1
    assert assessment['registration_gaps'][0]['request_id'] == plan.requests[positive_index]['request_id']
    assert [item['native_is_valid'] for item in assessment['validation_observations']] == [
        i == positive_index for i in range(2)]
    assert 'candidate' not in outcome and not validator.store.contracts()
    for request, response in zip(plan.requests, responses, strict=True):
        path = tmp_path / plan.command / (request['request_id'] + '-completed.json')
        assert json.loads(path.read_text()) == response.model_dump(mode='json')
    validator.client.submit_recovered_command.assert_not_called()


@pytest.mark.parametrize('positive_index', [0, 1])
def test_completed_positive_intent_is_not_relabelled_gameplay_illegal(tmp_path, monkeypatch, positive_index):
    validator, plan, responses = watch_fixture(tmp_path, monkeypatch, intent_allowed=False)
    outcome = validator.complete_watch(plan, tuple(
        row if i == positive_index else illegal(row) for i, row in enumerate(responses)))
    assert outcome['assessment']['status'] == 'parameter_resolvable'
    assert outcome['assessment']['native_is_valid'] is True
    assert outcome['assessment']['reason'] == 'exact_intent_completed_pending_or_effect_present'
    assert 'candidate' not in outcome and len(validator.store.contracts()) == 1


@pytest.mark.parametrize('not_started_index', [0, 1])
def test_unstarted_validation_survives_another_illegal_tuple(tmp_path, monkeypatch, not_started_index):
    validator, plan, responses = watch_fixture(tmp_path, monkeypatch)
    outcome = validator.complete_watch(plan, tuple(NativeValidationNotStarted('fixture_not_started')
        if i == not_started_index else illegal(row) for i, row in enumerate(responses)))
    assessment = outcome['assessment']
    assert assessment['status'] == 'resolver_gap' and assessment['reason'] == 'fixture_not_started'
    assert assessment['native_is_valid_calls'] == 1
    assert assessment['not_started_requests'][0]['request_id'] == plan.requests[not_started_index]['request_id']
    assert len(assessment['validation_observations']) == 2 and not validator.provider.native_suspended


def test_only_illegal_complete_domain_stays_gameplay_rejection(tmp_path, monkeypatch):
    validator, plan, responses = watch_fixture(tmp_path, monkeypatch)
    outcome = validator.complete_watch(plan, tuple(illegal(row) for row in responses))
    assert outcome['assessment']['status'] == 'rule_not_satisfied'
    assert outcome['assessment']['native_is_valid_calls'] == 2
    assert 'registration_gaps' not in outcome['assessment'] and 'candidate' not in outcome


def test_ready_candidate_keeps_its_submission_opportunity(tmp_path, monkeypatch):
    validator, plan, responses = watch_fixture(tmp_path, monkeypatch)
    outcome = validator.complete_watch(plan, (responses[0], illegal(responses[1])))
    assert outcome['assessment']['status'] == 'native_valid' and outcome['execute']
    assert len(outcome['assessment']['validation_observations']) == 2
    assert len(validator.store.contracts()) == 1
    validator.client.submit_recovered_command.assert_not_called()


def test_positive_watch_uses_admission_context_separate_from_learning_graph(tmp_path, monkeypatch):
    validator, plan, responses = watch_fixture(tmp_path, monkeypatch)
    original = validator.registration_context
    validator.registration_context = Mock(wraps=original)
    outcome = validator.complete_watch(plan, (responses[0], illegal(responses[1])))
    validator.registration_context.assert_called_once()
    call = validator.registration_context.call_args
    assert call.args[0] is validator.watch_operator
    assert call.args[1]['command'] == plan.command
    assert call.kwargs == {'actor':0, 'cache':validator.watch_cache['actor_registration']}
    assert outcome['assessment']['status'] == 'native_valid'
    validator.client.submit_recovered_command.assert_not_called()


def test_positive_watch_cannot_bypass_failed_admission_context(tmp_path, monkeypatch):
    validator, plan, responses = watch_fixture(tmp_path, monkeypatch)
    validator.registration_context = Mock(side_effect=ValueError('actor_graph_frame_changed'))
    outcome = validator.complete_watch(plan, (responses[0], illegal(responses[1])))
    assert outcome['assessment']['status'] == 'resolver_gap'
    assert outcome['assessment']['reason'] == 'actor_graph_frame_changed'
    assert 'candidate' not in outcome and not validator.store.contracts()
    validator.client.submit_recovered_command.assert_not_called()


def test_uncertain_native_result_still_isolates_even_after_positive(tmp_path, monkeypatch):
    validator, plan, responses = watch_fixture(tmp_path, monkeypatch, admission_gap=True)
    with pytest.raises(RuntimeError, match='completion uncertain'):
        validator.complete_watch(plan, (responses[0], RuntimeError('fixture_transport_uncertain')))
    assert validator.provider.native_suspended
    validator.client.submit_recovered_command.assert_not_called()
