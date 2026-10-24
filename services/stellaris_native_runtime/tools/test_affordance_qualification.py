import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('qualified_affordances',Path(__file__).resolve().parents[1]/'research/qualify_availability_graph.py')
qualified = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qualified)


class QualifiedAffordanceTests(unittest.TestCase):
    def test_versioned_primitives_are_excluded_without_intent_name_guesses(self):
        for name in ('CString::GetSize() const','__cxa_guard_acquire','NResourceTable::GetMaxNumResources()',
                     'bcmp','pthread_mutex_lock','CPdxArray<CCommand*, int>::IsEmpty() const','std::string::empty() const'):
            self.assertIsNotNone(qualified.exclusion(name),name)
        self.assertIsNone(qualified.exclusion('CFleet::CalcCanMoveTo(TPdxRef<CGalacticObject>, CString*) const'))

    def test_signature_features_preserve_const_subject_reason_and_scope_gap(self):
        row = qualified.signature_features('CFleet::CalcCanMoveTo(TPdxRef<CGalacticObject>, CString*) const')
        self.assertTrue(row['const_member'])
        self.assertTrue(row['reason_parameter'])
        self.assertEqual(row['explicit_subject_parameters'],['TPdxRef<CGalacticObject>'])
        prefix = qualified.signature_features('CFleet::CalcCanMoveTo const(TPdxRef<CGalacticObject>, CString*)')
        self.assertTrue(prefix['const_member'])
        self.assertEqual(prefix['method'],'CalcCanMoveTo')
        self.assertEqual(qualified.signature_features('CExample::Test(TPdxRef<CFleet> const&)')['explicit_subject_parameters'],['TPdxRef<CFleet> const&'])
        self.assertTrue(qualified.signature_features('CGameRules::Check(CCountry const*, CEventScope const&, CString*)')['requires_event_scope'])
        self.assertFalse(qualified.signature_features('CExample::operator()(int) const')['parsed'])

    def test_conditional_requires_actual_branch_and_no_clobbered_return(self):
        call = {'rva':100,'mnemonic':'call','operands':'0x200','bytes':'e800000000'}
        test = {'rva':105,'mnemonic':'test','operands':'al, al','bytes':'84c0'}
        branch = {'rva':107,'mnemonic':'je','operands':'0x300','bytes':'7401','target_rva':300}
        self.assertIsNotNone(qualified.conditional_use({'instructions':[call,test,branch]},100))
        self.assertIsNone(qualified.conditional_use({'instructions':[call,test]},100))
        overwrite = {'rva':105,'mnemonic':'mov','operands':'eax, 0','bytes':'b800000000'}
        self.assertIsNone(qualified.conditional_use({'instructions':[call,overwrite,test,branch]},100))

    def test_qualification_and_same_command_cross_root_evidence_are_separate_from_purity(self):
        instructions = [{'rva':100,'mnemonic':'call','operands':'0x200','bytes':'e800000000'},
                        {'rva':105,'mnemonic':'test','operands':'al, al','bytes':'84c0'},
                        {'rva':107,'mnemonic':'je','operands':'0x300','bytes':'7401','target_rva':300}]
        incoming = [{'root_kind':kind,'root_rva':100,'command_classes':['CExample'],'path':[100],'call_rva':100}
                    for kind in ('command_is_valid','ai_post_producer')]
        predicates = [{'rva':200,'name':'CFleet::CalcCanMoveTo(TPdxRef<CGalacticObject>, CString*) const','incoming':incoming}]
        commands = [{'class':'CExample','command':'example','predicate_edges':[{'predicate_rva':200}]}]
        result = qualified.qualify(predicates,commands,{100:{'instructions':instructions}},
                                   symbol=lambda _: {'type':'STT_FUNC','size':40,'raw':'native'},gameplay={'example'},gaps={'example'})
        self.assertEqual(result['tiers']['A'],{'functions':1,'gameplay_types':1,'gap_types':1,
                                             'conditional_gameplay_types':1,'conditional_gap_types':1})
        self.assertEqual(len(result['family_recommendations']),1)
        self.assertFalse(result['predicates'][0]['native_callable'])
        self.assertEqual(result['native_calls'],0)


if __name__ == '__main__':
    unittest.main()
