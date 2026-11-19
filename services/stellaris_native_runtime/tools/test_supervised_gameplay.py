import hashlib
import json
from types import SimpleNamespace

import pytest
from supervised_gameplay import (
    SupervisedGame,
    autonomy_prompt_suffix,
    current_player,
    gameplay_tool_allowed,
    require_reserve,
    restore_platform,
    safe_to_advance,
)


@pytest.mark.parametrize('role', ['economy', 'military', 'diplomacy'])
def test_nonleader_autonomy_prompt_is_unchanged(role, tmp_path):
    from iag.harness.context import ContextAssembler, ObservationContextEngine
    from iag.harness.contracts import AgentRole
    from iag.harness.storage import HarnessStore
    from iag.harness.tests._fixtures import observation

    assert autonomy_prompt_suffix(role) == (
        " The user has delegated a complete autonomous game to this empire. "
        "Choose your own strategy, goals, targets and timing. Do not request approval for ordinary "
        "authorized gameplay. Missing tools or engineering failures should be reported honestly. "
        "The Supervisor does not choose your strategy. Never use debug or session-management actions."
    )
    obs = observation()
    baseline = ObservationContextEngine(HarnessStore(tmp_path/'context.sqlite')).observe(obs)
    assembled = ContextAssembler().build(role=AgentRole(role), system_prompt='Preserved department prompt',
        observation=obs, baseline=baseline, directive='', compressed_history='', tools=[])
    if role == 'diplomacy':
        assert 'Use observed Native handles only for Native game changes' in assembled.messages[0]['content']
        assert 'political actions use their business contracts' in assembled.messages[0]['content']
        assert 'Return your own plan using exact observed handles' not in assembled.messages[0]['content']
    else:
        assert 'Return your own plan using exact observed handles' in assembled.messages[0]['content']
    assert 'Return only the requested structured strategic directive' not in assembled.messages[0]['content']


@pytest.mark.parametrize('metadata,expected_name', [
    ({'name': 'Commonwealth of Man'}, 'Commonwealth of Man'),
    ({'name': 'EMPIRE_DESIGN_humans1', 'english_name': 'United Nations of Earth'}, 'United Nations of Earth'),
    ({}, 'empire identified by Country c'),
])
@pytest.mark.parametrize('discovery', [False, True])
def test_final_leader_prompt_preserves_strategic_boundaries_and_protocol(
    tmp_path, monkeypatch, metadata, expected_name, discovery,
):
    from unittest.mock import Mock

    from iag.harness.context import ObservationContextEngine
    from iag.harness.planner import HimaPlanningService
    from iag.harness.profiles import ROLE_RESPONSIBILITIES, qwopus_platform_profile
    from iag.harness.storage import HarnessStore
    from iag.harness.tests._fixtures import full_config, observation

    profile = qwopus_platform_profile()
    prompt = profile['roles']['supreme_leader']['system_prompt'] + autonomy_prompt_suffix('supreme_leader')
    config = full_config(leader_review_interval_months=2)
    config = config.model_copy(update={'supreme': config.supreme.model_copy(update={'system_prompt': prompt})})
    before = config.model_dump(mode='json')
    responses = {'strategy_summary': 'Long-term resilience', 'objectives': ['Balanced development'],
                 'department_requests': {'economy': 'Sustainable prosperity', 'military': 'Credible defense',
                                         'diplomacy': 'Stable foreign relations'}, 'event_chain_direction': ''}
    seen = []

    def completion(endpoint, messages, **kwargs):
        seen.append(messages)
        assert 'finalize_plan' not in json.dumps(kwargs.get('tools'))
        if discovery and len(seen) < 8:
            return {'tool_calls': [{'id': f'read-{len(seen)}', 'type': 'function', 'function': {
                'name': 'strategic_state', 'arguments': '{}'}}], 'finish_reason': 'tool_calls'}
        return {'content': json.dumps(responses), 'finish_reason': 'stop'}

    planner = HimaPlanningService(config, completion_fn=completion)
    if discovery:
        session = Mock(capability_directory=Mock(return_value={}), schemas=Mock(return_value=[{'type': 'function', 'function': {
            'name': 'strategic_state', 'parameters': {'type': 'object', 'properties': {}}}}]),
            handle=Mock(return_value={'success': True, 'observation': 'Fixture strategic evidence'}))
        monkeypatch.setattr(planner, '_tool_session', lambda *args: session)
    obs = observation()
    baseline = ObservationContextEngine(HarnessStore(tmp_path/'context.sqlite')).observe(obs)
    result = planner.plan_leader(obs, baseline, 'Human strategic objective', 'Preserved historical opinion',
                                 [], metadata=metadata)
    assert not result.errors and result.leader_directive == responses
    assert len(seen) == (8 if discovery else 1)
    first = seen[0][0]['content']
    assert ROLE_RESPONSIBILITIES['supreme_leader'].replace('{empire_name}', json.dumps(expected_name)) in first
    assert '{empire_name}' not in first
    for phrase in (
        'You MUST NOT micromanage departmental operations.',
        'Do not select individual technologies, research slots, buildings, construction orders, market transactions, fleets, movement destinations, native commands, or executable action parameters.',
        'Do not prescribe specific operational sequences, execution timing, or dependencies between departmental actions.',
        'Do not impose waiting conditions or prerequisites without verified game-rule evidence or an explicit Human Operator requirement.',
        'The departments determine HOW and WHEN to pursue those objectives.',
        '3-5 game-year strategic horizon',
        "This delegation does not expand the Supreme Leader's strict operational boundaries.",
        'Native contracts are not current legality', 'server-issued handles',
        'do not call write actions from the planning tool loop', 'Do not replay unresolved intents',
    ):
        assert phrase in first
    assert 'Choose your own strategy, goals, targets and timing.' not in first
    assert 'Return structured plans;' not in first
    assert 'Return your own plan using exact observed handles' not in first
    assert 'query current instances and select server-issued handles' not in first
    assert 'Return only the requested structured strategic directive, not an operational plan' in first
    assert 'read current instances as evidence using server-issued handles' in first
    assert 'Return the requested structured strategic directive;' in first
    assert all(messages[0]['content'] == first for messages in seen)
    assert all(ord(c) < 128 for c in first)
    assert 'Human strategic objective' in seen[0][4]['content']
    assert 'Preserved historical opinion' in seen[0][5]['content']
    assert 'current_state' in seen[0][6]['content']
    assert all(key in '\n'.join(message.get('content', '') or '' for message in seen[-1]) for key in responses)
    if discovery:
        assert session.handle.call_count == 7
        assert 'originally requested schema' in seen[-1][-1]['content']
        assert 'Return one complete JSON object.' in seen[-1][-1]['content']
    assert config.model_dump(mode='json') == before
    assert config.review_months('supreme') == 2


