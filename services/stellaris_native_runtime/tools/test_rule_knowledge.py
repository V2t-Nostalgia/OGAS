import copy
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from headless_frontier import CatalogFrontier, plan_constraints
from script_candidates.constraints import Fact, ObjectRef, World
from script_candidates.content import Content
from script_candidates.knowledge import RuleKnowledge, SCHEMA, content_context_identity
from script_candidates.syntax import Node
from sdk_recovery.emit_ogas import catalog_fingerprint
from test_headless_frontier import command, field, sdk, catalog, SCENARIO, CONTEXT


class RuleKnowledgeTests(unittest.TestCase):
    def projection_fixture(self):
        import struct
        from types import SimpleNamespace
        from test_phase2_state import PhaseTwoStateTests

        reader,memory,objects,_,refs=PhaseTwoStateTests().definition_context_fixture()
        code=b'exact serializer fixture'
        memory[0x500000]=code
        memory[0x12060]=struct.pack('<i',12)
        memory[0x12068]=bytes([4])
        reader.cstring=lambda address:'member_a' if address==0x15010 else 'changed'
        projection={'serializer_rva':0x500000,'size':len(code),'sha256':hashlib.sha256(code).hexdigest(),
            'fields':[{'name':name,'kind':kind,'linux_off':offset,'confidence':'direct_dataflow',**extra}
                for name,kind,offset,extra in (
                    ('count','i32',0x60,{}),('enabled','bool',0x68,{'bit_mask':4}),
                    ('planet','ref',0x1b0,{'ref':'CColony'}),
                    ('type','string',0x18,{'indirect':True,'pointer_key_offset':16}),
                    ('owning_list','other',0x70,{}))]}
        knowledge=SimpleNamespace(document={'object_projections':{'CPopJob':projection}})
        return reader,memory,objects,refs,knowledge

    def test_current_script_facts_come_from_verified_native_serializers_not_a_save(self):
        reader,_,_,refs,knowledge=self.projection_fixture()
        world,gaps=reader.script_state(knowledge,(('CPopJob',refs[2]),))
        job=ObjectRef('CPopJob',refs[2])
        self.assertFalse(gaps)
        self.assertEqual(world.facts[job]['count'].value,12)
        self.assertTrue(world.facts[job]['enabled'].value)
        self.assertEqual(world.facts[job]['type'].value,'member_a')
        self.assertEqual(world.links[job,'planet'],ObjectRef('CColony',refs[1]))
        self.assertNotIn('owning_list',world.facts[job])
        self.assertNotIn('technologies',world.facts[job])
        self.assertTrue(all(fact.source.startswith('native_serializer:') for fact in world.facts[job].values()))

    def test_current_fact_reader_rejects_changed_code_refs_and_unstable_fields(self):
        import struct
        reader,memory,_,refs,knowledge=self.projection_fixture()
        reader.script_state(knowledge,(('CPopJob',refs[2]),))
        memory[0x500000]=bytes(len(memory[0x500000]))
        with self.assertRaisesRegex(ValueError,'Serializer signature changed'):
            reader.script_state(knowledge,(('CPopJob',refs[2]),))
        reader,memory,_,refs,knowledge=self.projection_fixture()
        memory[0x121b0]=struct.pack('<I',0x05000003)
        world,gaps=reader.script_state(knowledge,(('CPopJob',refs[2]),))
        self.assertNotIn((ObjectRef('CPopJob',refs[2]),'planet'),world.links)
        self.assertTrue(gaps)
        read,count=reader.read,0
        def changing(address,size):
            nonlocal count
            if address==0x12060:
                count+=1
                if count>1:return struct.pack('<i',13)
            return read(address,size)
        reader.read=changing
        with self.assertRaisesRegex(ValueError,'changed during query'):
            reader.script_state(knowledge,(('CPopJob',refs[2]),))

    def fixture(self):
        document = sdk(command(fields=[field(), field('object', 'ref', 32, 'CFleet'),
                                       field('setting', 'bool', 36)]))
        node = Node('fleet_rule', children=(Node('fleet_size', operator='>', value='0'),))
        content = Content(entries={('game_rules', 'fleet_rule'):node},
                          sources={('game_rules', 'fleet_rule'):'fixture/common/game_rules/rule.txt'})
        context = {'confirmed': True, 'enabled_dlcs':['fixture_dlc'], 'mods': []}
        value = {'schema':SCHEMA, 'build_id':document['build_id'], 'binary_sha256':document['sha256'],
            'sdk_fingerprint':catalog_fingerprint(document), 'effective_content':context,
            'effective_content_identity':content_context_identity(context), 'parser_sha256':'a'*64,
            'content':{'entries':[{'family':'game_rules','key':'fleet_rule','node':asdict(node),
                'source':'fixture/common/game_rules/rule.txt'}], 'files':[], 'errors':[], 'ambiguous':[],
                'definition_families':{}, 'fingerprint':content.fingerprint},
            'commands':{'alpha_command':{'rules':{'rules':[{'rule':'fleet_rule','wrapper_rva':100,
                'evaluations':[{'this_scope':{'type':'Fleet','object':'target'},
                                'root_scope':{'type':'Fleet','object':'target'}}]}]},
                'native':{'guards':[{'necessity':'proven_rejection_guard',
                    'left':['field','setting'], 'right':['constant',1],
                    'bit_width':8, 'required_operator':'=='}]}}}}
        return document, value, context

    def test_online_provider_domains_use_cwtools_facts_and_native_guards(self):
        document, raw, context = self.fixture()
        knowledge = RuleKnowledge(raw, document, binary_sha256=document['sha256'], load_context=context)
        frontier = CatalogFrontier(document, catalog(document, revision=12))
        world = Mock()
        first, second = 0x01000001, 0x02000002
        world.references.return_value = (first, second)
        world.fleet_controller.return_value = CONTEXT['country_id']
        facts = World(facts={ObjectRef('CFleet',first):{'fleet_size':Fact(0,'current-native-save')},
                             ObjectRef('CFleet',second):{'fleet_size':Fact(10,'current-native-save')}})
        plan = plan_constraints(frontier,'alpha_command',SCENARIO,CONTEXT,world=world,
            knowledge=knowledge,script_world=facts,candidate_limit=1)
        self.assertEqual(plan['candidates'][0]['bindings'][1]['value'], second)
        self.assertTrue(plan['candidates'][0]['bindings'][2]['value'])
        self.assertGreater(plan['candidates'][0]['advisory_score'],0)
        self.assertGreater(plan['rule_knowledge']['proven_native_pruned'],0)
        self.assertEqual(plan['rule_knowledge']['native_rule_count'],1)
        self.assertEqual(plan['candidates'][0]['content_fingerprint'], knowledge.content.fingerprint)
        self.assertEqual(plan['candidates'][0]['script_result'], 'unknown')
        with self.assertRaisesRegex(ValueError,'current script-state projection'):
            plan_constraints(frontier,'alpha_command',SCENARIO,CONTEXT,world=world,knowledge=knowledge)
        unknown = plan_constraints(frontier,'alpha_command',SCENARIO,CONTEXT,world=world,
            knowledge=knowledge,script_world=World(),candidate_limit=1)
        self.assertTrue(unknown['candidates'])
        self.assertIn('fact:fleet_size', unknown['rule_knowledge']['unknown_triggers'])

    def test_exact_build_sdk_effective_content_and_catalog_are_bound(self):
        sdk_document, raw, context = self.fixture()
        for changed in ({'build_id':'other'}, {'sdk_fingerprint':'f'*64},
                        {'binary_sha256':'f'*64}, {'commands':{}}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                RuleKnowledge({**raw,**changed},sdk_document,binary_sha256=sdk_document['sha256'],load_context=context)
        for changed in ({'confirmed':False},{'enabled_dlcs':[]},{'mods':[{'id':'other','sha256':'f'*64}]}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                RuleKnowledge(raw,sdk_document,binary_sha256=sdk_document['sha256'],load_context={**context,**changed})
        duplicate = copy.deepcopy(raw)
        duplicate['content']['entries'] *= 2
        with self.assertRaisesRegex(ValueError,'Duplicate'):
            RuleKnowledge(duplicate,sdk_document,binary_sha256=sdk_document['sha256'],load_context=context)

    def test_content_file_hashes_are_rechecked_at_controller_start_not_per_tick(self):
        sdk_document, raw, context = self.fixture()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);script=root/'common/game_rules/rule.txt';script.parent.mkdir(parents=True)
            script.write_text('fixture = { always = yes }')
            content=Content(files=[{'relative':'common/game_rules/rule.txt','layer':0,
                                   'sha256':hashlib.sha256(script.read_bytes()).hexdigest()}])
            raw['content'].update(files=content.files, fingerprint=content.fingerprint)
            artifact=root/'knowledge.json';artifact.write_text(json.dumps(raw))
            knowledge=RuleKnowledge.load(artifact,sdk_document,binary_sha256=sdk_document['sha256'],
                                         load_context=context,content_roots=[root])
            self.assertTrue(knowledge.inputs('alpha_command')[0]['rules'])
            script.write_text('fixture = { always = no }')
            with self.assertRaisesRegex(ValueError,'script content changed'):
                RuleKnowledge.load(artifact,sdk_document,binary_sha256=sdk_document['sha256'],
                                   load_context=context,content_roots=[root])

if __name__ == '__main__':
    unittest.main()
