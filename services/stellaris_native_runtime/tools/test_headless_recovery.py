import hashlib
from pathlib import Path
import tempfile
import unittest

from headless_recovery import incident_history, record_incident, select_boundary, suppress_after_boundary
from headless_watch import HISTORY_SCHEMA
from iag.stellaris.execution.native_process import write_new


class IncidentContinuationTests(unittest.TestCase):
    def fixture(self, root):
        identity = dict(pid=9,start_ticks='11',world_identity=22,instance_id=33)
        save = root/'world.sav'
        save.write_bytes(b'exact native fixture')
        saved = dict(path=str(save),sha256=hashlib.sha256(save.read_bytes()).hexdigest(),
            session_identity=identity,logical_tick=4,post_counter=7,recorded_ns=10,observed_request_ids=['known'])
        history = dict(schema=HISTORY_SCHEMA,build_id='b',sdk_fingerprint='s',effective_content_identity='c',
            actor_country_id=0,save_sha256=saved['sha256'],next_tick=4,source_evidence=str(root),
            search_cursors={},intents=[])
        checkpoint = root/'boundary'
        write_new(checkpoint/'continuation-save.json',saved)
        write_new(checkpoint/'intent-history.json',history)
        return identity,saved,history,checkpoint

    def test_newest_test_save_after_confirmed_step_is_selected_without_old_refs(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            identity,saved,_,checkpoint=self.fixture(root)
            newer=dict(saved,post_counter=8,recorded_ns=20)
            write_new(root/'test-checkpoints/current.json',newer)
            write_new(root/'test-checkpoints/other-world.json',dict(newer,
                session_identity=dict(identity,world_identity=99),post_counter=400))
            selected,history,source=select_boundary(root,identity,checkpoint,confirmed_tick=4)
            self.assertEqual(selected,newer)
            self.assertEqual(source.name,'current.json')
            self.assertNotIn('world_identity',history)
            with self.assertRaisesRegex(RuntimeError,'after the last confirmed Step'):
                select_boundary(root,identity,checkpoint,confirmed_tick=5)
            Path(saved['path']).write_bytes(b'changed')
            with self.assertRaisesRegex(RuntimeError,'save changed'):
                select_boundary(root,identity,checkpoint,confirmed_tick=4)

    def test_all_post_boundary_requests_and_write_ahead_intents_are_suppressed(self):
        with tempfile.TemporaryDirectory() as folder:
            _,saved,history,_=self.fixture(Path(folder))
            requests=[dict(command_name='a',acceptance_intent_key='a'*64,request_id='known',phase='execution_observed'),
                dict(command_name='b',acceptance_intent_key='b'*64,request_id='late',phase='live_verified'),
                dict(command_name='b',acceptance_intent_key='b'*64,request_id='unknown',phase='indeterminate'),
                dict(command_name='c',acceptance_intent_key='c'*64,request_id='no-post',phase='rejected_before_post')]
            projection,added=suppress_after_boundary(history,saved,requests,[
                dict(command_name='d',intent_key='d'*64,request_id='write-ahead')])
            self.assertEqual([(r['command_name'],r['phase']) for r in projection['intents']],
                [('a','completed'),('b','pending'),('d','pending')])
            self.assertEqual({r['request_id'] for r in added},{'late','unknown','write-ahead'})
            self.assertEqual(projection['next_tick'],4)
            self.assertEqual(history['intents'],[])
            self.assertTrue(all(not row['effect_present_in_restored_save_claimed'] for row in added))

    def test_repeat_type_and_three_losses_stop_persistently_without_erasing_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            identity,_,_,_=self.fixture(Path(folder))
            root=Path(folder)/'incidents'
            def record(name, now):
                return record_incident(root,build_id='b',sdk_fingerprint='s',context=identity,
                    diagnostics=[dict(command_name=name,classification='in_native_call')],failure='timeout',now=now)
            first,fences,_=record('a',100)
            self.assertTrue(first['continuation_allowed'])
            self.assertEqual(set(fences),{'a'})
            second,_,_=record('b',101)
            self.assertTrue(second['continuation_allowed'])
            third,fences,_=record('c',102)
            self.assertEqual(third['stop_reason'],'three_engine_losses_in_24_hours')
            with self.assertRaisesRegex(RuntimeError,'previously stopped'):
                incident_history(root,build_id='b',sdk_fingerprint='s')
            repeated,fences,_=record('a',100000)
            self.assertEqual(repeated['stop_reason'],'three_engine_losses_in_24_hours')
            self.assertEqual(len(list(root.glob('incident-*.json'))),4)
            self.assertEqual(set(fences),{'a','b','c'})

    def test_second_same_type_loss_stays_stopped_after_a_parent_handoff(self):
        with tempfile.TemporaryDirectory() as folder:
            identity,_,_,_=self.fixture(Path(folder))
            root=Path(folder)/'incidents'
            arguments=dict(build_id='b',sdk_fingerprint='s',context=identity,
                diagnostics=[dict(command_name='a',classification='in_native_call')],failure='timeout')
            record_incident(root,**arguments,now=100)
            second,_,_=record_incident(root,**arguments,now=200000)
            self.assertEqual(second['stop_reason'],'same_type_second_incident')
            with self.assertRaisesRegex(RuntimeError,'same_type_second_incident'):
                incident_history(root,build_id='b',sdk_fingerprint='s')

    def test_completed_or_atomically_cancelled_requests_never_create_type_fence(self):
        with tempfile.TemporaryDirectory() as folder:
            identity,_,_,_=self.fixture(Path(folder))
            record,fences,_=record_incident(Path(folder)/'incidents',build_id='b',sdk_fingerprint='s',context=identity,
                diagnostics=[dict(command_name='a',classification='returned_response_lost'),
                             dict(command_name='b',classification='not_started')],failure='status unavailable',now=100)
            self.assertEqual(fences,{})
            self.assertTrue(record['continuation_allowed'])


if __name__ == '__main__':
    unittest.main()