def test_leader_name_binding_is_per_empire_and_does_not_reformat_custom_braces(tmp_path):
    from iag.harness.context import ObservationContextEngine
    from iag.harness.planner import HimaPlanningService
    from iag.harness.storage import HarnessStore
    from iag.harness.tests._fixtures import full_config, observation

    config = full_config()
    prompt = 'Lead {empire_name}; preserve literal {custom_contract}.'
    config = config.model_copy(update={'supreme': config.supreme.model_copy(update={'system_prompt': prompt})})
    seen = []

    def completion(endpoint, messages, **kwargs):
        seen.append(messages[0]['content'])
        return {'content': '{"strategy_summary":"Strategic review"}'}

    planner = HimaPlanningService(config, completion_fn=completion)
    engine = ObservationContextEngine(HarnessStore(tmp_path/'context.sqlite'))
    for country, name in (('first', 'Commonwealth of Man'), ('second', 'United Nations of Earth')):
        obs = observation(country_id=country)
        assert not planner.plan_leader(obs, engine.observe(obs), '', '', [], metadata={'name':name}).errors
    assert 'Commonwealth of Man' in seen[0] and 'United Nations of Earth' not in seen[0]
    assert 'United Nations of Earth' in seen[1] and 'Commonwealth of Man' not in seen[1]
    assert all('{custom_contract}' in message for message in seen)
    assert config.supreme.system_prompt == prompt


def test_invalid_model_routing_is_rejected_before_game_start(tmp_path, monkeypatch):
    def no_runtime_access(*args, **kwargs):
        pytest.fail("Invalid model routing must be rejected before runtime preparation")

    monkeypatch.setattr('supervised_gameplay.resources', no_runtime_access)
    game = SupervisedGame({'output': str(tmp_path/'evidence'), 'run_dir': str(tmp_path/'run'),
                           'campaign_id': 'test', 'model_base_url': 'http://localhost:1234/v1',
                           'model_instance_urls': {}})
    with pytest.raises(ValueError, match='exactly the four'):
        game.start()
    assert game.validator is None and not game.run.exists()


