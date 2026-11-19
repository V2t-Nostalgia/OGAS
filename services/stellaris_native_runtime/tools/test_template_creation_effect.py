"""Exact creation-flag semantics on the existing actor-owned effect snapshot."""
import copy
import unittest
from unittest.mock import Mock

from iag.stellaris.execution.capability_provider import (
    effect_matches, has_effect_query, ownership_and_snapshot,
)
from iag.stellaris.execution.native_capabilities import NativeCapabilityContext, generated_capability
from iag.stellaris.execution.native_runtime import NativeProbeBinding as B


class TemplateCreationEffectTests(unittest.TestCase):
    def candidate(self, human=0, *, build='d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46'):
        context=NativeCapabilityContext(build_id=build,sdk_fingerprint='a'*64,
            process_id=10,process_start_ticks='100',world_identity=20,instance_id=30,country_id=0)
        return generated_capability(context,'create_new_fleet_template_command','CCreateNewFleetTemplateCommand',(
            B(field='country',storage_kind='ref',reference_type='CCountry',value=0),
            B(field='is_human_request',storage_kind='bool',reference_type='',value=human)), 'country')

    def snapshots(self, human=False):
        before={'kind':'empty_owned_fleet_template','refs':[33554518,218104015],
            'fleet_templates':[]}
        after={'kind':'empty_owned_fleet_template','refs':[33554518,218104015,469762062],
            'fleet_templates':[{'fleet_template_id':469762062,'design_entries':0,
                'is_edited_by_human':human,'marked_for_removal':False}]}
        return before,after

    def test_both_builds_and_request_flags_keep_existing_alias_contracts(self):
        for build in ('121ecb516cbc5f1d39917fbcc36620534384e2c2','d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46'):
            for human in (0,1):
                with self.subTest(build=build,human=human):
                    cap=self.candidate(human,build=build)
                    self.assertEqual(cap.scope,'empty_owned_fleet_template' if human else 'candidate_bound')
                    self.assertEqual(cap.tool.action_type,'create_fleet_template' if human else 'native_create_new_fleet_template_command')
                    self.assertTrue(has_effect_query(cap))
                    self.assertTrue(effect_matches(cap,*self.snapshots(bool(human))))
                    self.assertFalse(effect_matches(cap,*self.snapshots(not bool(human))))

    def test_generic_creation_reads_bounded_actor_owned_template_state(self):
        cap=self.candidate()
        world=Mock()
        world.fleet_templates.return_value=(33554518,218104015,469762062)
        world.fleet_template_state.side_effect=lambda ref: {'fleet_template_id':ref}
        snapshot=ownership_and_snapshot(world,cap)
        self.assertEqual(snapshot['kind'],'empty_owned_fleet_template')
        self.assertEqual(snapshot['refs'],[33554518,218104015,469762062])
        world.fleet_templates.assert_called_once_with(0)
        self.assertEqual(world.fleet_template_state.call_count,3)
        world.fleet_templates.return_value=tuple(range(129))
        with self.assertRaisesRegex(ValueError,'bounded snapshot budget'):
            ownership_and_snapshot(world,cap)

    def test_no_missing_or_unqualified_flag_can_prove_creation(self):
        cap=self.candidate()
        country,flag=cap.bindings
        for bindings in ((country,),(country,flag.model_copy(update={'storage_kind':'i32'})),
                         (country,flag.model_copy(update={'value':2}))):
            with self.subTest(bindings=bindings):
                self.assertFalse(effect_matches(cap.model_copy(update={'bindings':bindings}),*self.snapshots()))

    def test_actual_new_owned_empty_unretired_template_required(self):
        cap=self.candidate()
        before,after=self.snapshots()
        variants=[]
        same=copy.deepcopy(after); same['refs']=before['refs']; variants.append(same)
        lost=copy.deepcopy(after); lost['refs'].remove(33554518); variants.append(lost)
        foreign=copy.deepcopy(after); foreign['fleet_templates'][0]['fleet_template_id']=999; variants.append(foreign)
        two=copy.deepcopy(after); two['refs'].append(999); two['fleet_templates'].append(
            {**two['fleet_templates'][0],'fleet_template_id':999}); variants.append(two)
        for field,value in (('design_entries',1),('marked_for_removal',True),('is_edited_by_human',None),
                            ('is_edited_by_human',0),('fleet_template_id',469762062+0x1000000)):
            wrong=copy.deepcopy(after); wrong['fleet_templates'][0][field]=value; variants.append(wrong)
        for index,variant in enumerate(variants):
            with self.subTest(index=index): self.assertFalse(effect_matches(cap,before,variant))
        self.assertTrue(effect_matches(cap,before,after))

    def test_human_copy_semantics_are_not_relaxed(self):
        cap=self.candidate(1).model_copy(update={'command_name':'copy_fleet_template_command'})
        self.assertTrue(effect_matches(cap,*self.snapshots(True)))
        self.assertFalse(effect_matches(cap,*self.snapshots(False)))


if __name__=='__main__':
    unittest.main()
