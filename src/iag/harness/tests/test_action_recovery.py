"""Offline replay of last-round plan errors. No game or native writer."""
import json
import unittest
from copy import deepcopy
from unittest.mock import Mock

from iag.harness.contracts import (
    AgentRole,
    ModelRoleConfig,
    StructuredPlan,
    ToolDefinition,
)
from iag.harness.planner import PlanningError, RoleModelInvoker, plan_output_schema
from iag.harness.tests._fixtures import endpoint
from iag.harness.tools import LazyToolRegistry, ModelToolSession


class ActionRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.provider = Mock(catalog=Mock(return_value=[
            ToolDefinition(name='build_building', description='Construct a building', domain='economy', read_only=False),
            ToolDefinition(name='market_buy_resource', description='Purchase market resources', domain='economy', read_only=False),
            ToolDefinition(name='move_secret_fleet', domain='military', read_only=False),
            ToolDefinition(name='instances', domain='economy', tags=['native_capability_discovery']),
        ]))
        self.session = ModelToolSession(LazyToolRegistry(self.provider), session_id='s', country_id='0', role=AgentRole.ECONOMY)

    def plan(self, action='build_building', handle='actual-offer'):
        return {'title':'Build', 'objective':'Development', 'tasks':[{'node_id':'build', 'title':'Build',
            'action':{'action_type':action, 'arguments':{'instance_id':handle}}}]}

    def final(self, plan):
        return {'tool_calls':[{'id':'f', 'type':'function', 'function':{
            'name':'finalize_plan', 'arguments':json.dumps(plan)}}], 'finish_reason':'tool_calls'}

    def invoke(self, completion, validator=None, **kwargs):
        return RoleModelInvoker(completion).invoke(ModelRoleConfig(endpoint=endpoint('m')), [],
            role_name='economy', tool_session=self.session, max_rounds=1,
            final_schema=plan_output_schema(), validate_result=validator, **kwargs)

    def test_typo_suggestions_are_scoped_bounded_and_optional(self):
        issues=self.session.plan_action_errors(self.plan('build_buidling'))
        self.assertIn('build_building', issues[0]['candidates'])
        self.assertLessEqual(len(issues[0]['candidates']), 3)
        self.assertEqual(self.session.plan_action_errors(self.plan('zzzzzz'))[0]['candidates'], [])
        self.assertNotIn('move_secret_fleet', json.dumps(self.session.plan_action_errors(self.plan('move_secrt_fleet'))))
        self.assertIn('market_buy_resource', self.session.plan_action_errors(self.plan('purchase_resources'))[0]['candidates'])

    def test_assess_economy_last_round_then_model_repairs_dependencies(self):
        bad=self.plan('assess_economy')
        bad['tasks'][0]['node_id']='assessment'
        bad['tasks'].append(self.plan()['tasks'][0] | {'depends_on':['assessment']})
        untouched=deepcopy(bad)
        good=self.plan()
        good['strategy_summary']='Assessment retained as prose, not an operation.'
        completion=Mock(side_effect=[self.final(bad), self.final(good)])
        validated=[]
        def validate(value):
            validated.append(value)
            StructuredPlan.model_validate(dict(value, role='economy', plan_id='test'))
        self.assertEqual(self.invoke(completion,validate), good)
        self.assertEqual(bad, untouched)
        self.assertEqual(validated,[bad, good])
        feedback=json.dumps(completion.call_args.args[1])
        self.assertIn('analysis_step_not_action',feedback)
        self.assertIn('depends_on',feedback)
        self.assertEqual(completion.call_count,2)
        self.provider.invoke.assert_not_called()

    def test_invalid_handle_requires_actual_read_before_corrected_plan(self):
        seen=set()
        self.provider.invoke.return_value={'instances':[{'instance_id':'fresh-offer','action_type':'build_building'}]}
        def complete(_endpoint,messages,**options):
            if not seen:
                seen.add('invalid')
                return self.final(self.plan(handle='n/a'))
            if 'read' not in seen:
                self.assertIn('never guess',json.dumps(messages))
                seen.add('read')
                return {'tool_calls':[{'id':'r','function':{'name':'instances','arguments':'{}'}}]}
            self.assertEqual([s['function']['name'] for s in options['tools']],['finalize_plan'])
            self.assertIn('fresh-offer',json.dumps(messages))
            return self.final(self.plan(handle='fresh-offer'))
        def validate(value):
            handle=value['tasks'][0]['action']['arguments']['instance_id']
            if handle != 'fresh-offer' or not self.provider.invoke.called:
                raise ValueError('Invalid server-issued instance handle')
        result=self.invoke(complete,validate)
        self.assertEqual(result['tasks'][0]['action']['arguments']['instance_id'],'fresh-offer')
        self.provider.invoke.assert_called_once()

    def test_corrections_exhaust_after_two_without_rewriting(self):
        completion=Mock(return_value=self.final(self.plan('assess_economy')))
        with self.assertRaises(PlanningError):
            self.invoke(completion)
        self.assertEqual(completion.call_count,3)
        self.provider.invoke.assert_not_called()

    def test_enum_comes_from_authorized_registry_and_does_not_mutate_schema(self):
        captured=[]
        def complete(_endpoint,messages,**options):
            captured.extend(options['tools'])
            return self.final(self.plan())
        self.invoke(complete)
        schema=captured[-1]['function']['parameters']
        names=schema['properties']['tasks']['items']['properties']['action']['properties']['action_type']['enum']
        self.assertEqual(names,['build_building','market_buy_resource'])
        self.assertNotIn('move_secret_fleet',json.dumps(captured))
        self.assertNotIn('enum',plan_output_schema()['properties']['tasks']['items']['properties']['action']['properties']['action_type'])

    def test_invalid_handle_can_choose_wait_without_guessing(self):
        wait={'title':'Wait','objective':'No current evidence','tasks':[]}
        completion=Mock(side_effect=[self.final(self.plan(handle='n/a')),self.final(wait)])
        def validate(value):
            if value['tasks']:
                raise ValueError('Invalid instance_id')
        self.assertEqual(self.invoke(completion,validate),wait)
        self.provider.invoke.assert_not_called()

    def test_eighth_round_still_has_two_separate_corrections(self):
        read={'tool_calls':[{'id':'r','function':{'name':'instances','arguments':'{}'}}]}
        self.provider.invoke.return_value={'instances':[]}
        good=self.plan()
        completion=Mock(side_effect=[read]*7 + [self.final(self.plan('assess_economy')),
            self.final(self.plan('build_buidling')),self.final(good)])
        result=RoleModelInvoker(completion).invoke(ModelRoleConfig(endpoint=endpoint('m')), [],
            role_name='economy',tool_session=self.session,max_rounds=8,final_schema=plan_output_schema())
        self.assertEqual(result,good)
        self.assertEqual(completion.call_count,10)
        self.assertEqual(self.provider.invoke.call_count,7)

    def test_recovery_query_cannot_reopen_unbounded_discovery(self):
        read={'tool_calls':[{'id':'r','function':{'name':'instances','arguments':'{}'}}]}
        self.provider.invoke.return_value={'instances':[]}
        completion=Mock(side_effect=[self.final(self.plan(handle='n/a')),read,read])
        with self.assertRaisesRegex(PlanningError,'discovery budget exhausted'):
            self.invoke(completion,lambda _: (_ for _ in ()).throw(ValueError('Invalid instance_id')))
        self.assertEqual(self.provider.invoke.call_count,1)

    def test_empty_authority_has_no_action_enum_or_fabricated_suggestion(self):
        self.session=ModelToolSession(self.session.registry,session_id='s',country_id='0',role=AgentRole.SUPREME)
        completion=Mock(return_value=self.final({'title':'Wait','objective':'No authority','tasks':[]}))
        self.invoke(completion)
        task_schema=completion.call_args.kwargs['tools'][-1]['function']['parameters']['properties']['tasks']
        self.assertEqual(task_schema['maxItems'],0)
        self.assertEqual(self.session.plan_action_errors(self.plan('build_buidling'))[0]['candidates'],[])

    def test_revoked_action_is_not_recommended_from_old_turn_catalog(self):
        self.provider.catalog.return_value=[]
        self.session.registry.invalidate_catalog('s','0')
        self.assertEqual(self.session.plan_action_errors(self.plan('build_buidling'))[0]['candidates'],[])

    def test_query_typo_feedback_contains_only_authorized_read_names(self):
        feedback=self.session.query_error_feedback('instnaces',{},ValueError('Unavailable'))
        self.assertEqual(feedback['candidates'],['instances'])
        self.assertNotIn('move_secret_fleet',json.dumps(feedback))
        self.assertNotIn('build_building',json.dumps(feedback))
        self.assertFalse(feedback['automatic_retry'])
        self.provider.invoke.assert_not_called()

    def test_argument_feedback_is_not_a_permission_or_legality_claim(self):
        self.provider.catalog.return_value.append(ToolDefinition(name='native_instances',domain='economy',
            parameters={'type':'object','properties':{'action_type':{'type':'string','enum':['build_building']}},'required':['action_type']}))
        self.session.registry.invalidate_catalog('s','0')
        feedback=self.session.query_error_feedback('native_instances',{'action':'build_building'},ValueError('Action is unavailable'))
        self.assertEqual(feedback['error_kind'],'query_arguments')
        self.assertEqual(feedback['missing_parameters'],['action_type'])
        self.assertEqual(feedback['unrecognized_parameters'],['action'])
        self.assertNotIn('move_secret_fleet',json.dumps(feedback))
        self.provider.invoke.assert_not_called()

    def test_wait_protocol_does_not_rewrite_or_submit_model_plan(self):
        wait={'title':'Wait','objective':'Need price evidence','tasks':[]}
        completion=Mock(return_value=self.final(wait))
        self.assertEqual(self.invoke(completion),wait)
        wire=json.dumps(completion.call_args.args[1])
        self.assertIn('priority=0 does not disable execution',wire)
        self.provider.invoke.assert_not_called()