def test_model_call_resource_guard_blocks_before_inference(tmp_path, monkeypatch):
    game = SupervisedGame({'output': str(tmp_path/'evidence'), 'run_dir': str(tmp_path/'run'),
                           'campaign_id': 'test'})
    monkeypatch.setattr('supervised_gameplay.resources', lambda _: {
        'available_memory_bytes': 3*1024**3, 'disk_free_bytes': 20*1024**3})
    monkeypatch.setattr('supervised_gameplay.chat_completion_message', lambda *a, **k: pytest.fail('No inference'))
    with pytest.raises(RuntimeError, match='Memory reserve'):
        game.completion(SimpleNamespace(model='fixture', base_url='http://localhost/v1'), [])
    assert not (game.output/'model-calls').exists()


def test_model_response_is_preserved_before_post_inference_resource_hold(tmp_path, monkeypatch):
    game = SupervisedGame({'output': str(tmp_path/'evidence'), 'run_dir': str(tmp_path/'run'),
                           'campaign_id': 'test'})
    samples = iter([{'available_memory_bytes': n*1024**3, 'disk_free_bytes': 20*1024**3} for n in (8, 3)])
    monkeypatch.setattr('supervised_gameplay.resources', lambda _: next(samples))
    monkeypatch.setattr('supervised_gameplay.chat_completion_message', lambda *a, **k: {'content': 'model decision'})
    with pytest.raises(RuntimeError, match='Memory reserve'):
        game.completion(SimpleNamespace(model='fixture', base_url='http://localhost/v1'), [])
    completed = list((game.output/'model-calls').glob('*/completed.json'))
    assert len(completed) == 1
    assert json.loads(completed[0].read_text())['response'] == {'content': 'model decision'}
    assert not list((game.output/'model-calls').glob('*/failed.json'))


def test_player_is_selected_from_save_not_worker_or_assumed_id():
    source = SimpleNamespace(
        countries=lambda: [
            {"human_player": False, "normal": True, "country_id": 0},
            {"human_player": True, "normal": True, "country_id": 16777220},
        ]
    )
    assert current_player(source)["country_id"] == 16777220
    with pytest.raises(ValueError):
        current_player(SimpleNamespace(countries=list))


@pytest.mark.parametrize('directive', ['', ' ', 42, [], 'x'*4097])
def test_operator_directive_invalid_before_native_start(tmp_path, directive):
    with pytest.raises(ValueError, match='operator_directive'):
        SupervisedGame({'output': str(tmp_path/'evidence'), 'run_dir': str(tmp_path/'run'),
                        'campaign_id': 'test', 'operator_directive': directive})
    assert not (tmp_path/'run').exists()


def test_operator_guidance_uses_existing_directive_not_a_submitted_action(tmp_path):
    from unittest.mock import Mock

    from iag.harness.runtime import AgentHarness
    from iag.harness.tests._fixtures import full_config

    directive = 'Inspect current research choices and choose a legal change yourself.'
    game = SupervisedGame({'output': str(tmp_path/'evidence'), 'run_dir': str(tmp_path/'run'),
                           'campaign_id': 'test', 'operator_directive': directive})
    submitted = []
    harness = AgentHarness(tmp_path/'harness.sqlite', full_config(),
                           submit_callback=lambda request: submitted.append(request))
    harness.register_empire('test', '16777220')
    platform = Mock()
    platform.harness.return_value = harness
    game.platform, game.country = platform, 16777220
    game.apply_operator_directive()
    assert harness.store.empire('test', '16777220')['directive'] == directive
    proof = json.loads((game.output/'operator-directive.json').read_text())
    assert proof['directive'] == directive and proof['source'] == 'human_operator'
    assert proof['native_operations'] == 0 and not submitted
    platform.harness.assert_called_once_with(16777220)


def test_missing_operator_guidance_preserves_existing_campaign_directive(tmp_path):
    game = SupervisedGame({'output': str(tmp_path/'evidence'), 'run_dir': str(tmp_path/'run'),
                           'campaign_id': 'test'})
    game.apply_operator_directive()
    assert not (game.output/'operator-directive.json').exists()


@pytest.mark.parametrize("field", ["uncertain", "native_pending", "suspended"])
def test_unknown_side_effect_never_authorizes_step(field):
    values = {"uncertain": [], "native_pending": [], "suspended": False}
    values[field] = True
    with pytest.raises(RuntimeError):
        safe_to_advance({}, **values)


def test_planning_error_holds_game_without_choosing_replacement_action():
    with pytest.raises(RuntimeError):
        safe_to_advance(
            {"errors": ["invalid model plan"]},
            uncertain=[],
            native_pending=[],
            suspended=False,
        )
    safe_to_advance({"errors": []}, uncertain=[], native_pending=[], suspended=False)


def test_resource_reserves_do_not_treat_full_historical_swap_as_oom():
    sample = {"available_memory_bytes": 13 * 1024**3, "disk_free_bytes": 30 * 1024**3}
    require_reserve(sample, startup=True)
    with pytest.raises(RuntimeError):
        require_reserve({**sample, "available_memory_bytes": 3 * 1024**3})


def test_continuation_requires_exact_stopped_save_and_retains_original(tmp_path):
    prior = tmp_path/'prior'
    prior.mkdir()
    (prior/'platform').mkdir()
    (prior/'platform'/'receipts').write_text('original verified intent')
    save = tmp_path/'game.sav'
    save.write_bytes(b'current world with submitted research')
    digest = hashlib.sha256(save.read_bytes()).hexdigest()
    (prior/'controller-stopped.json').write_text(json.dumps({'gameplay_complete':False}))
    (prior/'stopped-save.json').write_text(json.dumps({'path':str(save),'sha256':digest}))
    (prior/'input.json').write_text(json.dumps({'config':{'campaign_id':'campaign'}}))
    config = {'continuation_output':str(prior),'save':str(save),'save_sha256':digest,'campaign_id':'campaign'}
    assert restore_platform(config,tmp_path/'restored')
    assert (tmp_path/'restored'/'receipts').read_text() == 'original verified intent'
    assert (prior/'platform'/'receipts').read_text() == 'original verified intent'
    save.write_bytes(b'other world')
    with pytest.raises(ValueError,match='exact stopped campaign save'):
        restore_platform(config,tmp_path/'incorrect')
    assert not (tmp_path/'incorrect').exists()


def test_partial_research_census_does_not_suppress_compiled_production_tools():
    tool = SimpleNamespace(action_type='start_research',execution_available=True)
    assert gameplay_tool_allowed(tool,{'unclassified'},{'start_research'})
    assert not gameplay_tool_allowed(tool,{'unclassified'},set())
    assert gameplay_tool_allowed(tool,{'gameplay'},set())
    assert not gameplay_tool_allowed(tool,{'session'},{'start_research'})
    assert not gameplay_tool_allowed(tool,{'script'},{'start_research'})


@pytest.mark.parametrize('days', [0, 361, True, '30'])
def test_invalid_campaign_pacing_rejected_before_start(tmp_path, days):
    with pytest.raises(ValueError, match='decision_step_days'):
        SupervisedGame({'output': str(tmp_path/'evidence'), 'run_dir': str(tmp_path/'run'),
                        'campaign_id': 'test', 'decision_step_days': days})


def test_monthly_campaign_step_follows_evaluation_and_respects_scheduler(tmp_path, monkeypatch):
    from unittest.mock import Mock
    game = SupervisedGame({'output': str(tmp_path/'evidence'), 'run_dir': str(tmp_path/'run'),
                           'campaign_id': 'test', 'decision_step_days': 30})
    state = {'screen': 'game', 'clock': {'paused': True}, 'date': '2200.01.01'}
    sample = {'available_memory_bytes': 8*1024**3, 'disk_free_bytes': 20*1024**3}
    monkeypatch.setattr('supervised_gameplay.resources', lambda _: sample)
    checkpoint = tmp_path/'checkpoint.sav'
    checkpoint.write_bytes(b'fixture, not a native save')
    engine, platform, harness = Mock(), Mock(), Mock()
    engine.control.return_value = state
    engine.snapshot.return_value = checkpoint
    engine.resources.return_value = sample
    engine.advance.return_value = {'after': {'date': '2200.01.12'}}
    harness.store.uncertain_submissions.return_value = []
    harness.next_wakeup_days.return_value = 11
    platform.harness.return_value = harness
    order = []
    platform._run_empire.side_effect = lambda *a, **k: order.append('evaluate') or {'errors': [], 'submitted': []}
    engine.advance.side_effect = lambda *a, **k: order.append('advance') or {'after': {'date': '2200.01.12'}}
    game.validator = SimpleNamespace(engine=engine, store=SimpleNamespace(pending=lambda: []))
    game.platform, game.country = platform, 0
    game.provider = SimpleNamespace(native_suspended=False)
    assert game.day(0)
    assert order == ['evaluate', 'advance']
    harness.next_wakeup_days.assert_called_once_with('test', '0', '2200.01.01', 30)
    engine.advance.assert_called_once_with(11, persist=False)
    assert json.loads((game.output/'days/00000000/pacing.json').read_text())['advance_days'] == 11
    platform._run_empire.side_effect = lambda *a, **k: {'errors': ['incomplete plan']}
    engine.advance.reset_mock()
    with pytest.raises(RuntimeError, match='planning error'):
        game.day(1)
    engine.advance.assert_not_called()
